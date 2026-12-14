"""Backup checkpoints, deliberate rollback, and structured failure reporting."""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from indexing.hash_manager import HashManager
from patching.patch_generator import ProposedPatch
from testing.test_runner import TestRunResult

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class BackupCheckpoint:
    """Snapshot of original repository files captured before applying validated patches."""

    checkpoint_id: str
    backup_dir: Path
    file_hashes: dict[str, str]
    created_at: str


@dataclass(slots=True)
class FailureReport:
    """Structured diagnostic report produced when a patch fails validation or tests."""

    rejected_files: list[str]
    bug_types: list[str]
    reason: str
    exit_code: int
    failed_tests: list[str] = field(default_factory=list)
    error_excerpt: str = ""
    workspace_discarded: bool = True
    original_files_unchanged: bool = True

    def format_report(self) -> str:
        """Render human-readable patch rejection report."""
        lines = [
            "=== PATCH REJECTED (NO CHANGES APPLIED) ===",
            f"Files: {', '.join(self.rejected_files)}",
            f"Bug Type(s): {', '.join(self.bug_types)}",
            f"Reason: {self.reason}",
            f"Exit Code: {self.exit_code}",
            f"Temporary Workspace Discarded: {self.workspace_discarded}",
            f"Original Files Unchanged: {self.original_files_unchanged}",
        ]
        if self.failed_tests:
            lines.append("Failing Tests:")
            for test_id in self.failed_tests:
                lines.append(f"  - {test_id}")
        if self.error_excerpt:
            lines.append("\nError Excerpt:")
            lines.append(self.error_excerpt)
        return "\n".join(lines)


class RollbackManager:
    """Manages pre-patch backups, restoration rollbacks, and failure reports."""

    def __init__(self, repo_path: str | Path, backup_root: str | Path | None = None) -> None:
        self.repo_path = Path(repo_path).resolve()
        self.backup_root = (
            Path(backup_root).resolve()
            if backup_root
            else (self.repo_path.parent / ".analyzer_state" / "backups").resolve()
        )

    def create_backup(self, rel_file_paths: list[str], label: str = "pre_patch") -> BackupCheckpoint:
        """Copy original files into a timestamped backup directory and record SHA-256 hashes."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        checkpoint_id = f"{timestamp}_{label}"
        backup_dir = self.backup_root / checkpoint_id
        suffix = 1
        while backup_dir.exists():
            checkpoint_id = f"{timestamp}_{label}_{suffix}"
            backup_dir = self.backup_root / checkpoint_id
            suffix += 1
        backup_dir.mkdir(parents=True, exist_ok=True)

        file_hashes: dict[str, str] = {}
        for rel_path in sorted(set(rel_file_paths)):
            src = (self.repo_path / rel_path).resolve()
            src.relative_to(self.repo_path)
            if not src.is_file():
                raise FileNotFoundError(f"Cannot backup missing file: {rel_path}")

            dest = backup_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            file_hashes[rel_path] = HashManager.calculate_sha256(src)

        manifest = {
            "checkpoint_id": checkpoint_id,
            "repo_path": self.repo_path.as_posix(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "file_hashes": file_hashes,
        }
        (backup_dir / "checkpoint.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        logger.info("Created backup checkpoint %s (%d file(s))", checkpoint_id, len(file_hashes))
        return BackupCheckpoint(
            checkpoint_id=checkpoint_id,
            backup_dir=backup_dir,
            file_hashes=file_hashes,
            created_at=str(manifest["created_at"]),
        )

    def rollback_to_checkpoint(self, checkpoint: BackupCheckpoint) -> list[str]:
        """Restore original files from checkpoint and verify SHA-256 integrity."""
        restored: list[str] = []
        for rel_path, expected_hash in sorted(checkpoint.file_hashes.items()):
            backup_file = (checkpoint.backup_dir / rel_path).resolve()
            target_file = (self.repo_path / rel_path).resolve()
            target_file.relative_to(self.repo_path)

            if not backup_file.is_file():
                raise FileNotFoundError(f"Backup file missing in checkpoint: {backup_file}")

            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_file, target_file)
            actual_hash = HashManager.calculate_sha256(target_file)
            if actual_hash != expected_hash:
                raise RuntimeError(
                    f"Rollback hash verification failed for {rel_path}: {actual_hash} != {expected_hash}"
                )
            restored.append(rel_path)

        logger.info("Rolled back %d file(s) from checkpoint %s", len(restored), checkpoint.checkpoint_id)
        return restored

    @staticmethod
    def build_failure_report(
        patches: list[ProposedPatch],
        test_result: TestRunResult | None = None,
        validation_errors: list[str] | None = None,
    ) -> FailureReport:
        """Assemble a clear failure report explaining why the patch was rejected."""
        rejected_files = sorted({p.file_path for p in patches})
        bug_types = sorted({p.bug_type for p in patches})

        if validation_errors:
            return FailureReport(
                rejected_files=rejected_files,
                bug_types=bug_types,
                reason="; ".join(validation_errors),
                exit_code=-1,
                failed_tests=[],
                error_excerpt="\n".join(validation_errors),
                workspace_discarded=True,
                original_files_unchanged=True,
            )

        assert test_result is not None
        reason = (
            f"Isolated test run timed out after {test_result.duration_seconds:.2f}s."
            if test_result.timed_out
            else f"Isolated pytest run failed ({test_result.failed_count} failed, {test_result.error_count} error)."
        )
        excerpt_lines = [
            line
            for line in (test_result.stdout + "\n" + test_result.stderr).splitlines()
            if line.strip()
        ]
        excerpt = "\n".join(excerpt_lines[-20:])

        return FailureReport(
            rejected_files=rejected_files,
            bug_types=bug_types,
            reason=reason,
            exit_code=test_result.exit_code,
            failed_tests=list(test_result.failed_tests),
            error_excerpt=excerpt,
            workspace_discarded=True,
            original_files_unchanged=True,
        )
