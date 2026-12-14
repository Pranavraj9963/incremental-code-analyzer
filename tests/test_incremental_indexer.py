"""Unit tests for AST chunking, ChromaDB storage, and incremental indexing."""

from __future__ import annotations

import shutil
from pathlib import Path

from indexing.hash_manager import HashManager
from indexing.incremental_indexer import IncrementalIndexer
from rag.embeddings import DeterministicCodeEmbedder
from rag.vector_store import ChromaVectorStore


def _copy_synthetic_repo(destination: Path) -> Path:
    """Copy the synthetic repository into a temporary folder for mutation tests."""
    source_repo = Path(__file__).resolve().parents[1] / "repository"
    target_repo = destination / "repo"
    shutil.copytree(
        source_repo,
        target_repo,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
    )
    return target_repo


def test_incremental_indexing_skips_unchanged_and_proves_zero_reembedding(tmp_path: Path) -> None:
    """First run indexes all 6 files; second run re-embeds ONLY modified calculator.py."""
    repo = _copy_synthetic_repo(tmp_path)
    manifest = tmp_path / "state" / "file_hashes.json"
    chroma_dir = tmp_path / "state" / "chroma_db"

    embedder = DeterministicCodeEmbedder()
    hash_manager = HashManager(repo_path=repo, manifest_path=manifest)
    vector_store = ChromaVectorStore(persist_directory=chroma_dir, embedder=embedder)
    indexer = IncrementalIndexer(
        repo_path=repo,
        hash_manager=hash_manager,
        vector_store=vector_store,
    )

    # First run: all 6 synthetic files indexed
    first_report = indexer.index_repository()
    assert first_report.total_scanned == 6
    assert sorted(first_report.added_files) == [
        "calculator.py",
        "main.py",
        "tests/test_calculator.py",
        "tests/test_validator.py",
        "utils.py",
        "validator.py",
    ]
    assert first_report.skipped_files == []
    assert first_report.embed_calls_delta == 6
    assert first_report.file_statuses["calculator.py"] == "Indexed"
    assert first_report.file_statuses["validator.py"] == "Indexed"
    assert first_report.file_statuses["utils.py"] == "Indexed"

    # Immediate re-run with no changes: 0 embedding calls!
    noop_report = indexer.index_repository()
    assert noop_report.reindexed_files == []
    assert len(noop_report.skipped_files) == 6
    assert noop_report.embed_calls_delta == 0
    assert noop_report.texts_embedded_delta == 0

    # Modify ONLY calculator.py (e.g., shrink it to verify no stale chunks remain!)
    calc_path = repo / "calculator.py"
    original_calc_chunks = len(vector_store.get_chunks_for_file("calculator.py"))
    assert original_calc_chunks >= 5

    calc_path.write_text(
        '"""Minimal calculator."""\n\n'
        "def divide(a: float, b: float) -> float:\n"
        '    """Safe divide."""\n'
        "    if b == 0:\n"
        '        raise ValueError("Cannot divide by zero.")\n'
        "    return a / b\n",
        encoding="utf-8",
    )

    second_report = indexer.index_repository()
    assert second_report.total_scanned == 6
    assert second_report.modified_files == ["calculator.py"]
    assert second_report.reindexed_files == ["calculator.py"]
    assert len(second_report.skipped_files) == 5
    assert second_report.file_statuses["calculator.py"] == "Re-indexed"
    assert second_report.file_statuses["validator.py"] == "Skipped"
    assert second_report.file_statuses["utils.py"] == "Skipped"

    # Proof: only 1 file triggered embedding calls!
    assert second_report.embed_calls_delta == 1
    new_calc_chunks = vector_store.get_chunks_for_file("calculator.py")
    assert len(new_calc_chunks) == 2  # __header__ + divide (old chunks were deleted!)
    assert new_calc_chunks[1]["metadata"]["start_line"] == 3
    assert new_calc_chunks[1]["metadata"]["end_line"] == 7


def test_deleted_file_chunks_are_removed_from_chromadb(tmp_path: Path) -> None:
    """Deleting a tracked file must remove all of its chunks from ChromaDB."""
    repo = _copy_synthetic_repo(tmp_path)
    manifest = tmp_path / "state" / "file_hashes.json"
    chroma_dir = tmp_path / "state" / "chroma_db"

    hash_manager = HashManager(repo_path=repo, manifest_path=manifest)
    vector_store = ChromaVectorStore(persist_directory=chroma_dir)
    indexer = IncrementalIndexer(repo_path=repo, hash_manager=hash_manager, vector_store=vector_store)

    indexer.index_repository()
    assert len(vector_store.get_chunks_for_file("utils.py")) > 0

    (repo / "utils.py").unlink()
    delete_report = indexer.index_repository()

    assert delete_report.deleted_files == ["utils.py"]
    assert delete_report.file_statuses["utils.py"] == "Deleted"
    assert delete_report.chunks_deleted > 0
    assert vector_store.get_chunks_for_file("utils.py") == []


def test_vector_query_returns_accurate_line_metadata(tmp_path: Path) -> None:
    """Querying ChromaDB should retrieve matching chunks with exact file_path and lines."""
    repo = _copy_synthetic_repo(tmp_path)
    hash_manager = HashManager(repo_path=repo, manifest_path=tmp_path / "manifest.json")
    vector_store = ChromaVectorStore(persist_directory=tmp_path / "chroma")
    indexer = IncrementalIndexer(repo_path=repo, hash_manager=hash_manager, vector_store=vector_store)

    indexer.index_repository()
    results = vector_store.query("is_valid_percentage boundary value", n_results=3)

    assert len(results) >= 1
    top = results[0]
    assert top["metadata"]["file_path"] in {"validator.py", "tests/test_validator.py", "calculator.py"}
    assert int(top["metadata"]["start_line"]) >= 1
    assert int(top["metadata"]["end_line"]) >= int(top["metadata"]["start_line"])
