"""Unit tests for patch acceptance, rejection of failing patches, backups, and rollback."""

from __future__ import annotations

import difflib
import shutil
from pathlib import Path

from analysis.bug_detector import BugDetector
from indexing.hash_manager import HashManager
from indexing.incremental_indexer import IncrementalIndexer
from patching.patch_applier import PatchApplier
from patching.patch_generator import PatchGenerator, ProposedPatch
from rag.vector_store import ChromaVectorStore
from testing.rollback import RollbackManager
from testing.test_runner import IsolatedTestRunner


def _copy_repo(tmp_path: Path) -> Path:
    """Create a disposable copy of the synthetic repository for safe apply/rollback tests."""
    src = Path(__file__).resolve().parents[1] / "repository"
    dst = tmp_path / "repo_copy"
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
    return dst


def test_failing_patch_is_rejected_even_with_auto_approve_and_leaves_repo_unchanged(tmp_path: Path) -> None:
    """An incorrect patch (returning 0 on divide-by-zero) must fail tests, be rejected, and never apply."""
    repo = _copy_repo(tmp_path)
    before_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m1.json").scan_repository().items()
    }

    calc_lines = (repo / "calculator.py").read_text(encoding="utf-8").splitlines()
    div_idx = next(i for i, ln in enumerate(calc_lines) if ln.strip() == "return a / b")
    bad_lines = list(calc_lines)
    # Wrong fix: returns 0.0 instead of raising ValueError("Cannot divide by zero.")
    bad_lines[div_idx : div_idx + 1] = [
        "    if b == 0:",
        "        return 0.0",
        "    return a / b",
    ]
    bad_diff = "\n".join(
        difflib.unified_diff(
            calc_lines,
            bad_lines,
            fromfile="a/calculator.py",
            tofile="b/calculator.py",
            lineterm="",
        )
    ) + "\n"

    bad_patch = ProposedPatch(
        file_path="calculator.py",
        bug_type="Division by zero",
        unified_diff=bad_diff,
        original_code="    return a / b",
        proposed_code="    if b == 0:\n        return 0.0\n    return a / b",
        changed_lines=["+    if b == 0:", "+        return 0.0"],
        explanation="Incorrectly returns 0.0 instead of raising ValueError.",
    )

    applier = PatchApplier(
        repo_path=repo,
        test_runner=IsolatedTestRunner(timeout_seconds=20.0),
        rollback_manager=RollbackManager(repo, backup_root=tmp_path / "backups"),
    )
    evaluation = applier.evaluate_patches([bad_patch], test_targets=["tests/test_calculator.py"])

    assert evaluation.status == "rejected"
    assert evaluation.is_validated is False
    assert evaluation.sandbox_discarded is True
    assert evaluation.failure_report is not None
    assert "tests/test_calculator.py::test_divide_by_zero_raises_value_error" in evaluation.failure_report.failed_tests

    # Even if auto_approve=True is passed, failing patches MUST NEVER be applied!
    apply_res = applier.apply_if_approved(evaluation, auto_approve=True)
    assert apply_res.applied is False
    assert apply_res.status == "rejected"

    after_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m2.json").scan_repository().items()
    }
    assert before_hashes == after_hashes


def test_passing_patch_approval_backup_and_deliberate_rollback(tmp_path: Path) -> None:
    """Validated patches wait for approval, create a backup on apply, and restore cleanly on rollback."""
    repo = _copy_repo(tmp_path)
    original_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m1.json").scan_repository().items()
    }

    hm = HashManager(repo, tmp_path / "manifest.json")
    vs = ChromaVectorStore(tmp_path / "chroma")
    IncrementalIndexer(repo, hm, vs).index_repository()
    reports = BugDetector(repo, vs).detect_bugs(
        target_files=["calculator.py", "validator.py", "utils.py"]
    )
    patches = [PatchGenerator(repo).generate_patch(r) for r in reports]

    rollback_mgr = RollbackManager(repo, backup_root=tmp_path / "backups")
    applier = PatchApplier(
        repo_path=repo,
        test_runner=IsolatedTestRunner(timeout_seconds=20.0),
        rollback_manager=rollback_mgr,
    )

    evaluation = applier.evaluate_patches(patches)
    assert evaluation.status == "validated"
    assert evaluation.is_validated is True
    assert evaluation.test_result is not None
    assert evaluation.test_result.passed_count == 11

    # 1. User declines approval -> repo remains unchanged.
    declined = applier.apply_if_approved(evaluation, approve_fn=lambda _: False)
    assert declined.applied is False
    assert declined.status == "declined_by_user"
    assert {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m2.json").scan_repository().items()
    } == original_hashes

    # 2. User approves -> backup created, files updated, repo tests now pass!
    applied = applier.apply_if_approved(evaluation, approve_fn=lambda _: True)
    assert applied.applied is True
    assert applied.status == "applied"
    assert applied.checkpoint is not None
    assert sorted(applied.modified_files) == ["calculator.py", "utils.py", "validator.py"]

    post_apply_test = IsolatedTestRunner(timeout_seconds=20.0).run_pytest(repo)
    assert post_apply_test.passed is True
    assert post_apply_test.passed_count == 11

    # 3. Deliberate rollback restores exact original pre-patch hashes!
    restored = rollback_mgr.rollback_to_checkpoint(applied.checkpoint)
    assert sorted(restored) == ["calculator.py", "utils.py", "validator.py"]
    restored_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m3.json").scan_repository().items()
    }
    assert restored_hashes == original_hashes


def test_atomic_batch_rollback_when_second_patch_fails_mid_apply(tmp_path: Path) -> None:
    """If a multi-file apply fails on file #2, file #1 is automatically rolled back."""
    repo = _copy_repo(tmp_path)
    original_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m1.json").scan_repository().items()
    }

    hm = HashManager(repo, tmp_path / "manifest.json")
    vs = ChromaVectorStore(tmp_path / "chroma")
    IncrementalIndexer(repo, hm, vs).index_repository()
    reports = BugDetector(repo, vs).detect_bugs(
        target_files=["calculator.py", "validator.py", "utils.py"]
    )
    patches = [PatchGenerator(repo).generate_patch(r) for r in reports]

    rollback_mgr = RollbackManager(repo, backup_root=tmp_path / "backups")
    applier = PatchApplier(
        repo_path=repo,
        test_runner=IsolatedTestRunner(timeout_seconds=20.0),
        rollback_manager=rollback_mgr,
    )
    evaluation = applier.evaluate_patches(patches)
    assert evaluation.is_validated is True

    # Mutate validator.py on disk right before apply_if_approved so patch #3 (validator.py) fails context check!
    (repo / "validator.py").write_text("# external concurrent edit\n", encoding="utf-8")
    res = applier.apply_if_approved(evaluation, auto_approve=True)

    assert res.applied is False
    assert res.status == "rolled_back_on_error"
    #calculator.py and utils.py (patched earlier in the loop) must be rolled back to their pre-apply state!
    assert HashManager.calculate_sha256(repo / "calculator.py") == original_hashes["calculator.py"]
    assert HashManager.calculate_sha256(repo / "utils.py") == original_hashes["utils.py"]
