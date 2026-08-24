"""
Vector store for semantic search over FHIR document text + AI summaries.

Default: chromadb (persistent, on-disk collection) -- per the assessment's
required stack. A small dependency-free in-memory fallback (cosine
similarity over numpy arrays) is used automatically if chromadb can't be
imported, so the search/ranking logic itself stays testable in any
environment. In a real deployment you'd always want the persistent
Chroma store; the fallback exists purely for constrained CI/sandbox runs.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional

from app.config import settings


@dataclass
class SearchHit:
    record_id: str
    document: str
    metadata: dict[str, Any]
    score: float  # higher = more relevant, in [0, 1]


class VectorStore(ABC):
    @abstractmethod
    def upsert(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None: ...

    @abstractmethod
    def query(
        self,
        embedding: list[float],
        top_k: int,
        where: Optional[dict[str, Any]] = None,
    ) -> list[SearchHit]: ...


class ChromaVectorStore(VectorStore):
    def __init__(self, path: str | None = None, collection_name: str = "ehr_records") -> None:
        import chromadb

        self._client = chromadb.PersistentClient(path=path or settings.vector_store_path)
        self._collection = self._client.get_or_create_collection(collection_name)

    def upsert(self, ids, embeddings, documents, metadatas) -> None:
        self._collection.upsert(
            ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas
        )

    def query(self, embedding, top_k, where=None) -> list[SearchHit]:
        result = self._collection.query(
            query_embeddings=[embedding],
            n_results=top_k,
            where=where or None,
        )
        hits: list[SearchHit] = []
        ids = result.get("ids", [[]])[0]
        docs = result.get("documents", [[]])[0]
        metas = result.get("metadatas", [[]])[0]
        dists = result.get("distances", [[]])[0]
        for rid, doc, meta, dist in zip(ids, docs, metas, dists):
            # Chroma returns a distance (lower = closer); convert to a
            # 0-1 "relevance score" (higher = more relevant) for the API/UI.
            score = 1.0 / (1.0 + max(dist, 0.0))
            hits.append(SearchHit(record_id=rid, document=doc, metadata=meta, score=score))
        return hits


class InMemoryVectorStore(VectorStore):
    """Cosine-similarity fallback. Supports the small subset of Chroma's
    `where` syntax this app actually uses: exact-match equality plus
    `$gte`/`$lte` on numeric fields (used for date-range filtering)."""

    def __init__(self) -> None:
        self._ids: list[str] = []
        self._embeddings: list[list[float]] = []
        self._documents: list[str] = []
        self._metadatas: list[dict[str, Any]] = []

    def upsert(self, ids, embeddings, documents, metadatas) -> None:
        for rid, emb, doc, meta in zip(ids, embeddings, documents, metadatas):
            if rid in self._ids:
                idx = self._ids.index(rid)
                self._embeddings[idx] = emb
                self._documents[idx] = doc
                self._metadatas[idx] = meta
            else:
                self._ids.append(rid)
                self._embeddings.append(emb)
                self._documents.append(doc)
                self._metadatas.append(meta)

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        norm_a = sum(x * x for x in a) ** 0.5 or 1.0
        norm_b = sum(y * y for y in b) ** 0.5 or 1.0
        return dot / (norm_a * norm_b)

    @staticmethod
    def _matches(meta: dict[str, Any], where: dict[str, Any]) -> bool:
        for key, condition in where.items():
            value = meta.get(key)
            if isinstance(condition, dict):
                if "$gte" in condition and not (value is not None and value >= condition["$gte"]):
                    return False
                if "$lte" in condition and not (value is not None and value <= condition["$lte"]):
                    return False
            else:
                if value != condition:
                    return False
        return True

    def query(self, embedding, top_k, where=None) -> list[SearchHit]:
        scored: list[SearchHit] = []
        for rid, emb, doc, meta in zip(self._ids, self._embeddings, self._documents, self._metadatas):
            if where and not self._matches(meta, where):
                continue
            sim = self._cosine(embedding, emb)  # in [-1, 1]
            score = (sim + 1.0) / 2.0  # normalize to [0, 1]
            scored.append(SearchHit(record_id=rid, document=doc, metadata=meta, score=score))
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]


def get_vector_store() -> VectorStore:
    try:
        return ChromaVectorStore()
    except Exception:
        return InMemoryVectorStore()
