"""
Embedding backend for semantic search.

Default: `sentence-transformers` (all-MiniLM-L6-v2 per the assessment
brief) -- a small, fast, local model, so search works without an extra
API key or per-query cost.

Fallback: a deterministic hashing-based embedding (no ML dependency at
all), used automatically when `sentence-transformers` isn't installed or
when EHR_USE_MOCK_LLM=1. This keeps `pytest` runnable in constrained CI
sandboxes without a ~90MB model download, while exercising the exact same
vector-store and ranking code path the real model uses.
"""
from __future__ import annotations

import hashlib
import math
from typing import Sequence

from app.config import settings

_FALLBACK_DIM = 384  # matches all-MiniLM-L6-v2's output dimension


class EmbeddingModel:
    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name or settings.embedding_model
        self._model = None
        self._use_fallback = False

    def _load(self) -> None:
        if self._model is not None or self._use_fallback:
            return
        try:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        except Exception:
            # No network / package missing / model download blocked --
            # degrade to the deterministic fallback rather than crashing.
            self._use_fallback = True

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        self._load()
        if self._use_fallback:
            return [self._fallback_embed(t) for t in texts]
        vectors = self._model.encode(list(texts), normalize_embeddings=True)
        return [v.tolist() for v in vectors]

    @staticmethod
    def _fallback_embed(text: str, dim: int = _FALLBACK_DIM) -> list[float]:
        """Deterministic bag-of-hashed-tokens embedding, L2-normalized.
        Not semantically meaningful the way a real transformer is, but
        stable, dependency-free, and good enough to unit-test ranking /
        filtering logic end-to-end."""
        vec = [0.0] * dim
        tokens = text.lower().split()
        if not tokens:
            return vec
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]
