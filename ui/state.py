"""Session state management, backend service wiring, and activity logging."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from analysis import BugDetector, DependencyAnalyzer
from indexing import HashManager, IncrementalIndexer
from patching import PatchApplier, PatchGenerator, PatchValidator
from rag import ChromaVectorStore, DeterministicCodeEmbedder
from testing import IsolatedTestRunner, RollbackManager

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MASTER_SYNTHETIC_REPO = PROJECT_ROOT / "repository"
UI_STATE_ROOT = PROJECT_ROOT / ".analyzer_state" / "ui_session"


def log_activity(message: str) -> None:
    """Append a real timestamped backend/UI event to session activity logs."""
    logs: list[str] = st.session_state.setdefault("activity_logs", [])
    timestamp = datetime.now().strftime("%H:%M:%S")
    logs.append(f"[{timestamp}] {message}")


def _prepare_safe_demo_copy(force_reset: bool = False) -> Path:
    """Create or return an isolated working copy of ./repository for safe UI demos."""
    demo_repo = UI_STATE_ROOT / "demo_repo"
    if force_reset and demo_repo.exists():
        shutil.rmtree(demo_repo, ignore_errors=True)
    if not demo_repo.exists():
        demo_repo.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            MASTER_SYNTHETIC_REPO,
            demo_repo,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git", "*.pyc"),
        )
    return demo_repo


def reset_workflow_results(clear_index: bool = False) -> None:
    """Clear cached analysis/patch/test results in session state."""
    for key in (
        "last_change_set",
        "previous_manifest_snapshot",
        "last_index_report",
        "last_impact_report",
        "last_bug_reports",
        "last_patches",
        "last_patch_validations",
        "last_evaluation",
        "last_test_stdout_cases",
        "last_apply_result",
        "approval_status",
        "is_faulty_patch_mode",
    ):
        st.session_state[key] = None

    if clear_index:
        index_dir = UI_STATE_ROOT / "index_data"
        if index_dir.exists():
            shutil.rmtree(index_dir, ignore_errors=True)
        st.session_state.pop("backend_services", None)


def reset_safe_demo_workspace() -> Path:
    """Reset the safe demo repository copy, manifest, and ChromaDB index."""
    # Release any existing ChromaDB client reference before removing files.
    st.session_state.pop("backend_services", None)
    demo_repo = _prepare_safe_demo_copy(force_reset=True)
    reset_workflow_results(clear_index=True)
    log_activity("Reset safe demo workspace to clean synthetic repository.")
    return demo_repo


def init_session_state() -> None:
    """Initialize all Streamlit session state keys cleanly once per session."""
    if "initialized" in st.session_state:
        return

    demo_repo = _prepare_safe_demo_copy(force_reset=False)
    st.session_state["initialized"] = True
    st.session_state["workspace_mode"] = "Safe Demo Copy (Recommended)"
    st.session_state["active_repo_path"] = str(demo_repo)
    st.session_state["activity_logs"] = []
    reset_workflow_results(clear_index=False)
    log_activity(f"Initialized dashboard workspace at {demo_repo.name}/")


def get_backend_services(repo_path: str | Path) -> dict[str, Any]:
    """Return cached backend service objects bound to the active repository path."""
    resolved_repo = Path(repo_path).resolve()
    cached = st.session_state.get("backend_services")
    if cached and cached.get("repo_path") == str(resolved_repo):
        return cached

    index_root = UI_STATE_ROOT / "index_data"
    manifest_path = index_root / "file_hashes.json"
    chroma_dir = index_root / "chroma_db"
    backup_dir = UI_STATE_ROOT / "backups"

    embedder = DeterministicCodeEmbedder()
    hash_manager = HashManager(repo_path=resolved_repo, manifest_path=manifest_path)
    vector_store = ChromaVectorStore(persist_directory=chroma_dir, embedder=embedder)
    incremental_indexer = IncrementalIndexer(
        repo_path=resolved_repo,
        hash_manager=hash_manager,
        vector_store=vector_store,
    )
    dependency_analyzer = DependencyAnalyzer(repo_path=resolved_repo)
    bug_detector = BugDetector(repo_path=resolved_repo, vector_store=vector_store)
    patch_generator = PatchGenerator(repo_path=resolved_repo)
    patch_validator = PatchValidator(repo_path=resolved_repo)
    test_runner = IsolatedTestRunner(timeout_seconds=20.0, restrict_network=True)
    rollback_manager = RollbackManager(repo_path=resolved_repo, backup_root=backup_dir)
    patch_applier = PatchApplier(
        repo_path=resolved_repo,
        test_runner=test_runner,
        rollback_manager=rollback_manager,
    )

    services = {
        "repo_path": str(resolved_repo),
        "embedder": embedder,
        "hash_manager": hash_manager,
        "vector_store": vector_store,
        "incremental_indexer": incremental_indexer,
        "dependency_analyzer": dependency_analyzer,
        "bug_detector": bug_detector,
        "patch_generator": patch_generator,
        "patch_validator": patch_validator,
        "test_runner": test_runner,
        "rollback_manager": rollback_manager,
        "patch_applier": patch_applier,
    }
    st.session_state["backend_services"] = services
    return services


def compute_stage_statuses() -> list[tuple[str, str]]:
    """Compute live status for each of the 7 pipeline stages from real session results."""
    repo_ok = Path(st.session_state.get("active_repo_path", "")).is_dir()
    change_set = st.session_state.get("last_change_set")
    index_report = st.session_state.get("last_index_report")
    bug_reports = st.session_state.get("last_bug_reports")
    patches = st.session_state.get("last_patches")
    evaluation = st.session_state.get("last_evaluation")
    apply_result = st.session_state.get("last_apply_result")

    repo_status = "Completed" if repo_ok else "Error"
    hash_status = "Completed" if change_set is not None else "Pending"
    index_status = "Completed" if index_report is not None else "Pending"
    bug_status = "Completed" if bug_reports is not None else "Pending"
    patch_status = "Completed" if patches is not None else "Pending"

    if evaluation is None:
        test_status = "Pending"
    elif evaluation.is_validated:
        test_status = "Passed"
    else:
        test_status = "Failed"

    if apply_result is not None:
        if apply_result.applied:
            approval_status = "Applied"
        elif apply_result.status == "rejected":
            approval_status = "Rejected"
        else:
            approval_status = "Declined"
    elif st.session_state.get("approval_status") == "Rolled Back":
        approval_status = "Rolled Back"
    elif st.session_state.get("approval_status") == "Rejected":
        approval_status = "Rejected"
    elif evaluation is not None and evaluation.is_validated:
        approval_status = "Ready"
    else:
        approval_status = "Pending"

    return [
        ("Repository", repo_status),
        ("Hashing", hash_status),
        ("Incremental Indexing", index_status),
        ("Bug Detection", bug_status),
        ("Patch Generation", patch_status),
        ("Testing", test_status),
        ("Approval", approval_status),
    ]
