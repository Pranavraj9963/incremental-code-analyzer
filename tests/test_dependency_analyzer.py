"""Unit tests for AST dependency graph construction and impact analysis."""

from __future__ import annotations

from pathlib import Path

from analysis.dependency_analyzer import DependencyAnalyzer


def test_calculator_change_identifies_main_and_related_test() -> None:
    """Modifying calculator.py should flag main.py and tests/test_calculator.py."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    analyzer = DependencyAnalyzer(repo)
    analyzer.build_graph()

    report = analyzer.analyze_impact(["calculator.py"])

    assert report.changed_files == ["calculator.py"]
    assert report.files_to_reindex == ["calculator.py"]
    assert report.direct_dependents == ["main.py"]
    assert report.indirect_dependents == []
    assert report.related_tests == ["tests/test_calculator.py"]

    by_path = {item.file_path: item for item in report.affected_files}
    assert by_path["calculator.py"].needs_reindex is True
    assert by_path["main.py"].needs_reindex is False
    assert by_path["tests/test_calculator.py"].needs_reindex is False


def test_utils_change_identifies_direct_and_indirect_dependents() -> None:
    """Modifying utils.py should trace direct (calculator, validator) and indirect (main, tests)."""
    repo = Path(__file__).resolve().parents[1] / "repository"
    analyzer = DependencyAnalyzer(repo)
    report = analyzer.analyze_impact(["utils.py"])

    assert report.direct_dependents == ["calculator.py", "validator.py"]
    assert report.indirect_dependents == ["main.py"]
    assert report.related_tests == ["tests/test_calculator.py", "tests/test_validator.py"]
    assert report.files_to_reindex == ["utils.py"]


def test_handles_circular_imports_without_infinite_loop(tmp_path: Path) -> None:
    """Cyclic imports between modules must terminate cleanly during BFS traversal."""
    (tmp_path / "a.py").write_text("import b\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("import a\n", encoding="utf-8")
    (tmp_path / "c.py").write_text("import b\n", encoding="utf-8")

    analyzer = DependencyAnalyzer(tmp_path)
    report = analyzer.analyze_impact(["a.py"])

    assert report.direct_dependents == ["b.py"]
    assert report.indirect_dependents == ["c.py"]
    assert report.files_to_reindex == ["a.py"]
