"""Pluggable and instrumented embedding providers for code chunks."""

from __future__ import annotations

import hashlib
import math
import os
import re
from abc import ABC, abstractmethod
from typing import Any

from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|==|!=|<=|>=|[+\-*/<>]")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _tokenize_code(text: str) -> list[str]:
    """Tokenize code into identifiers, split sub-tokens, operators, and character trigrams."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        lowered = raw.lower()
        tokens.append(lowered)
        # Split snake_case and camelCase identifiers so 'is_valid_percentage' matches 'percentage'.
        camel_split = _CAMEL_SPLIT_RE.sub(" ", raw).lower()
        for part in re.split(r"[_\s]+", camel_split):
            if part and part != lowered:
                tokens.append(part)
            if len(part) >= 4:
                for i in range(len(part) - 2):
                    tokens.append(f"3g:{part[i : i + 3]}")
    return tokens


class BaseEmbedder(ABC):
    """Abstract embedder that tracks embedding call counts for incremental proof."""

    def __init__(self) -> None:
        self.total_embed_calls: int = 0
        self.total_texts_embedded: int = 0

    @abstractmethod
    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Compute embedding vectors for a batch of texts."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed document texts and increment instrumentation counters."""
        if not texts:
            return []
        self.total_embed_calls += 1
        self.total_texts_embedded += len(texts)
        return self._embed_batch(texts)

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string without counting against document indexing calls."""
        return self._embed_batch([text])[0]


class DeterministicCodeEmbedder(BaseEmbedder):
    """Offline, zero-dependency 384-dim feature-hashing embedder tailored for Python code."""

    def __init__(self, dimension: int = 384) -> None:
        super().__init__()
        self.dimension = dimension

    def _embed_single(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        tokens = _tokenize_code(text)
        if not tokens:
            vector[0] = 1.0
            return vector

        for token in tokens:
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            raw_int = int.from_bytes(digest, "little")
            bucket = raw_int % self.dimension
            sign = 1.0 if (raw_int >> 63) == 0 else -1.0
            weight = 0.5 if token.startswith("3g:") else 1.5
            vector[bucket] += sign * weight

        norm = math.sqrt(sum(v * v for v in vector))
        if norm > 0:
            vector = [v / norm for v in vector]
        return vector

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_single(text) for text in texts]


class SentenceTransformerEmbedder(BaseEmbedder):
    """Neural embedding provider backed by sentence-transformers (when configured)."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        super().__init__()
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self._model = SentenceTransformer(model_name)

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, normalize_embeddings=True)
        return [vec.tolist() for vec in vectors]


class ChromaEmbeddingAdapter(EmbeddingFunction[Documents]):
    """Adapts a BaseEmbedder to ChromaDB's 1.5+ EmbeddingFunction protocol."""

    def __init__(self, embedder: BaseEmbedder | None = None) -> None:
        self.embedder = embedder or DeterministicCodeEmbedder()

    def __call__(self, input: Documents) -> Embeddings:
        return self.embedder.embed_documents(list(input))

    def embed_query(self, input: Documents) -> Embeddings:
        return [self.embedder.embed_query(text) for text in input]

    @staticmethod
    def name() -> str:
        return "incremental_code_analyzer_embedder"

    def get_config(self) -> dict[str, Any]:
        return {"provider": self.embedder.__class__.__name__}

    @staticmethod
    def build_from_config(config: dict[str, Any]) -> ChromaEmbeddingAdapter:
        return ChromaEmbeddingAdapter(DeterministicCodeEmbedder())


def create_embedder(provider: str | None = None) -> BaseEmbedder:
    """Factory creating an embedder from argument or EMBEDDING_PROVIDER env var."""
    selected = (provider or os.getenv("EMBEDDING_PROVIDER", "deterministic")).strip().lower()
    if selected == "sentence_transformer":
        model_name = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
        return SentenceTransformerEmbedder(model_name=model_name)
    return DeterministicCodeEmbedder()
