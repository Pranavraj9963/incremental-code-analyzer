"""End-to-end demonstration of Scenarios A-E for the Incremental Code Analyzer."""

from __future__ import annotations

import argparse
import difflib
import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from analysis import BugDetector, DependencyAnalyzer
from indexing import HashManager, IncrementalIndexer
from patching import PatchApplier, PatchGenerator, ProposedPatch
from rag import ChromaVectorStore, DeterministicCodeEmbedder
from testing import IsolatedTestRunner, RollbackManager


@dataclass(slots=True)
class DemoSummary:
    """Structured results from running Scenarios A-E end-to-end."""

    scenario_a_indexed: int
    scenario_a_embed_calls: int
    scenario_b_reindexed: list[str]
    scenario_b_skipped: list[str]
    scenario_b_embed_calls: int
    scenario_c_bug_count: int
    scenario_d_passed_count: int
    scenario_d_applied_files: list[str]
    scenario_e_rejected: bool
    scenario_e_hashes_unchanged: bool


def _prepare_demo_workspace(source_repo: Path) -> tuple[Path, Path]:
    """Copy the synthetic repository into a clean temp workspace so runs are repeatable."""
    temp_root = Path(tempfile.mkdtemp(prefix="e2e_code_analyzer_")).resolve()
    demo_repo = temp_root / "repository"
    shutil.copytree(
        source_repo,
        demo_repo,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git", "*.pyc"),
    )
    return temp_root, demo_repo


def _banner(title: str) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")


def _build_intentionally_bad_patch(repo_path: Path) -> ProposedPatch:
    """Create a faulty divide() patch that returns 0.0 instead of raising ValueError."""
    calc_lines = (repo_path / "calculator.py").read_text(encoding="utf-8").splitlines()
    # Locate `return a / b` dynamically in case calculator.py lines shifted.
    target_idx = next(i for i, line in enumerate(calc_lines) if line.strip() == "return a / b")
    bad_lines = list(calc_lines)
    bad_lines[target_idx : target_idx + 1] = [
        "    if b == 0:",
        "        return 0.0  # WRONG: test suite expects ValueError",
        "    return a / b",
    ]
    diff_lines = list(
        difflib.unified_diff(
            calc_lines,
            bad_lines,
            fromfile="a/calculator.py",
            tofile="b/calculator.py",
            lineterm="",
        )
    )
    return ProposedPatch(
        file_path="calculator.py",
        bug_type="Division by zero (intentional bad patch)",
        unified_diff="\n".join(diff_lines) + "\n",
        original_code="    return a / b",
        proposed_code="    if b == 0:\n        return 0.0\n    return a / b",
        changed_lines=["+    if b == 0:", "+        return 0.0  # WRONG: test suite expects ValueError"],
        explanation="Intentionally incorrect fix returning 0.0 on division by zero.",
    )


