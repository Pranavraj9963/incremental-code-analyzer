"""Evidence verification gate preventing hallucinated paths or line numbers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CandidateFinding:
    """Raw bug candidate returned by an LLM or static analyzer before verification."""

    bug_type: str
    file_path: str
    start_line: int
    end_line: int
    severity: str
    reason: str
    expected_snippet: str | None = None
    source_chunk_id: str | None = None


@dataclass(slots=True)
class VerifiedEvidence:
    """Source-grounded evidence read directly from the real repository file."""

    file_path: str
    start_line: int
    end_line: int
    problematic_code: str
    numbered_lines: list[str]
    source_chunk_id: str | None = None


@dataclass(slots=True)
class BugReport:
    """Verified bug report guaranteed to map to existing files and line numbers."""

    bug_type: str
    file_path: str
    start_line: int
    end_line: int
    severity: str
    reason: str
    evidence: VerifiedEvidence

    def format_text(self) -> str:
        """Render human-readable report matching standard audit output."""
        line_label = (
            str(self.start_line)
            if self.start_line == self.end_line
            else f"{self.start_line}-{self.end_line}"
        )
        evidence_block = "\n".join(f"  {line}" for line in self.evidence.numbered_lines)
        return (
            f"Bug: {self.bug_type}\n"
            f"File: {self.file_path}\n"
            f"Line: {line_label}\n"
            f"Severity: {self.severity}\n"
            f"Reason: {self.reason}\n"
            f"Evidence:\n{evidence_block}"
        )


class EvidenceGenerator:
    """Validates candidate bug findings against actual files on disk."""

    VALID_SEVERITIES = frozenset({"High", "Medium", "Low"})

    def __init__(self, repo_path: str | Path) -> None:
        self.repo_path = Path(repo_path).resolve()

    def _resolve_safe_path(self, rel_path: str) -> Path | None:
        """Ensure rel_path exists inside repo_path and does not escape via traversal."""
        if not rel_path or Path(rel_path).is_absolute():
            return None
        candidate = (self.repo_path / rel_path).resolve()
        try:
            candidate.relative_to(self.repo_path)
        except ValueError:
            return None
        if not candidate.is_file():
            return None
        return candidate

    def verify_finding(self, candidate: CandidateFinding) -> BugReport | None:
        """Verify path, line bounds, and code snippet against disk; return None if invalid."""
        normalized_path = candidate.file_path.replace("\\", "/")
        if normalized_path.startswith("./"):
            normalized_path = normalized_path[2:]
        if ".." in Path(normalized_path).parts:
            logger.warning("Rejected path traversal attempt: %s", candidate.file_path)
            return None

        abs_path = self._resolve_safe_path(normalized_path)
        if abs_path is None:
            logger.warning("Rejected hallucinated/missing file path: %s", candidate.file_path)
            return None

        lines = abs_path.read_text(encoding="utf-8").splitlines()
        total_lines = len(lines)
        if (
            candidate.start_line < 1
            or candidate.end_line < candidate.start_line
            or candidate.end_line > total_lines
        ):
            logger.warning(
                "Rejected out-of-bounds lines %d-%d for %s (total=%d)",
                candidate.start_line,
                candidate.end_line,
                normalized_path,
                total_lines,
            )
            return None

        actual_slice = lines[candidate.start_line - 1 : candidate.end_line]
        actual_code = "\n".join(actual_slice)

        # If a snippet was claimed, ensure it actually matches the lines on disk.
        if candidate.expected_snippet is not None:
            expected_clean = candidate.expected_snippet.strip()
            actual_clean = actual_code.strip()
            if expected_clean and expected_clean not in actual_clean and actual_clean not in expected_clean:
                logger.warning(
                    "Rejected mismatched code snippet at %s:%d-%d",
                    normalized_path,
                    candidate.start_line,
                    candidate.end_line,
                )
                return None

        # Build numbered evidence lines directly from the real source file (never LLM memory).
        context_start = max(1, candidate.start_line - 1)
        context_end = min(total_lines, candidate.end_line + 1)
        numbered = [
            f"{ln:>4} | {lines[ln - 1]}"
            for ln in range(context_start, context_end + 1)
        ]

        severity = candidate.severity.capitalize()
        if severity not in self.VALID_SEVERITIES:
            severity = "Medium"

        evidence = VerifiedEvidence(
            file_path=normalized_path,
            start_line=candidate.start_line,
            end_line=candidate.end_line,
            problematic_code=actual_code,
            numbered_lines=numbered,
            source_chunk_id=candidate.source_chunk_id,
        )

        return BugReport(
            bug_type=candidate.bug_type,
            file_path=normalized_path,
            start_line=candidate.start_line,
            end_line=candidate.end_line,
            severity=severity,
            reason=candidate.reason,
            evidence=evidence,
        )
