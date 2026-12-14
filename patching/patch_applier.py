"""Patch evaluation in isolated sandbox, user-approved application, and rollback."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from patching.patch_generator import ProposedPatch
from patching.patch_validator import PatchValidator
from testing.rollback import BackupCheckpoint, FailureReport, RollbackManager
from testing.sandbox import IsolatedSandbox
from testing.test_runner import IsolatedTestRunner, TestRunResult

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PatchEvaluation:
    """Result of validating and testing proposed patch(es) in an isolated workspace."""

    status: str  # "validated" | "rejected"
    patches: list[ProposedPatch]
    test_result: TestRunResult | None
    failure_report: FailureReport | None = None
    sandbox_discarded: bool = True

    @property
    def is_validated(self) -> bool:
        """Return True only if validation and isolated tests both passed."""
        return (
            self.status == "validated"
            and self.test_result is not None
            and self.test_result.passed
        )


@dataclass(slots=True)
class PatchApplicationResult:
    """Final outcome after approval check and atomic patch write (or rejection)."""

    applied: bool
    status: str  # "applied" | "rejected" | "declined_by_user" | "rolled_back_on_error"
    modified_files: list[str] = field(default_factory=list)
    checkpoint: BackupCheckpoint | None = None
    message: str = ""


class PatchApplier:
    """Coordinates isolated patch validation, approval gating, backup, and rollback."""

    def __init__(
        self,
        repo_path: str | Path,
        test_runner: IsolatedTestRunner | None = None,
        rollback_manager: RollbackManager | None = None,
    ) -> None:
        self.repo_path = Path(repo_path).resolve()
        self.test_runner = test_runner or IsolatedTestRunner()
        self.rollback_manager = rollback_manager or RollbackManager(self.repo_path)

    def evaluate_patches(
        self,
        patches: list[ProposedPatch],
        test_targets: list[str] | None = None,
    ) -> PatchEvaluation:
        """Validate patches statically, run pytest in an isolated sandbox, and discard sandbox."""
        if not patches:
            raise ValueError("At least one ProposedPatch is required for evaluation.")

        static_validator = PatchValidator(self.repo_path)
        static_errors: list[str] = []
        for patch in patches:
            res = static_validator.validate_patch(patch)
            if not res.is_valid:
                static_errors.extend(f"{patch.file_path}: {err}" for err in res.errors)

        if static_errors:
            failure = self.rollback_manager.build_failure_report(
                patches=patches,
                validation_errors=static_errors,
            )
            return PatchEvaluation(
                status="rejected",
                patches=patches,
                test_result=None,
                failure_report=failure,
                sandbox_discarded=True,
            )

        # Apply and test exclusively inside a temporary isolated workspace.
        with IsolatedSandbox(self.repo_path) as sandbox:
            assert sandbox.workspace_path is not None
            try:
                for patch in patches:
                    sandbox.apply_patch(patch)
            except ValueError as exc:
                failure = self.rollback_manager.build_failure_report(
                    patches=patches,
                    validation_errors=[str(exc)],
                )
                return PatchEvaluation(
                    status="rejected",
                    patches=patches,
                    test_result=None,
                    failure_report=failure,
                    sandbox_discarded=True,
                )

            test_result = self.test_runner.run_pytest(
                workspace_path=sandbox.workspace_path,
                test_targets=test_targets,
                sandbox_tmp_dir=sandbox.sandbox_tmp_dir,
            )

        # Sandbox directory is now discarded automatically on context exit.
        if test_result.passed:
            logger.info("Patch evaluation PASSED (%d tests passed).", test_result.passed_count)
            return PatchEvaluation(
                status="validated",
                patches=patches,
                test_result=test_result,
                failure_report=None,
                sandbox_discarded=True,
            )

        failure = self.rollback_manager.build_failure_report(
            patches=patches,
            test_result=test_result,
        )
        logger.warning("Patch evaluation FAILED; patch rejected.")
        return PatchEvaluation(
            status="rejected",
            patches=patches,
            test_result=test_result,
            failure_report=failure,
            sandbox_discarded=True,
        )

    def apply_if_approved(
        self,
        evaluation: PatchEvaluation,
        approve_fn: Callable[[PatchEvaluation], bool] | None = None,
        auto_approve: bool = False,
    ) -> PatchApplicationResult:
        """Apply validated patches to the original repository only after approval + backup."""
        # Hard guard: NEVER accept or apply a failing/rejected patch under any flag.
        if not evaluation.is_validated:
            reason = (
                evaluation.failure_report.reason
                if evaluation.failure_report
                else "Patch failed isolated test validation."
            )
            return PatchApplicationResult(
                applied=False,
                status="rejected",
                message=f"Refused to apply failing patch: {reason}",
            )

        if auto_approve:
            approved = True
        elif approve_fn is not None:
            approved = bool(approve_fn(evaluation))
        else:
            approved = False

        if not approved:
            return PatchApplicationResult(
                applied=False,
                status="declined_by_user",
                message="Validated patch was NOT applied because user approval was not granted.",
            )

        target_files = sorted({p.file_path for p in evaluation.patches})
        checkpoint = self.rollback_manager.create_backup(target_files, label="approved_patch")

        validator = PatchValidator(self.repo_path)
        applied_files: list[str] = []
        try:
            for patch in evaluation.patches:
                validation = validator.validate_patch(patch)
                if not validation.is_valid or validation.patched_preview is None:
                    raise RuntimeError(
                        f"Pre-apply validation failed for {patch.file_path}: {'; '.join(validation.errors)}"
                    )
                abs_target = (self.repo_path / patch.file_path).resolve()
                abs_target.relative_to(self.repo_path)
                temp_target = abs_target.with_suffix(abs_target.suffix + ".patchtmp")
                temp_target.write_text(validation.patched_preview, encoding="utf-8")
                temp_target.replace(abs_target)
                applied_files.append(patch.file_path)
        except Exception as exc:
            logger.error("Error applying patch (%s); rolling back to checkpoint %s", exc, checkpoint.checkpoint_id)
            self.rollback_manager.rollback_to_checkpoint(checkpoint)
            return PatchApplicationResult(
                applied=False,
                status="rolled_back_on_error",
                modified_files=[],
                checkpoint=checkpoint,
                message=f"Patch application aborted and rolled back: {exc}",
            )

        return PatchApplicationResult(
            applied=True,
            status="applied",
            modified_files=applied_files,
            checkpoint=checkpoint,
            message=f"Applied {len(applied_files)} validated patch(es) with backup {checkpoint.checkpoint_id}.",
        )
