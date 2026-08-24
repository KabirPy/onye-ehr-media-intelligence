"""
Task 4: semantic search.

Indexes two kinds of text per patient: (1) each individual media record's
text (so a query can surface a specific lab/imaging note), and (2) the AI
summary's raw text (so a query can surface "the gist" of a patient even
if no single record mentions the query terms). Both carry enough metadata
(resource type, ISO date, patient identity) to support the required
filters.

Date-range filtering deliberately does NOT rely on the vector store's
native `where` clause: chromadb supports numeric/string range operators,
but FAISS (also an allowed backend per the assessment's required stack)
has no metadata filtering at all. So resource-type filtering is pushed
into the store's `where` clause (fast, and universally supported as an
equality filter), while date-range filtering is done as an explicit
ISO-8601 string comparison in Python after retrieval -- portable across
either backend. To keep this accurate, the pool of candidates pulled from
the store is over-fetched before the date filter and top-k truncation are
applied, so a date-filtered query doesn't return fewer than `top_k`
results just because some of the closest embedding matches happened to
fall outside the date range.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from app.models.canonical import CanonicalMediaRecord, CanonicalPatient, ResourceKind
from app.models.summary import ClinicalSummary
from app.search.embeddings import EmbeddingModel
from app.search.vector_store import VectorStore, get_vector_store

# How many extra candidates to pull from the vector store before applying
# the Python-side date filter, so filtering doesn't starve the final top_k.
_OVERFETCH_MULTIPLIER = 5
_OVERFETCH_MINIMUM = 25


def _record_date_iso(dt: Optional[datetime | date]) -> str:
    """Empty string (not None) so it's always present as chromadb metadata
    -- chromadb rejects/drops metadata fields with a None value."""
    if dt is None:
        return ""
    if isinstance(dt, datetime):
        return dt.date().isoformat()
    return dt.isoformat()


class SearchResult:
    def __init__(self, record_id: str, patient_mrn: str, patient_name: str,
                 resource_type: str, title: str, record_date: Optional[str],
                 snippet: str, score: float) -> None:
        self.record_id = record_id
        self.patient_mrn = patient_mrn
        self.patient_name = patient_name
        self.resource_type = resource_type
        self.title = title
        self.record_date = record_date
        self.snippet = snippet
        self.score = score

    def as_dict(self) -> dict:
        return {
            "record_id": self.record_id,
            "patient_mrn": self.patient_mrn,
            "patient_name": self.patient_name,
            "resource_type": self.resource_type,
            "title": self.title,
            "record_date": self.record_date,
            "snippet": self.snippet,
            "relevance_score": round(self.score, 4),
        }


class SearchService:
    def __init__(self, embedder: EmbeddingModel | None = None, store: VectorStore | None = None) -> None:
        self.embedder = embedder or EmbeddingModel()
        self.store = store or get_vector_store()

    def index_patient(
        self,
        patient: CanonicalPatient,
        records: list[CanonicalMediaRecord],
        summary: Optional[ClinicalSummary] = None,
    ) -> None:
        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict] = []

        patient_name = f"{patient.first_name} {patient.last_name}"

        for r in records:
            text = f"{r.title}\n{r.text}".strip()
            ids.append(f"record:{r.record_id}")
            documents.append(text)
            metadatas.append({
                "patient_mrn": patient.mrn,
                "patient_name": patient_name,
                "resource_type": r.kind.value,
                "title": r.title,
                # ISO-8601 string, e.g. "2026-01-20". Lexicographic string
                # comparison on this format matches chronological order,
                # which is what the Python-side date filter below relies on.
                "record_date_iso": _record_date_iso(r.record_date),
            })

        if summary is not None and summary.raw_text:
            ids.append(f"summary:{patient.mrn}")
            documents.append(summary.raw_text)
            metadatas.append({
                "patient_mrn": patient.mrn,
                "patient_name": patient_name,
                "resource_type": "summary",
                "title": f"AI Summary - {patient_name}",
                # Summaries aren't tied to one record date; left blank so
                # they're naturally excluded by an explicit date-range
                # filter rather than given a misleading "generated at" date.
                "record_date_iso": "",
            })

        if not ids:
            return

        embeddings = self.embedder.encode(documents)
        self.store.upsert(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)

    def search(
        self,
        query: str,
        top_k: int = 5,
        resource_type: Optional[str] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> list[SearchResult]:
        [embedding] = self.embedder.encode([query])

        # Only the equality filter (resource_type) is pushed into the
        # store's `where` clause -- the one filtering primitive every
        # backend in the required stack (chromadb *and* FAISS) can either
        # support natively or that we can trivially emulate. Date-range
        # filtering happens below, in Python, on the ISO metadata.
        where: dict = {}
        if resource_type:
            where["resource_type"] = resource_type

        date_filtering = start_date is not None or end_date is not None
        fetch_k = max(top_k * _OVERFETCH_MULTIPLIER, _OVERFETCH_MINIMUM) if date_filtering else top_k

        hits = self.store.query(embedding=embedding, top_k=fetch_k, where=where or None)

        start_iso = start_date.isoformat() if start_date else None
        end_iso = end_date.isoformat() if end_date else None

        results: list[SearchResult] = []
        for hit in hits:
            meta = hit.metadata
            record_iso = meta.get("record_date_iso") or ""

            if date_filtering:
                if not record_iso:
                    continue  # undated records can't be verified within a requested range
                if start_iso and record_iso < start_iso:
                    continue
                if end_iso and record_iso > end_iso:
                    continue

            snippet = hit.document[:280] + ("..." if len(hit.document) > 280 else "")
            results.append(SearchResult(
                record_id=hit.record_id,
                patient_mrn=meta.get("patient_mrn", ""),
                patient_name=meta.get("patient_name", ""),
                resource_type=meta.get("resource_type", ""),
                title=meta.get("title", ""),
                record_date=record_iso or None,
                snippet=snippet,
                score=hit.score,
            ))
            if len(results) >= top_k:
                break

        return results
