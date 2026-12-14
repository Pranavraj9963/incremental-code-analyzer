"""Unit tests for unified diff patch generation and safety/syntax validation."""

from __future__ import annotations

from pathlib import Path

from analysis.bug_detector import BugDetector
from indexing.hash_manager import HashManager
from indexing.incremental_indexer import IncrementalIndexer
from patching.patch_generator import PatchGenerator
from patching.patch_validator import PatchValidator
from rag.vector_store import ChromaVectorStore


def test_generates_and_validates_patches_without_modifying_originals(tmp_path: Path) -> None:
    """PatchGenerator & PatchValidator must produce valid diffs while leaving repo untouched."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    before_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m.json").scan_repository().items()
    }

    hash_manager = HashManager(repo_path=repo, manifest_path=tmp_path / "manifest.json")
    vector_store = ChromaVectorStore(persist_directory=tmp_path / "chroma")
    IncrementalIndexer(repo_path=repo, hash_manager=hash_manager, vector_store=vector_store).index_repository()

    reports = BugDetector(repo_path=repo, vector_store=vector_store).detect_bugs(
        target_files=["calculator.py", "validator.py", "utils.py"]
    )
    generator = PatchGenerator(repo_path=repo)
    validator = PatchValidator(repo_path=repo)

    assert len(reports) == 3
    for report in reports:
        patch = generator.generate_patch(report)
        assert f"--- a/{report.file_path}" in patch.unified_diff
        assert f"+++ b/{report.file_path}" in patch.unified_diff
        assert "@@" in patch.unified_diff

        validation = validator.validate_patch(patch)
        assert validation.is_valid is True, f"Unexpected errors for {report.file_path}: {validation.errors}"
        assert validation.patched_preview is not None

    # Original files must remain 100% unmodified!
    after_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m2.json").scan_repository().items()
    }
    assert before_hashes == after_hashes


def test_validator_rejects_malformed_syntax_unsafe_and_destructive_patches() -> None:
    """PatchValidator must reject malformed, unsafe, stale, syntax-broken, and destructive diffs."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    validator = PatchValidator(repo_path=repo)

    # 1. Malformed diff without hunks
    bad_format = validator.validate_patch("not a valid diff at all", expected_file_path="calculator.py")
    assert bad_format.is_valid is False

    # 2. Stale / mismatched context diff
    stale_diff = (
        "--- a/calculator.py\n"
        "+++ b/calculator.py\n"
        "@@ -7,3 +7,3 @@\n"
        " def non_existent_func():\n"
        "-    return 1\n"
        "+    return 2\n"
    )
    stale_result = validator.validate_patch(stale_diff)
    assert stale_result.is_valid is False
    assert any("mismatch" in err.lower() for err in stale_result.errors)

    import difflib

    calc_lines = (repo / "calculator.py").read_text(encoding="utf-8").splitlines()
    div_idx = next(i for i, ln in enumerate(calc_lines) if ln.strip() == "return a / b")
    add_idx = next(i for i, ln in enumerate(calc_lines) if ln.strip().startswith("def add("))

    # 3. Syntax error introduced by patch
    bad_syntax_lines = list(calc_lines)
    bad_syntax_lines[div_idx] = "    return a / ("
    syntax_error_diff = "\n".join(
        difflib.unified_diff(calc_lines, bad_syntax_lines, fromfile="a/calculator.py", tofile="b/calculator.py", lineterm="")
    ) + "\n"
    syntax_result = validator.validate_patch(syntax_error_diff)
    assert syntax_result.is_valid is False
    assert any("syntax" in err.lower() for err in syntax_result.errors)

    # 4. Unsafe code injection (`eval`)
    unsafe_lines = list(calc_lines)
    unsafe_lines.insert(div_idx, "    eval('print(1)')")
    unsafe_diff = "\n".join(
        difflib.unified_diff(calc_lines, unsafe_lines, fromfile="a/calculator.py", tofile="b/calculator.py", lineterm="")
    ) + "\n"
    unsafe_result = validator.validate_patch(unsafe_diff)
    assert unsafe_result.is_valid is False
    assert any("unsafe" in err.lower() for err in unsafe_result.errors)

    # 5. Unrelated symbol deletion (deleting `add` function)
    destructive_lines = calc_lines[:add_idx] + calc_lines[add_idx + 3 :]
    destructive_diff = "\n".join(
        difflib.unified_diff(calc_lines, destructive_lines, fromfile="a/calculator.py", tofile="b/calculator.py", lineterm="")
    ) + "\n"
    destructive_result = validator.validate_patch(destructive_diff)
    assert destructive_result.is_valid is False
    assert any("unrelated" in err.lower() for err in destructive_result.errors)
