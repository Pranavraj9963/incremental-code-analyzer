"""Unit tests for RAG bug detection and anti-hallucination evidence verification."""

from __future__ import annotations

import json
from pathlib import Path

from analysis.bug_detector import BugDetector
from analysis.evidence_generator import CandidateFinding, EvidenceGenerator
from indexing.hash_manager import HashManager
from indexing.incremental_indexer import IncrementalIndexer
from rag.llm_client import BaseLLMClient
from rag.vector_store import ChromaVectorStore


class _HallucinatingMockLLM(BaseLLMClient):
    """Test double that injects one real bug and two hallucinated bugs."""

    provider_name = "mock_hallucinating"

    def __init__(self, divide_return_line: int) -> None:
        self.divide_return_line = divide_return_line

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        # Always include a hallucinated file and an out-of-range line, plus one valid finding if calculator.py.
        findings = [
            {
                "bug_type": "Ghost file bug",
                "file_path": "does_not_exist.py",
                "start_line": 1,
                "end_line": 1,
                "severity": "High",
                "reason": "Invented file.",
                "expected_snippet": "x = 1",
            },
            {
                "bug_type": "Out of bounds line",
                "file_path": "calculator.py",
                "start_line": 999,
                "end_line": 999,
                "severity": "Low",
                "reason": "Invented line number.",
                "expected_snippet": "return 0",
            },
        ]
        if "File: calculator.py" in user_prompt and "def divide" in user_prompt:
            findings.append(
                {
                    "bug_type": "Division by zero",
                    "file_path": "calculator.py",
                    "start_line": self.divide_return_line,
                    "end_line": self.divide_return_line,
                    "severity": "High",
                    "reason": "The function does not validate the denominator before division.",
                    "expected_snippet": "return a / b",
                }
            )
        return json.dumps(findings)


def _find_line(file_path: Path, target_text: str) -> int:
    """Return 1-based line number matching target_text in file_path."""
    lines = file_path.read_text(encoding="utf-8").splitlines()
    return next(i + 1 for i, line in enumerate(lines) if line.strip() == target_text.strip())


def test_bug_detector_finds_all_three_seeded_bugs_with_verified_evidence(tmp_path: Path) -> None:
    """Offline RAG bug detector should locate all 3 seeded bugs with exact lines."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    expected_calc_line = _find_line(repo / "calculator.py", "return a / b")
    expected_val_line = _find_line(repo / "validator.py", "return 0 < value < 100")
    expected_utils_line = _find_line(repo / "utils.py", "return round(price + discount_amount, 2)")

    hash_manager = HashManager(repo_path=repo, manifest_path=tmp_path / "manifest.json")
    vector_store = ChromaVectorStore(persist_directory=tmp_path / "chroma")
    IncrementalIndexer(repo_path=repo, hash_manager=hash_manager, vector_store=vector_store).index_repository()

    detector = BugDetector(repo_path=repo, vector_store=vector_store)
    reports = detector.detect_bugs(target_files=["calculator.py", "validator.py", "utils.py"])

    assert len(reports) == 3
    by_file = {r.file_path: r for r in reports}
    assert set(by_file.keys()) == {"calculator.py", "validator.py", "utils.py"}

    assert by_file["calculator.py"].bug_type == "Division by zero"
    assert by_file["calculator.py"].start_line == expected_calc_line
    assert by_file["calculator.py"].severity == "High"
    assert "return a / b" in by_file["calculator.py"].evidence.problematic_code

    assert by_file["validator.py"].bug_type == "Incorrect boundary condition"
    assert by_file["validator.py"].start_line == expected_val_line
    assert "0 < value < 100" in by_file["validator.py"].evidence.problematic_code

    assert "discount" in by_file["utils.py"].bug_type.lower()
    assert by_file["utils.py"].start_line == expected_utils_line
    assert "price + discount_amount" in by_file["utils.py"].evidence.problematic_code


def test_evidence_generator_rejects_hallucinated_paths_lines_and_snippets() -> None:
    """EvidenceGenerator must block path traversal, invented files, bad lines, and mismatched code."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    verifier = EvidenceGenerator(repo)

    # 1. Nonexistent file
    assert verifier.verify_finding(
        CandidateFinding("Bug", "fake_module.py", 1, 1, "High", "Nope", "x = 1")
    ) is None

    # 2. Path traversal outside repo
    assert verifier.verify_finding(
        CandidateFinding("Bug", "../pytest.ini", 1, 1, "High", "Traversal", "[pytest]")
    ) is None

    # 3. Line number beyond EOF
    assert verifier.verify_finding(
        CandidateFinding("Bug", "calculator.py", 500, 500, "High", "Too far", "return a / b")
    ) is None

    # 4. Real file and valid line, but claimed code does not match actual line on disk
    calc_line = _find_line(repo / "calculator.py", "return a / b")
    assert verifier.verify_finding(
        CandidateFinding("Bug", "calculator.py", calc_line, calc_line, "High", "Wrong snippet", "return a * 999")
    ) is None


def test_llm_hallucinations_are_filtered_out_while_real_bugs_pass(tmp_path: Path) -> None:
    """Even if an LLM emits hallucinated findings, only verified findings survive."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    expected_calc_line = _find_line(repo / "calculator.py", "return a / b")

    hash_manager = HashManager(repo_path=repo, manifest_path=tmp_path / "manifest.json")
    vector_store = ChromaVectorStore(persist_directory=tmp_path / "chroma")
    IncrementalIndexer(repo_path=repo, hash_manager=hash_manager, vector_store=vector_store).index_repository()

    detector = BugDetector(
        repo_path=repo,
        vector_store=vector_store,
        llm_client=_HallucinatingMockLLM(divide_return_line=expected_calc_line),
    )
    reports = detector.detect_bugs(target_files=["calculator.py"])

    assert len(reports) == 1
    assert reports[0].file_path == "calculator.py"
    assert reports[0].start_line == expected_calc_line
    assert reports[0].evidence.problematic_code.strip() == "return a / b"
