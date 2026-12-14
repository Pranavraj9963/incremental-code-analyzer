"""AI patch generation, validation, and approval-gated application modules."""

from patching.patch_applier import PatchApplicationResult, PatchApplier, PatchEvaluation
from patching.patch_generator import PatchGenerator, ProposedPatch
from patching.patch_validator import PatchValidationResult, PatchValidator

__all__ = [
    "PatchApplicationResult",
    "PatchApplier",
    "PatchEvaluation",
    "PatchGenerator",
    "PatchValidationResult",
    "PatchValidator",
    "ProposedPatch",
]
