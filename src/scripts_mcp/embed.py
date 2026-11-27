"""Lazy-loaded local ONNX embeddings and cross-encoder reranking via fastembed."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import TYPE_CHECKING

from scripts_mcp.config import Config

if TYPE_CHECKING:
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder

_SERVICE_CACHE: dict[tuple[str, str, str], EmbeddingService] = {}


def has_fastembed() -> bool:
    """Return True when the optional fastembed package is installed."""
    return importlib.util.find_spec("fastembed") is not None


def normalize_rerank_score(logit: float, shift: float = 0.0, temp: float = 1.0) -> float:
    """Map raw cross-encoder logit into (0, 1) via clamped sigmoid."""
    scaled = (logit - shift) / max(temp, 1e-6)
    clamped = max(-60.0, min(60.0, scaled))
    return 1.0 / (1.0 + math.exp(-clamped))


class EmbeddingService:
    """Lazy-loading wrapper around fastembed TextEmbedding and TextCrossEncoder."""

    def __init__(
        self,
        embed_model: str,
        rerank_model: str,
        models_dir: Path,
        query_prefix: str = "",
    ) -> None:
        self.embed_model = embed_model
        self.rerank_model = rerank_model
        self.models_dir = models_dir
        self.query_prefix = query_prefix
        self._embedder: TextEmbedding | None = None
        self._reranker: TextCrossEncoder | None = None

    @classmethod
    def for_config(cls, config: Config) -> EmbeddingService:
        """Return a process-cached EmbeddingService for the given Config."""
        key = (config.embed_model, config.rerank_model, str(config.models_dir))
        svc = _SERVICE_CACHE.get(key)
        if svc is None:
            svc = cls(
                embed_model=config.embed_model,
                rerank_model=config.rerank_model,
                models_dir=config.models_dir,
                query_prefix=config.query_prefix,
            )
            _SERVICE_CACHE[key] = svc
        else:
            svc.query_prefix = config.query_prefix
        return svc

    def _get_embedder(self) -> TextEmbedding:
        if self._embedder is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:
                raise RuntimeError(
                    "Local embeddings require optional extra: "
                    "uv sync --extra local-embeddings "
                    "(or use default SCRIPTS_MCP_SEARCH_MODE=agent)."
                ) from exc

            self.models_dir.mkdir(parents=True, exist_ok=True)
            self._embedder = TextEmbedding(
                model_name=self.embed_model,
                cache_dir=str(self.models_dir),
            )
        return self._embedder

    def _get_reranker(self) -> TextCrossEncoder:
        if self._reranker is None:
            try:
                from fastembed.rerank.cross_encoder import TextCrossEncoder
            except ImportError as exc:
                raise RuntimeError(
                    "Local reranking requires optional extra: "
                    "uv sync --extra local-embeddings "
                    "(or use default SCRIPTS_MCP_SEARCH_MODE=agent)."
                ) from exc

            self.models_dir.mkdir(parents=True, exist_ok=True)
            self._reranker = TextCrossEncoder(
                model_name=self.rerank_model,
                cache_dir=str(self.models_dir),
            )
        return self._reranker

    def embed_texts(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        """Embed a batch of passages/documents into float vectors."""
        if not texts:
            return []
        embedder = self._get_embedder()
        return [
            [float(x) for x in vec]
            for vec in embedder.embed(texts, batch_size=batch_size)
        ]

    def embed_query(self, query: str) -> list[float]:
        """Embed a search query (applying optional query_prefix)."""
        text = f"{self.query_prefix}{query}" if self.query_prefix else query
        return self.embed_texts([text], batch_size=1)[0]

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        """Score (query, passage) pairs with the cross-encoder, returning raw logits."""
        if not passages:
            return []
        reranker = self._get_reranker()
        return [float(s) for s in reranker.rerank(query, passages)]
