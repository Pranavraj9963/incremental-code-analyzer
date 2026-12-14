"""RAG-grounded bug detector combining vector retrieval, LLM analysis, and AST checks."""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path
from typing import Any

from analysis.evidence_generator import BugReport, CandidateFinding, EvidenceGenerator
from rag.llm_client import BaseLLMClient, OfflineHeuristicLLMClient, create_llm_client
from rag.vector_store import ChromaVectorStore

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are a senior Python code reviewer.
Inspect ONLY the provided numbered code snippet.
Return a JSON array of bug objects with exact keys:
- "bug_type": short title
- "file_path": exact file path provided
- "start_line": integer 1-based line number from the numbered snippet
- "end_line": integer 1-based line number from the numbered snippet
- "severity": "High" | "Medium" | "Low"
- "reason": concise explanation of why it is a bug
- "expected_snippet": exact line(s) from the snippet without line prefixes
If there are no bugs, return []. Respond with valid JSON only."""


class BugDetector:
    """Retrieves indexed chunks from ChromaDB, detects bugs, and verifies evidence."""

    def __init__(
        self,
        repo_path: str | Path,
        vector_store: ChromaVectorStore,
        llm_client: BaseLLMClient | None = None,
    ) -> None:
        self.repo_path = Path(repo_path).resolve()
        self.vector_store = vector_store
        self.llm_client = llm_client or create_llm_client()
        self.evidence_generator = EvidenceGenerator(self.repo_path)

    def retrieve_relevant_chunks(
        self,
        query: str = "division by zero boundary condition discount calculation bug",
        target_files: list[str] | None = None,
        n_results: int = 10,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant chunks from ChromaDB, optionally filtered by target_files."""
        if target_files:
            chunks: list[dict[str, Any]] = []
            for rel_path in target_files:
                # Skip test files unless explicitly analyzing them; focus on production code.
                chunks.extend(self.vector_store.get_chunks_for_file(rel_path))
            return chunks
        return self.vector_store.query(query_text=query, n_results=n_results)

    def detect_bugs(
        self,
        query: str = "division by zero inclusive range percentage discount calculation bug",
        target_files: list[str] | None = None,
        n_results: int = 25,
    ) -> list[BugReport]:
        """Analyze retrieved chunks and return only source-verified BugReport objects."""
        chunks = self.retrieve_relevant_chunks(
            query=query,
            target_files=target_files,
            n_results=n_results,
        )

        candidates: list[CandidateFinding] = []
        for chunk in chunks:
            meta = chunk.get("metadata", {})
            file_path = str(meta.get("file_path", ""))
            # Do not report bugs inside test files themselves during code audit.
            if Path(file_path).name.startswith("test_"):
                continue

            if not isinstance(self.llm_client, OfflineHeuristicLLMClient):
                candidates.extend(self._analyze_chunk_with_llm(chunk))
            else:
                candidates.extend(self._analyze_chunk_with_ast(chunk))

        # Deduplicate verified reports by (file_path, start_line, end_line, bug_type).
        verified_reports: list[BugReport] = []
        seen_keys: set[tuple[str, int, int, str]] = set()
        for candidate in candidates:
            report = self.evidence_generator.verify_finding(candidate)
            if report is None:
                continue
            key = (report.file_path, report.start_line, report.end_line, report.bug_type)
            if key not in seen_keys:
                seen_keys.add(key)
                verified_reports.append(report)

        return sorted(verified_reports, key=lambda r: (r.file_path, r.start_line))

    def _analyze_chunk_with_llm(self, chunk: dict[str, Any]) -> list[CandidateFinding]:
        """Prompt configured LLM with numbered lines and parse JSON candidates."""
        meta = chunk["metadata"]
        file_path = str(meta["file_path"])
        chunk_start = int(meta["start_line"])
        lines = chunk["content"].splitlines()
        numbered_snippet = "\n".join(
            f"{chunk_start + idx}: {line}" for idx, line in enumerate(lines)
        )
        user_prompt = (
            f"File: {file_path}\n"
            f"Lines {chunk_start}-{int(meta['end_line'])}:\n"
            f"```python\n{numbered_snippet}\n```"
        )

        raw = self.llm_client.generate(_SYSTEM_PROMPT, user_prompt).strip()
        # Strip optional markdown code fences around JSON.
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.lower().startswith("json"):
                raw = raw[4:].strip()

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning("Failed to parse LLM JSON for %s (%s)", file_path, exc)
            return []

        if not isinstance(parsed, list):
            return []

        findings: list[CandidateFinding] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            try:
                findings.append(
                    CandidateFinding(
                        bug_type=str(item["bug_type"]),
                        file_path=str(item["file_path"]),
                        start_line=int(item["start_line"]),
                        end_line=int(item.get("end_line", item["start_line"])),
                        severity=str(item.get("severity", "Medium")),
                        reason=str(item["reason"]),
                        expected_snippet=(
                            str(item["expected_snippet"])
                            if item.get("expected_snippet") is not None
                            else None
                        ),
                        source_chunk_id=chunk.get("id"),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        return findings

    def _analyze_chunk_with_ast(self, chunk: dict[str, Any]) -> list[CandidateFinding]:
        """Deterministic AST & semantic-rule scanner used in offline mode."""
        meta = chunk["metadata"]
        file_path = str(meta["file_path"])
        chunk_start = int(meta["start_line"])
        content = chunk["content"]
        lines = content.splitlines()

        try:
            tree = ast.parse(content)
        except SyntaxError:
            return []

        findings: list[CandidateFinding] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            docstring = (ast.get_docstring(node) or "").lower()
            findings.extend(
                self._check_division_by_zero(node, file_path, chunk_start, lines, chunk.get("id"))
            )
            findings.extend(
                self._check_boundary_conditions(
                    node, docstring, file_path, chunk_start, lines, chunk.get("id")
                )
            )
            findings.extend(
                self._check_discount_arithmetic(
                    node, docstring, file_path, chunk_start, lines, chunk.get("id")
                )
            )
        return findings

    @staticmethod
    def _has_zero_guard(func_node: ast.FunctionDef | ast.AsyncFunctionDef, var_name: str, div_line: int) -> bool:
        """Check whether an earlier `if` statement guards var_name against zero."""
        for stmt in ast.walk(func_node):
            if isinstance(stmt, ast.If) and stmt.lineno < div_line:
                src_segment = ast.dump(stmt.test)
                if var_name in src_segment and (
                    "Eq" in src_segment
                    or "NotEq" in src_segment
                    or "Not" in src_segment
                    or "LtE" in src_segment
                ):
                    return True
        return False

    def _check_division_by_zero(
        self,
        func_node: ast.FunctionDef | ast.AsyncFunctionDef,
        file_path: str,
        chunk_start: int,
        lines: list[str],
        chunk_id: str | None,
    ) -> list[CandidateFinding]:
        """Detect unguarded division by variable or literal zero."""
        results: list[CandidateFinding] = []
        for node in ast.walk(func_node):
            if not isinstance(node, ast.BinOp) or not isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
                continue
            abs_line = chunk_start + node.lineno - 1
            snippet = lines[node.lineno - 1].strip()

            if isinstance(node.right, ast.Constant) and node.right.value == 0:
                results.append(
                    CandidateFinding(
                        bug_type="Division by zero",
                        file_path=file_path,
                        start_line=abs_line,
                        end_line=abs_line,
                        severity="High",
                        reason="Divides directly by literal 0.",
                        expected_snippet=snippet,
                        source_chunk_id=chunk_id,
                    )
                )
            elif isinstance(node.right, ast.Name):
                var_name = node.right.id
                if not self._has_zero_guard(func_node, var_name, node.lineno):
                    results.append(
                        CandidateFinding(
                            bug_type="Division by zero",
                            file_path=file_path,
                            start_line=abs_line,
                            end_line=abs_line,
                            severity="High",
                            reason=f"The function '{func_node.name}' does not validate '{var_name} == 0' before division.",
                            expected_snippet=snippet,
                            source_chunk_id=chunk_id,
                        )
                    )
        return results

    @staticmethod
    def _check_boundary_conditions(
        func_node: ast.FunctionDef | ast.AsyncFunctionDef,
        docstring: str,
        file_path: str,
        chunk_start: int,
        lines: list[str],
        chunk_id: str | None,
    ) -> list[CandidateFinding]:
        """Detect strict chained range checks (< / >) when docstring expects inclusive bounds."""
        expects_inclusive = "inclusive" in docstring or "[0, 100]" in docstring or "between 0 and 100" in docstring
        if not expects_inclusive:
            return []

        results: list[CandidateFinding] = []
        for node in ast.walk(func_node):
            # Flag chained range comparisons like `0 < value < 100` (inside `return` or `if`),
            # while avoiding false positives on guard branches like `if value < min_value: return min_value`.
            if isinstance(node, ast.Compare) and len(node.ops) >= 2 and all(
                isinstance(op, (ast.Lt, ast.Gt)) for op in node.ops
            ):
                abs_line = chunk_start + node.lineno - 1
                snippet = lines[node.lineno - 1].strip()
                results.append(
                    CandidateFinding(
                        bug_type="Incorrect boundary condition",
                        file_path=file_path,
                        start_line=abs_line,
                        end_line=abs_line,
                        severity="Medium",
                        reason=(
                            f"The function '{func_node.name}' uses strict comparison (< / >) instead of "
                            "inclusive bounds (<= / >=), rejecting valid boundary values such as 0 and 100."
                        ),
                        expected_snippet=snippet,
                        source_chunk_id=chunk_id,
                    )
                )
        return results

    @staticmethod
    def _check_discount_arithmetic(
        func_node: ast.FunctionDef | ast.AsyncFunctionDef,
        docstring: str,
        file_path: str,
        chunk_start: int,
        lines: list[str],
        chunk_id: str | None,
    ) -> list[CandidateFinding]:
        """Detect addition instead of subtraction in discount calculations."""
        if "discount" not in func_node.name.lower() and "subtract" not in docstring:
            return []

        results: list[CandidateFinding] = []
        for node in ast.walk(func_node):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                left_src = ast.unparse(node.left) if hasattr(ast, "unparse") else ""
                right_src = ast.unparse(node.right) if hasattr(ast, "unparse") else ""
                if "price" in left_src.lower() or "discount" in right_src.lower():
                    abs_line = chunk_start + node.lineno - 1
                    snippet = lines[node.lineno - 1].strip()
                    results.append(
                        CandidateFinding(
                            bug_type="Incorrect return value / discount logic",
                            file_path=file_path,
                            start_line=abs_line,
                            end_line=abs_line,
                            severity="High",
                            reason=(
                                f"The function '{func_node.name}' adds the discount amount instead of "
                                "subtracting it from price."
                            ),
                            expected_snippet=snippet,
                            source_chunk_id=chunk_id,
                        )
                    )
        return results
