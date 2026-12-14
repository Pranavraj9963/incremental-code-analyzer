"""Strict unified-diff parser, safety checker, and syntax validator."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from patching.patch_generator import ProposedPatch

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

_UNSAFE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\beval\s*\(", "Use of eval() is disallowed in automated patches."),
    (r"\bexec\s*\(", "Use of exec() is disallowed in automated patches."),
    (r"\bos\.system\s*\(", "Use of os.system() is disallowed in automated patches."),
    (r"\b__import__\s*\(", "Dynamic __import__() is disallowed in automated patches."),
    (r"shell\s*=\s*True", "subprocess shell=True is disallowed in automated patches."),
    (r"\bshutil\.rmtree\s*\(", "Destructive shutil.rmtree() is disallowed in automated patches."),
)


@dataclass(slots=True)
class PatchValidationResult:
    """Outcome of validating a unified diff against the target repository."""

    is_valid: bool
    file_path: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    patched_preview: str | None = None


class PatchValidator:
    """Validates unified diffs in memory without touching original repository files."""

    def __init__(self, repo_path: str | Path) -> None:
        self.repo_path = Path(repo_path).resolve()

    def _resolve_target(self, rel_path: str) -> Path | None:
        """Ensure rel_path is safe, inside repo_path, and points to an existing file."""
        cleaned = rel_path.replace("\\", "/")
        if cleaned.startswith("a/") or cleaned.startswith("b/"):
            cleaned = cleaned[2:]
        if not cleaned or Path(cleaned).is_absolute() or ".." in Path(cleaned).parts:
            return None
        resolved = (self.repo_path / cleaned).resolve()
        try:
            resolved.relative_to(self.repo_path)
        except ValueError:
            return None
        if not resolved.is_file():
            return None
        return resolved

    @staticmethod
    def _extract_diff_target_path(unified_diff: str) -> str | None:
        """Extract relative file path from `+++ b/...` or `--- a/...` headers."""
        for line in unified_diff.splitlines():
            if line.startswith("+++ "):
                raw = line[4:].strip()
                if raw == "/dev/null":
                    return None
                return raw[2:] if raw.startswith("b/") else raw
        return None

    @staticmethod
    def apply_diff_in_memory(original_text: str, unified_diff: str) -> str:
        """Apply unified diff hunks strictly to original_text in memory and return patched text."""
        diff_lines = unified_diff.splitlines()
        if not diff_lines:
            raise ValueError("Empty unified diff.")

        original_lines = original_text.splitlines()
        has_trailing_newline = original_text.endswith("\n") or unified_diff.endswith("\n")

        # Skip file header lines (`---`, `+++`) to reach first `@@` hunk.
        idx = 0
        while idx < len(diff_lines) and not diff_lines[idx].startswith("@@"):
            if diff_lines[idx].startswith("--- ") or diff_lines[idx].startswith("+++ "):
                idx += 1
                continue
            if diff_lines[idx].strip() == "":
                idx += 1
                continue
            raise ValueError(f"Malformed diff header line: {diff_lines[idx]!r}")

        if idx >= len(diff_lines):
            raise ValueError("Unified diff contains no @@ hunk headers.")

        result_lines: list[str] = []
        orig_cursor = 0  # 0-based index into original_lines

        while idx < len(diff_lines):
            header = diff_lines[idx]
            match = _HUNK_HEADER_RE.match(header)
            if not match:
                raise ValueError(f"Malformed hunk header: {header!r}")

            old_start = int(match.group(1))
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            idx += 1

            hunk_start_idx = max(0, old_start - 1)
            if hunk_start_idx < orig_cursor:
                raise ValueError("Overlapping or out-of-order diff hunks.")

            # Copy untouched lines before this hunk.
            result_lines.extend(original_lines[orig_cursor:hunk_start_idx])
            orig_cursor = hunk_start_idx

            seen_old = 0
            seen_new = 0
            while idx < len(diff_lines) and not diff_lines[idx].startswith("@@"):
                line = diff_lines[idx]
                if line.startswith("\\ No newline at end of file"):
                    idx += 1
                    continue
                if not line:
                    raise ValueError("Malformed empty line inside diff hunk (expected leading space/'+'/'-').")

                prefix = line[0]
                payload = line[1:]
                if prefix == " ":
                    if orig_cursor >= len(original_lines) or original_lines[orig_cursor] != payload:
                        actual = original_lines[orig_cursor] if orig_cursor < len(original_lines) else "<EOF>"
                        raise ValueError(
                            f"Context mismatch at line {orig_cursor + 1}: expected {payload!r}, found {actual!r}"
                        )
                    result_lines.append(payload)
                    orig_cursor += 1
                    seen_old += 1
                    seen_new += 1
                elif prefix == "-":
                    if orig_cursor >= len(original_lines) or original_lines[orig_cursor] != payload:
                        actual = original_lines[orig_cursor] if orig_cursor < len(original_lines) else "<EOF>"
                        raise ValueError(
                            f"Deletion mismatch at line {orig_cursor + 1}: expected {payload!r}, found {actual!r}"
                        )
                    orig_cursor += 1
                    seen_old += 1
                elif prefix == "+":
                    result_lines.append(payload)
                    seen_new += 1
                else:
                    raise ValueError(f"Invalid diff line prefix {prefix!r} in line {line!r}")
                idx += 1

            if seen_old != old_count or seen_new != new_count:
                raise ValueError(
                    f"Hunk line count mismatch: expected -{old_count}/+{new_count}, got -{seen_old}/+{seen_new}"
                )

        # Copy remaining untouched lines after the last hunk.
        result_lines.extend(original_lines[orig_cursor:])
        output = "\n".join(result_lines)
        if has_trailing_newline and output and not output.endswith("\n"):
            output += "\n"
        return output

    @staticmethod
    def _top_level_symbols(source: str) -> set[str]:
        """Extract top-level function and class names for unrelated-code preservation check."""
        tree = ast.parse(source)
        return {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }

    def validate_patch(
        self,
        patch: ProposedPatch | str,
        expected_file_path: str | None = None,
    ) -> PatchValidationResult:
        """Validate unified diff structure, context match, Python syntax, safety, and scope."""
        unified_diff = patch.unified_diff if isinstance(patch, ProposedPatch) else patch
        diff_path = expected_file_path or (
            patch.file_path if isinstance(patch, ProposedPatch) else self._extract_diff_target_path(unified_diff)
        )

        if not diff_path:
            return PatchValidationResult(
                is_valid=False,
                file_path="<unknown>",
                errors=["Could not determine target file path from unified diff."],
            )

        errors: list[str] = []
        abs_target = self._resolve_target(diff_path)
        if abs_target is None:
            return PatchValidationResult(
                is_valid=False,
                file_path=diff_path,
                errors=[f"Invalid, missing, or unsafe target file path: {diff_path}"],
            )

        # Check newly added lines for dangerous patterns.
        added_lines = [
            line[1:]
            for line in unified_diff.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        if not added_lines and not any(
            line.startswith("-") and not line.startswith("---") for line in unified_diff.splitlines()
        ):
            return PatchValidationResult(
                is_valid=False,
                file_path=diff_path,
                errors=["Patch contains no actual additions or deletions."],
            )

        for added in added_lines:
            for pattern, message in _UNSAFE_PATTERNS:
                if re.search(pattern, added):
                    errors.append(f"Unsafe code detected ({added.strip()}): {message}")

        original_text = abs_target.read_text(encoding="utf-8")
        try:
            patched_text = self.apply_diff_in_memory(original_text, unified_diff)
        except ValueError as exc:
            errors.append(f"Diff application failed: {exc}")
            return PatchValidationResult(is_valid=False, file_path=diff_path, errors=errors)

        # Verify patched Python syntax is valid.
        try:
            ast.parse(patched_text, filename=diff_path)
        except SyntaxError as exc:
            errors.append(f"Patched file has invalid Python syntax (line {exc.lineno}): {exc.msg}")
            return PatchValidationResult(is_valid=False, file_path=diff_path, errors=errors)

        # Verify unrelated top-level functions/classes were not accidentally deleted.
        try:
            before_symbols = self._top_level_symbols(original_text)
            after_symbols = self._top_level_symbols(patched_text)
            removed_symbols = sorted(before_symbols - after_symbols)
            if removed_symbols:
                errors.append(
                    f"Patch removes unrelated top-level symbol(s): {', '.join(removed_symbols)}"
                )
        except SyntaxError:
            pass

        return PatchValidationResult(
            is_valid=len(errors) == 0,
            file_path=diff_path,
            errors=errors,
            patched_preview=patched_text if not errors else None,
        )
