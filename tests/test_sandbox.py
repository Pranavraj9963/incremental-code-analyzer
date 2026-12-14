"""Unit tests for isolated sandbox workspace, pytest execution, timeouts, and network blocking."""

from __future__ import annotations

import shutil
from pathlib import Path

from analysis.bug_detector import BugDetector
from indexing.hash_manager import HashManager
from indexing.incremental_indexer import IncrementalIndexer
from patching.patch_generator import PatchGenerator
from rag.vector_store import ChromaVectorStore
from testing.sandbox import IsolatedSandbox
from testing.test_runner import IsolatedTestRunner


def test_sandbox_applies_valid_patches_and_leaves_original_repo_untouched(tmp_path: Path) -> None:
    """Applying all 3 generated fixes inside IsolatedSandbox must turn 4 failures into 11 passes."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    before_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m1.json").scan_repository().items()
    }

    hash_manager = HashManager(repo, tmp_path / "manifest.json")
    vector_store = ChromaVectorStore(tmp_path / "chroma")
    IncrementalIndexer(repo, hash_manager, vector_store).index_repository()
    reports = BugDetector(repo, vector_store).detect_bugs(
        target_files=["calculator.py", "validator.py", "utils.py"]
    )
    generator = PatchGenerator(repo)
    patches = [generator.generate_patch(report) for report in reports]

    runner = IsolatedTestRunner(timeout_seconds=20.0, restrict_network=True)

    # 1. Baseline inside sandbox fails 4 tests as expected.
    with IsolatedSandbox(repo) as baseline_box:
        assert baseline_box.workspace_path is not None
        baseline_result = runner.run_pytest(
            baseline_box.workspace_path,
            sandbox_tmp_dir=baseline_box.sandbox_tmp_dir,
        )
        assert baseline_result.passed is False
        assert baseline_result.exit_code == 1
        assert baseline_result.failed_count == 4
        assert baseline_result.passed_count == 7

    # 2. Patched sandbox passes all 11 tests.
    sandbox_dir_ref: Path | None = None
    with IsolatedSandbox(repo) as patched_box:
        assert patched_box.workspace_path is not None
        sandbox_dir_ref = patched_box.workspace_path
        for patch in patches:
            patched_box.apply_patch(patch)

        patched_result = runner.run_pytest(
            patched_box.workspace_path,
            sandbox_tmp_dir=patched_box.sandbox_tmp_dir,
        )
        assert patched_result.passed is True
        assert patched_result.exit_code == 0
        assert patched_result.passed_count == 11
        assert patched_result.failed_count == 0

    # 3. Temp sandbox was cleaned up and original repo remains completely untouched.
    assert sandbox_dir_ref is not None and not sandbox_dir_ref.exists()
    after_hashes = {
        k: v.sha256 for k, v in HashManager(repo, tmp_path / "m2.json").scan_repository().items()
    }
    assert before_hashes == after_hashes


def test_sandbox_enforces_timeout_and_blocks_network(tmp_path: Path) -> None:
    """IsolatedTestRunner must enforce timeouts and block outbound socket connections."""
    mini_repo = tmp_path / "mini_repo"
    mini_repo.mkdir()
    (mini_repo / "test_timeout.py").write_text(
        "import time\n\ndef test_hang():\n    time.sleep(5)\n",
        encoding="utf-8",
    )

    fast_runner = IsolatedTestRunner(timeout_seconds=1.0, restrict_network=True)
    with IsolatedSandbox(mini_repo) as box:
        assert box.workspace_path is not None
        timeout_res = fast_runner.run_pytest(box.workspace_path, sandbox_tmp_dir=box.sandbox_tmp_dir)
        assert timeout_res.passed is False
        assert timeout_res.timed_out is True
        assert timeout_res.exit_code == -1

    net_repo = tmp_path / "net_repo"
    net_repo.mkdir()
    (net_repo / "test_net.py").write_text(
        "import socket, pytest\n\n"
        "def test_outbound_blocked():\n"
        "    with pytest.raises(PermissionError, match='blocked'):\n"
        "        socket.create_connection(('1.1.1.1', 80), timeout=1)\n",
        encoding="utf-8",
    )

    runner = IsolatedTestRunner(timeout_seconds=10.0, restrict_network=True)
    with IsolatedSandbox(net_repo) as box:
        assert box.workspace_path is not None
        net_res = runner.run_pytest(box.workspace_path, sandbox_tmp_dir=box.sandbox_tmp_dir)
        assert net_res.passed is True
        assert net_res.passed_count == 1


def test_sandbox_strips_secret_env_vars(tmp_path: Path, monkeypatch: object) -> None:
    """Child pytest process must not inherit API_KEY / SECRET / TOKEN environment variables."""
    import pytest as _pytest  # noqa: F401

    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-do-not-leak")  # type: ignore[attr-defined]
    repo = tmp_path / "env_repo"
    repo.mkdir()
    (repo / "test_env.py").write_text(
        "import os\n\ndef test_no_secrets():\n    assert 'OPENAI_API_KEY' not in os.environ\n",
        encoding="utf-8",
    )

    runner = IsolatedTestRunner(timeout_seconds=10.0, restrict_network=True)
    with IsolatedSandbox(repo) as box:
        assert box.workspace_path is not None
        res = runner.run_pytest(box.workspace_path, sandbox_tmp_dir=box.sandbox_tmp_dir)
        assert res.passed is True
        assert res.passed_count == 1
