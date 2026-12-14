"""Unified Git diff patch generation from verified bug reports."""

from __future__ import annotations

import ast
import difflib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from analysis.evidence_generator import BugReport
from rag.llm_client import BaseLLMClient, OfflineHeuristicLLMClient, create_llm_client

logger = logging.getLogger(__name__)

_PATCH_SYSTEM_PROMPT = """You are a senior Python engineer fixing a single verified bug.
Preserve all unrelated code, formatting, and docstrings.
Return ONLY valid JSON with keys:
- "replacement_lines": array of strings replacing lines [start_line..end_line] (preserving indentation)
- "explanation": concise 1-2 sentence explanation of why the fix resolves the bug."""


@dataclass(slots=True)
class ProposedPatch:
    """Represents a generated unified diff patch prior to validation or application."""

    file_path: str
    bug_type: str
    unified_diff: str
    original_code: str
    proposed_code: str
    changed_lines: list[str]
    explanation: str

    def format_preview(self) -> str:
        """Render human-readable summary showing original, proposed, and unified diff."""
        changed = "\n".join(self.changed_lines)
        return (
            f"=== Proposed Patch for {self.file_path} ({self.bug_type}) ===\n"
            f"Explanation: {self.explanation}\n\n"
            f"Original Code:\n{self.original_code}\n\n"
            f"Proposed Code:\n{self.proposed_code}\n\n"
            f"Changed Lines:\n{changed}\n\n"
            f"Unified Diff:\n{self.unified_diff}"
        )


class PatchGenerator:
    """Generates minimal, unrelated-code-preserving unified diffs without modifying disk files."""

    def __init__(
        self,
        repo_path: str | Path,
        llm_client: BaseLLMClient | None = None,
    ) -> None:
        self.repo_path = Path(repo_path).resolve()
        self.llm_client = llm_client or create_llm_client()

    def generate_patch(self, report: BugReport) -> ProposedPatch:
        """Read target file (read-only) and build a unified diff fixing report."""
        target_path = (self.repo_path / report.file_path).resolve()
        if not target_path.is_file():
            raise FileNotFoundError(f"Target file does not exist: {report.file_path}")

        original_text = target_path.read_text(encoding="utf-8")
        original_lines = original_text.splitlines()

        if not isinstance(self.llm_client, OfflineHeuristicLLMClient):
            replacement_lines, explanation = self._generate_with_llm(report, original_lines)
        else:
            replacement_lines, explanation = self._generate_offline_fix(report, original_lines)

        start_idx = report.start_line - 1
        end_idx = report.end_line
        updated_lines = [
            *original_lines[:start_idx],
            *replacement_lines,
            *original_lines[end_idx:],
        ]

        diff_lines = list(
            difflib.unified_diff(
                original_lines,
                updated_lines,
                fromfile=f"a/{report.file_path}",
                tofile=f"b/{report.file_path}",
                lineterm="",
                n=3,
            )
        )
        unified_diff = "\n".join(diff_lines) + ("\n" if diff_lines else "")

        changed_lines = [
            line
            for line in diff_lines
            if (line.startswith("+") or line.startswith("-"))
            and not line.startswith("+++")
            and not line.startswith("---")
        ]

        return ProposedPatch(
            file_path=report.file_path,
            bug_type=report.bug_type,
            unified_diff=unified_diff,
            original_code="\n".join(original_lines[start_idx:end_idx]),
            proposed_code="\n".join(replacement_lines),
            changed_lines=changed_lines,
            explanation=explanation,
        )

    def _generate_with_llm(
        self,
        report: BugReport,
        original_lines: list[str],
    ) -> tuple[list[str], str]:
        """Ask configured LLM for minimal replacement lines around the verified bug."""
        ctx_start = max(1, report.start_line - 5)
        ctx_end = min(len(original_lines), report.end_line + 5)
        numbered_context = "\n".join(
            f"{ln}: {original_lines[ln - 1]}" for ln in range(ctx_start, ctx_end + 1)
        )
        user_prompt = (
            f"File: {report.file_path}\n"
            f"Bug: {report.bug_type} (Severity: {report.severity})\n"
            f"Target Lines to Replace: {report.start_line}-{report.end_line}\n"
            f"Reason: {report.reason}\n\n"
            f"Context:\n```python\n{numbered_context}\n```"
        )
        raw = self.llm_client.generate(_PATCH_SYSTEM_PROMPT, user_prompt).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.lower().startswith("json"):
                raw = raw[4:].strip()

        try:
            payload = json.loads(raw)
            replacement_lines = [str(line) for line in payload["replacement_lines"]]
            explanation = str(payload.get("explanation", "LLM-generated bug fix."))
            if replacement_lines:
                return replacement_lines, explanation
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            logger.warning("LLM patch response invalid (%s); falling back to offline fix.", exc)

        return self._generate_offline_fix(report, original_lines)

    def _generate_offline_fix(
        self,
        report: BugReport,
        original_lines: list[str],
    ) -> tuple[list[str], str]:
        """Deterministic, minimal fix generator for common seeded bug classes."""
        target_slice = original_lines[report.start_line - 1 : report.end_line]
        first_line = target_slice[0] if target_slice else ""
        indent = first_line[: len(first_line) - len(first_line.lstrip())]
        bug_lower = report.bug_type.lower()

        if "division by zero" in bug_lower:
            denom_name = self._extract_denominator_name(first_line.strip()) or "b"
            replacement = [
                f"{indent}if {denom_name} == 0:",
                f'{indent}    raise ValueError("Cannot divide by zero.")',
                *target_slice,
            ]
            explanation = (
                f"Validates that denominator '{denom_name}' is non-zero before division "
                "and raises an explicit ValueError('Cannot divide by zero.')."
            )
            return replacement, explanation

        if "boundary" in bug_lower:
            fixed_slice = [
                self._relax_strict_bounds(line) for line in target_slice
            ]
            explanation = (
                "Replaces strict '<' / '>' boundary operators with inclusive '<=' / '>=' "
                "so valid boundary values (0 and 100) are accepted."
            )
            return fixed_slice, explanation

        if "discount" in bug_lower or "return value" in bug_lower:
            fixed_slice = [
                re.sub(r"(\bprice\b\s*)\+(\s*discount_amount\b)", r"\1-\2", line)
                for line in target_slice
            ]
            explanation = (
                "Subtracts discount_amount from price instead of adding it, "
                "producing the true discounted total."
            )
            return fixed_slice, explanation

        raise ValueError(f"Unsupported offline patch generation for bug type: {report.bug_type}")

    @staticmethod
    def _extract_denominator_name(statement: str) -> str | None:
        """Extract denominator identifier from a division expression using AST."""
        try:
            tree = ast.parse(statement)
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
                if isinstance(node.right, ast.Name):
                    return node.right.id
        return None

    @staticmethod
    def _relax_strict_bounds(line: str) -> str:
        """Convert strict range comparisons like `0 < value < 100` to `0 <= value <= 100`."""
        updated = re.sub(r"(?<![<>=!])<(?!=)", "<=", line)
        updated = re.sub(r"(?<![<>=!])>(?!=)", ">=", updated)
        return updated
