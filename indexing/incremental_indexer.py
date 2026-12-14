"""Incremental ChromaDB indexer driven by SHA-256 file change detection."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from indexing.hash_manager import FileRecord, HashManager
from rag.chunker import PythonCodeChunker
from rag.vector_store import ChromaVectorStore

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class IndexingReport:
    """Summary metrics and per-file actions from one incremental indexing run."""

    total_scanned: int
    added_files: list[str]
    modified_files: list[str]
    deleted_files: list[str]
    skipped_files: list[str]
    reindexed_files: list[str]
    chunks_indexed: int
    chunks_deleted: int
    embed_calls_delta: int
    texts_embedded_delta: int
    total_chunks_in_store: int
    file_statuses: dict[str, str] = field(default_factory=dict)

    @property
    def total_changed(self) -> int:
        """Total number of added, modified, and deleted files."""
        return len(self.added_files) + len(self.modified_files) + len(self.deleted_files)


class IncrementalIndexer:
    """Coordinates HashManager, PythonCodeChunker, and ChromaVectorStore."""

    def __init__(
        self,
        repo_path: str | Path,
        hash_manager: HashManager,
        vector_store: ChromaVectorStore,
        chunker: PythonCodeChunker | None = None,
    ) -> None:
        self.repo_path = Path(repo_path).resolve()
        self.hash_manager = hash_manager
        self.vector_store = vector_store
        self.chunker = chunker or PythonCodeChunker()

    def index_repository(self) -> IndexingReport:
        """Index new/modified files, prune deleted files, and skip unchanged files."""
        previous_manifest = self.hash_manager.load_manifest()
        change_set = self.hash_manager.detect_changes()

        embed_calls_before = self.vector_store.embedder.total_embed_calls
        texts_before = self.vector_store.embedder.total_texts_embedded

        chunks_indexed = 0
        chunks_deleted = 0
        file_statuses: dict[str, str] = {}
        updated_records: dict[str, FileRecord] = {}

        # 1. Preserve unchanged files directly from previous manifest without re-embedding.
        for rel_path in change_set.unchanged:
            updated_records[rel_path] = previous_manifest[rel_path]
            file_statuses[rel_path] = "Skipped"

        # 2. Remove stale chunks for deleted files.
        for rel_path in change_set.deleted:
            removed = self.vector_store.delete_file_chunks(rel_path)
            chunks_deleted += removed
            file_statuses[rel_path] = "Deleted"

        # 3. Re-index only added or modified files (clearing prior chunks first).
        for rel_path in change_set.files_to_index:
            abs_path = self.repo_path / rel_path
            record = change_set.current_records[rel_path]

            removed = self.vector_store.delete_file_chunks(rel_path)
            chunks_deleted += removed

            chunks = self.chunker.chunk_file(abs_file_path=abs_path, rel_file_path=rel_path)
            inserted = self.vector_store.upsert_chunks(chunks, file_hash=record.sha256)
            chunks_indexed += inserted

            updated_records[rel_path] = record
            updated_records = self.hash_manager.mark_files_status(
                updated_records, [rel_path], status="indexed"
            )
            file_statuses[rel_path] = "Indexed" if rel_path in change_set.added else "Re-indexed"

        # 4. Persist manifest atomically only after ChromaDB updates succeed.
        self.hash_manager.save_manifest(updated_records)

        embed_calls_delta = self.vector_store.embedder.total_embed_calls - embed_calls_before
        texts_embedded_delta = self.vector_store.embedder.total_texts_embedded - texts_before

        logger.info(
            "Incremental index complete: scanned=%d changed=%d indexed=%d skipped=%d deleted=%d",
            change_set.total_scanned,
            change_set.total_changed,
            len(change_set.files_to_index),
            len(change_set.unchanged),
            len(change_set.deleted),
        )

        return IndexingReport(
            total_scanned=change_set.total_scanned,
            added_files=change_set.added,
            modified_files=change_set.modified,
            deleted_files=change_set.deleted,
            skipped_files=change_set.unchanged,
            reindexed_files=change_set.files_to_index,
            chunks_indexed=chunks_indexed,
            chunks_deleted=chunks_deleted,
            embed_calls_delta=embed_calls_delta,
            texts_embedded_delta=texts_embedded_delta,
            total_chunks_in_store=self.vector_store.count(),
            file_statuses=dict(sorted(file_statuses.items())),
        )