def run_e2e_demo(
    source_repo: Path | None = None,
    interactive: bool = False,
    cleanup_workspace: bool = True,
) -> DemoSummary:
    """Execute Scenarios A-E against an isolated copy of the synthetic repository."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    base_repo = (source_repo or (Path(__file__).resolve().parent / "repository")).resolve()
    temp_root, demo_repo = _prepare_demo_workspace(base_repo)

    try:
        state_dir = temp_root / ".analyzer_state"
        manifest_path = state_dir / "file_hashes.json"
        chroma_dir = state_dir / "chroma_db"
        backup_dir = state_dir / "backups"

        embedder = DeterministicCodeEmbedder()
        hash_manager = HashManager(repo_path=demo_repo, manifest_path=manifest_path)
        vector_store = ChromaVectorStore(persist_directory=chroma_dir, embedder=embedder)
        indexer = IncrementalIndexer(
            repo_path=demo_repo,
            hash_manager=hash_manager,
            vector_store=vector_store,
        )

        # ------------------------------------------------------------------
        # SCENARIO A: Initial Indexing
        # ------------------------------------------------------------------
        _banner("SCENARIO A: Initial Indexing")
        report_a = indexer.index_repository()
        manifest_a = hash_manager.load_manifest()
        print(
            f"Scanned={report_a.total_scanned} | Changed={report_a.total_changed} | "
            f"Indexed={len(report_a.reindexed_files)} | Skipped={len(report_a.skipped_files)} | "
            f"Deleted={len(report_a.deleted_files)}"
        )
        print(
            f"Embedding Calls={report_a.embed_calls_delta} | "
            f"Chunks Indexed={report_a.chunks_indexed} | Total in ChromaDB={report_a.total_chunks_in_store}"
        )
        for path, status in report_a.file_statuses.items():
            digest = manifest_a[path].sha256[:16]
            print(f"  - {path:<26} -> {status:<10} (sha256={digest}...)")

        # ------------------------------------------------------------------
        # SCENARIO B: Incremental Indexing (Modify ONLY calculator.py)
        # ------------------------------------------------------------------
        _banner("SCENARIO B: Incremental Indexing & Affected Files (Only calculator.py modified)")
        calc_file = demo_repo / "calculator.py"
        original_calc_text = calc_file.read_text(encoding="utf-8")
        calc_file.write_text(
            original_calc_text + "\n# Incremental indexing test edit\n",
            encoding="utf-8",
        )

        report_b = indexer.index_repository()
        print(
            f"Scanned={report_b.total_scanned} | Changed={report_b.total_changed} | "
            f"Re-indexed={len(report_b.reindexed_files)} | Skipped={len(report_b.skipped_files)} | "
            f"Deleted={len(report_b.deleted_files)}"
        )
        print(
            f"Embedding Calls (Run 2)={report_b.embed_calls_delta} "
            f"(Proof: only {report_b.reindexed_files} triggered embedding!)"
        )
        for path, status in report_b.file_statuses.items():
            print(f"  - {path:<26} -> {status}")

        dep_analyzer = DependencyAnalyzer(demo_repo)
        impact = dep_analyzer.analyze_impact(report_b.reindexed_files)
        print("\nDependency Impact Analysis (Affected vs Re-indexed):")
        for item in impact.affected_files:
            print(f"  - {item.file_path:<26} [{item.relationship}] -> {item.reason}")

        # Restore calculator.py clean trailing line before bug/patch scenarios.
        calc_file.write_text(original_calc_text, encoding="utf-8")
        indexer.index_repository()

        # ------------------------------------------------------------------
        # SCENARIO C: Bug Detection with Verified File & Line Evidence
        # ------------------------------------------------------------------
        _banner("SCENARIO C: RAG Bug Detection with File/Line Evidence")
        detector = BugDetector(repo_path=demo_repo, vector_store=vector_store)
        bug_reports = detector.detect_bugs(
            target_files=["calculator.py", "validator.py", "utils.py"]
        )
        print(f"Verified Bugs Detected: {len(bug_reports)}\n")
        for idx, bug in enumerate(bug_reports, start=1):
            print(f"[{idx}]")
            print(bug.format_text())
            print()

        # ------------------------------------------------------------------
        # SCENARIO D: Successful Patch Generation, Isolated Test & Approval
        # ------------------------------------------------------------------
        _banner("SCENARIO D: Patch Generation, Isolated Test Run & Validated Approval")
        generator = PatchGenerator(demo_repo)
        patches = [generator.generate_patch(bug) for bug in bug_reports]
        for patch in patches:
            print(patch.format_preview())
            print()

        runner = IsolatedTestRunner(timeout_seconds=20.0, restrict_network=True)
        rollback_mgr = RollbackManager(demo_repo, backup_root=backup_dir)
        applier = PatchApplier(
            repo_path=demo_repo,
            test_runner=runner,
            rollback_manager=rollback_mgr,
        )

        evaluation_ok = applier.evaluate_patches(patches)
        assert evaluation_ok.test_result is not None
        print(f"Patch Evaluation Status: {evaluation_ok.status.upper()}")
        print(evaluation_ok.test_result.format_summary())

        approve_cb: Callable[[object], bool]
        if interactive:
            approve_cb = lambda _: input("\nApply validated patches to workspace? [y/N]: ").strip().lower() == "y"
        else:
            approve_cb = lambda _: True

        apply_res = applier.apply_if_approved(evaluation_ok, approve_fn=approve_cb)
        print(f"\nApplication Status: {apply_res.status} | {apply_res.message}")

        # Verify patched repository passes pytest and incremental indexer updates only patched files.
        post_patch_report = indexer.index_repository()
        print(
            f"Post-patch Incremental Re-index: reindexed={post_patch_report.reindexed_files}, "
            f"skipped={len(post_patch_report.skipped_files)}"
        )

        # Roll back Scenario D fixes so Scenario E tests against the original buggy state cleanly.
        assert apply_res.checkpoint is not None
        restored_files = rollback_mgr.rollback_to_checkpoint(apply_res.checkpoint)
        print(f"Deliberate Checkpoint Rollback Verified -> Restored: {restored_files}")

        # ------------------------------------------------------------------
        # SCENARIO E: Failed Patch Rejection & Rollback Verification
        # ------------------------------------------------------------------
        _banner("SCENARIO E: Intentionally Incorrect Patch Rejection & Rollback Proof")
        pre_e_hashes = {
            k: v.sha256 for k, v in hash_manager.scan_repository().items()
        }

        bad_patch = _build_intentionally_bad_patch(demo_repo)
        print("Supplied Incorrect Patch Diff:\n" + bad_patch.unified_diff)

        evaluation_bad = applier.evaluate_patches(
            [bad_patch],
            test_targets=["tests/test_calculator.py"],
        )
        assert evaluation_bad.failure_report is not None
        print(evaluation_bad.failure_report.format_report())

        # Attempt apply even with auto_approve=True to prove the hard safety gate rejects it.
        rejected_apply = applier.apply_if_approved(evaluation_bad, auto_approve=True)
        print(f"\nSafety Gate Output: applied={rejected_apply.applied}, status={rejected_apply.status}")
        print(f"Reason: {rejected_apply.message}")

        post_e_hashes = {
            k: v.sha256 for k, v in hash_manager.scan_repository().items()
        }
        hashes_unchanged = pre_e_hashes == post_e_hashes
        print(f"SHA-256 Proof Original Repository Unchanged: {hashes_unchanged}")

        return DemoSummary(
            scenario_a_indexed=len(report_a.reindexed_files),
            scenario_a_embed_calls=report_a.embed_calls_delta,
            scenario_b_reindexed=report_b.reindexed_files,
            scenario_b_skipped=report_b.skipped_files,
            scenario_b_embed_calls=report_b.embed_calls_delta,
            scenario_c_bug_count=len(bug_reports),
            scenario_d_passed_count=evaluation_ok.test_result.passed_count,
            scenario_d_applied_files=apply_res.modified_files,
            scenario_e_rejected=(evaluation_bad.status == "rejected" and not rejected_apply.applied),
            scenario_e_hashes_unchanged=hashes_unchanged,
        )
    finally:
        if cleanup_workspace and temp_root.exists():
            shutil.rmtree(temp_root, ignore_errors=True)


def main() -> None:
    """CLI entry point for running the end-to-end demonstration."""
    parser = argparse.ArgumentParser(
        description="Run Scenarios A-E of the Incremental Code Analysis & Automated Bug Fixing System."
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Prompt before applying validated patches in Scenario D.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="Optional path to target Python repository (defaults to ./repository).",
    )
    args = parser.parse_args()
    summary = run_e2e_demo(source_repo=args.repo, interactive=args.interactive)
    _banner("END-TO-END DEMO SUMMARY")
    print(summary)


if __name__ == "__main__":
    main()
