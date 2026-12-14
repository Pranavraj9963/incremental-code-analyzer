"""Static and AI-assisted code analysis modules."""

from analysis.bug_detector import BugDetector
from analysis.dependency_analyzer import AffectedFile, DependencyAnalyzer, ImpactReport
from analysis.evidence_generator import (
    BugReport,
    CandidateFinding,
    EvidenceGenerator,
    VerifiedEvidence,
)

__all__ = [
    "AffectedFile",
    "BugDetector",
    "BugReport",
    "CandidateFinding",
    "DependencyAnalyzer",
    "EvidenceGenerator",
    "ImpactReport",
    "VerifiedEvidence",
]
