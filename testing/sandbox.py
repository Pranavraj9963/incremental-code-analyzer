"""Temporary isolated workspace manager using Git worktree or directory copy."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from patching.patch_generator import ProposedPatch
from patching.patch_validator import PatchValidator

logger = logging.getLogger(__name__)


def _handle_remove_readonly(func: Any, path: str, exc_info: Any) -> None:
    """Windows helper allowing shutil.rmtree to remove read-only Git files."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


class IsolatedSandbox:
    """Context-managed temporary copy (or Git worktree) of a repository for safe patch testing."""

    def __init__(
        self,
        repo_path: str | Path,
        prefer_git_worktree: bool = True,
    ) -> None:
        self.source_repo = Path(repo_path).resolve()
        self.prefer_git_worktree = prefer_git_worktree
        self._temp_root: Path | None = None
        self.workspace_path: Path | None = None
        self.sandbox_tmp_dir: Path | None = None
        self.isolation_mode: str = "uninitialized"

    def __enter__(self) -> IsolatedSandbox:
        self.create()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.cleanup()

    def _can_use_git_worktree(self) -> bool:
        """Return True if source_repo is a clean Git repository with at least one commit."""
        if not self.prefer_git_worktree or not (self.source_repo / ".git").exists():
            return False
        head_check = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=self.source_repo,
            capture_output=True,
            text=True,
            check=False,
        )
        if head_check.returncode != 0:
            return False
        status_check = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=self.source_repo,
            capture_output=True,
            text=True,
            check=False,
        )
        # Only use worktree if working tree is clean; otherwise copytree preserves uncommitted state.
        return status_check.returncode == 0 and not status_check.stdout.strip()

    def create(self) -> Path:
        """Create the temporary isolated workspace and return its path."""
        if not self.source_repo.is_dir():
            raise FileNotFoundError(f"Source repository does not exist: {self.source_repo}")

        self._temp_root = Path(tempfile.mkdtemp(prefix="code_patch_sandbox_")).resolve()
        self.workspace_path = self._temp_root / "repo"
        self.sandbox_tmp_dir = self._temp_root / "tmp"
        self.sandbox_tmp_dir.mkdir(parents=True, exist_ok=True)

        if self._can_use_git_worktree():
            res = subprocess.run(
                ["git", "worktree", "add", "--detach", str(self.workspace_path), "HEAD"],
                cwd=self.source_repo,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0:
                self.isolation_mode = "git_worktree"
                logger.info("Created isolated git worktree at %s", self.workspace_path)
                return self.workspace_path
            logger.warning("git worktree failed (%s); falling back to copytree.", res.stderr.strip())

        shutil.copytree(
            self.source_repo,
            self.workspace_path,
            ignore=shutil.ignore_patterns(
                "__pycache__",
                ".pytest_cache",
                ".git",
                ".venv",
                ".chroma",
                ".analyzer_state",
                "*.pyc",
            ),
        )
        self.isolation_mode = "temp_copy"
        logger.info("Created isolated repository copy at %s", self.workspace_path)
        return self.workspace_path

    def apply_patch(self, patch: ProposedPatch | str, target_file: str | None = None) -> Path:
        """Validate and apply a unified diff strictly inside the isolated sandbox workspace."""
        if self.workspace_path is None:
            raise RuntimeError("Sandbox workspace has not been created yet.")

        validator = PatchValidator(self.workspace_path)
        validation = validator.validate_patch(patch, expected_file_path=target_file)
        if not validation.is_valid or validation.patched_preview is None:
            errors = "; ".join(validation.errors)
            raise ValueError(f"Refusing to apply invalid patch in sandbox: {errors}")

        abs_target = (self.workspace_path / validation.file_path).resolve()
        # Extra defense-in-depth containment check.
        abs_target.relative_to(self.workspace_path)
        abs_target.write_text(validation.patched_preview, encoding="utf-8")
        return abs_target

    def cleanup(self) -> None:
        """Discard the temporary workspace and release any Git worktree registrations."""
        if self._temp_root is None:
            return

        if self.isolation_mode == "git_worktree" and self.workspace_path is not None:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(self.workspace_path)],
                cwd=self.source_repo,
                capture_output=True,
                text=True,
                check=False,
            )

        if self._temp_root.exists():
            shutil.rmtree(self._temp_root, onerror=_handle_remove_readonly)

        self._temp_root = None
        self.workspace_path = None
        self.sandbox_tmp_dir = None
        self.isolation_mode = "cleaned"
