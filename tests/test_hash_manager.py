"""Unit tests for SHA-256 HashManager change detection and ignore rules."""

from __future__ import annotations

import os
from pathlib import Path

from indexing.hash_manager import HashManager


def _create_sample_repo(root: Path) -> None:
    """Create a minimal synthetic repo plus ignored artifacts."""
    (root / "calculator.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "utils.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
    (root / "__pycache__").mkdir(parents=True, exist_ok=True)
    (root / "__pycache__" / "calculator.cpython-311.pyc").write_bytes(b"compiled")
    (root / ".git").mkdir(parents=True, exist_ok=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".venv" / "Lib").mkdir(parents=True, exist_ok=True)
    (root / ".venv" / "Lib" / "site.py").write_text("# venv file\n", encoding="utf-8")
    (root / "legacy.pyc").write_bytes(b"bytecode")


def test_ignores_irrelevant_directories_and_compiled_files(tmp_path: Path) -> None:
    """__pycache__, .git, .venv, and .pyc files must never be tracked."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _create_sample_repo(repo)

    manager = HashManager(repo, tmp_path / "manifest.json")
    discovered = [p.relative_to(repo).as_posix() for p in manager.discover_files()]

    assert discovered == ["calculator.py", "utils.py"]


def test_detects_added_modified_unchanged_and_deleted_files(tmp_path: Path) -> None:
    """HashManager should accurately classify added, modified, unchanged, and deleted files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _create_sample_repo(repo)
    manifest = tmp_path / "manifest.json"
    manager = HashManager(repo, manifest)

    # First scan: everything is newly added
    first = manager.detect_changes()
    assert first.added == ["calculator.py", "utils.py"]
    assert first.modified == []
    assert first.deleted == []
    assert first.unchanged == []

    # Save manifest marking both files as indexed
    saved = manager.mark_files_status(first.current_records, first.files_to_index, status="indexed")
    manager.save_manifest(saved)

    # Touch mtime without changing content -> must still be unchanged!
    utils_file = repo / "utils.py"
    current_stat = utils_file.stat()
    os.utime(utils_file, (current_stat.st_atime + 100, current_stat.st_mtime + 100))

    unchanged_scan = manager.detect_changes()
    assert unchanged_scan.added == []
    assert unchanged_scan.modified == []
    assert unchanged_scan.deleted == []
    assert unchanged_scan.unchanged == ["calculator.py", "utils.py"]

    # Modify calculator.py, add new_module.py, delete utils.py
    (repo / "calculator.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    (repo / "new_module.py").write_text("VALUE = 42\n", encoding="utf-8")
    utils_file.unlink()

    second = manager.detect_changes()
    assert second.added == ["new_module.py"]
    assert second.modified == ["calculator.py"]
    assert second.deleted == ["utils.py"]
    assert second.unchanged == []


def test_sha256_is_deterministic_and_unique_per_content(tmp_path: Path) -> None:
    """Identical contents yield identical hashes; 1-byte change yields different hash."""
    file_a = tmp_path / "a.py"
    file_b = tmp_path / "b.py"
    file_a.write_text("x = 1\n", encoding="utf-8")
    file_b.write_text("x = 1\n", encoding="utf-8")

    hash_a = HashManager.calculate_sha256(file_a)
    assert len(hash_a) == 64
    assert hash_a == HashManager.calculate_sha256(file_b)

    file_b.write_text("x = 2\n", encoding="utf-8")
    assert hash_a != HashManager.calculate_sha256(file_b)
