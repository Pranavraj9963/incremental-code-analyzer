"""ChromaDB vector store wrapper with metadata-scoped deletion and retrieval."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import chromadb

from rag.chunker import CodeChunk
from rag.embeddings import BaseEmbedder, ChromaEmbeddingAdapter, create_embedder

logger = logging.getLogger(__name__)


class ChromaVectorStore:
    """Persistent ChromaDB collection manager for code chunks."""

    def __init__(
        self,
        persist_directory: str | Path,
        collection_name: str = "code_chunks",
        embedder: BaseEmbedder | None = None,
    ) -> None:
        self.persist_directory = Path(persist_directory).resolve()
        self.persist_directory.mkdir(parents=True, exist_ok=True)
        self.collection_name = collection_name
        self.embedder = embedder or create_embedder()
        self._adapter = ChromaEmbeddingAdapter(self.embedder)

        self._client = chromadb.PersistentClient(path=str(self.persist_directory))
        self._collection = self._client.get_or_create_collection(
            name=self.collection_name,
            embedding_function=self._adapter,
            metadata={"hnsw:space": "cosine"},
        )

    def delete_file_chunks(self, file_path: str) -> int:
        """Delete all stored chunks belonging to file_path and return removed count."""
        existing = self._collection.get(where={"file_path": file_path}, include=[])
        existing_ids = existing.get("ids", [])
        if not existing_ids:
            return 0
        self._collection.delete(ids=existing_ids)
        logger.debug("Deleted %d stale chunk(s) for %s", len(existing_ids), file_path)
        return len(existing_ids)

    def upsert_chunks(self, chunks: list[CodeChunk], file_hash: str) -> int:
        """Embed and upsert chunks for a file into ChromaDB."""
        if not chunks:
            return 0
        ids = [chunk.chunk_id for chunk in chunks]
        documents = [chunk.content for chunk in chunks]
        metadatas = [chunk.to_metadata(file_hash=file_hash) for chunk in chunks]
        embeddings = self.embedder.embed_documents(documents)

        self._collection.upsert(
            ids=ids,
            documents=documents,
            embeddings=embeddings,
            metadatas=metadatas,
        )
        return len(chunks)

    def get_chunks_for_file(self, file_path: str) -> list[dict[str, Any]]:
        """Retrieve all stored chunks and metadata for a specific relative file path."""
        result = self._collection.get(
            where={"file_path": file_path},
            include=["documents", "metadatas"],
        )
        ids = result.get("ids", [])
        docs = result.get("documents", [])
        metas = result.get("metadatas", [])
        items: list[dict[str, Any]] = []
        for chunk_id, doc, meta in zip(ids, docs, metas):
            items.append({"id": chunk_id, "content": doc, "metadata": meta})
        return sorted(items, key=lambda item: int(item["metadata"].get("start_line", 0)))

    def query(
        self,
        query_text: str,
        n_results: int = 5,
        file_path: str | None = None,
    ) -> list[dict[str, Any]]:
        """Semantic vector search over indexed code chunks."""
        total = self.count()
        if total == 0:
            return []

        query_embedding = self.embedder.embed_query(query_text)
        where_filter = {"file_path": file_path} if file_path else None
        results = self._collection.query(
            query_embeddings=[query_embedding],
            n_results=min(n_results, total),
            where=where_filter,
            include=["documents", "metadatas", "distances"],
        )

        ids = (results.get("ids") or [[]])[0]
        docs = (results.get("documents") or [[]])[0]
        metas = (results.get("metadatas") or [[]])[0]
        dists = (results.get("distances") or [[]])[0]

        matches: list[dict[str, Any]] = []
        for chunk_id, doc, meta, dist in zip(ids, docs, metas, dists):
            matches.append(
                {
                    "id": chunk_id,
                    "content": doc,
                    "metadata": meta,
                    "distance": float(dist),
                }
            )
        return matches

    def count(self) -> int:
        """Return total number of stored chunks in the collection."""
        return self._collection.count()
