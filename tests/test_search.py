from __future__ import annotations

from datetime import datetime

from app.models.canonical import CanonicalMediaRecord, CanonicalPatient, Gender, ResourceKind
from app.search.embeddings import EmbeddingModel
from app.search.service import SearchService
from app.search.vector_store import InMemoryVectorStore


def _service() -> SearchService:
    # Force the dependency-free fallback path explicitly, so this test
    # suite never requires chromadb / sentence-transformers to be
    # installed or a model to be downloaded.
    return SearchService(embedder=EmbeddingModel(), store=InMemoryVectorStore())


def test_index_and_search_returns_relevant_record():
    service = _service()
    patient = CanonicalPatient(mrn="000123", first_name="Jane", last_name="Doe", gender=Gender.FEMALE)
    records = [
        CanonicalMediaRecord(
            record_id="d1", patient_mrn="000123", kind=ResourceKind.DOCUMENT,
            title="Discharge Summary", record_date=datetime(2026, 1, 15),
            text="Patient presented with chest pain and shortness of breath.",
        ),
        CanonicalMediaRecord(
            record_id="d2", patient_mrn="000123", kind=ResourceKind.DIAGNOSTIC,
            title="Lab Result", record_date=datetime(2026, 1, 20),
            text="Fasting glucose elevated, possible early-stage diabetes.",
        ),
    ]
    service.index_patient(patient, records)

    results = service.search("chest pain", top_k=5)
    assert len(results) == 2
    assert results[0].record_id == "record:d1"  # chest-pain doc should rank first
    assert 0.0 <= results[0].score <= 1.0


def test_search_respects_resource_type_filter():
    service = _service()
    patient = CanonicalPatient(mrn="000456", first_name="A", last_name="B")
    records = [
        CanonicalMediaRecord(record_id="x1", patient_mrn="000456", kind=ResourceKind.DOCUMENT,
                              title="Note", text="general progress note"),
        CanonicalMediaRecord(record_id="x2", patient_mrn="000456", kind=ResourceKind.DIAGNOSTIC,
                              title="Lab", text="general lab result"),
    ]
    service.index_patient(patient, records)

    results = service.search("general", top_k=5, resource_type="diagnostic")
    assert len(results) == 1
    assert results[0].resource_type == "diagnostic"


def test_search_respects_date_range_filter():
    service = _service()
    patient = CanonicalPatient(mrn="000789", first_name="C", last_name="D")
    records = [
        CanonicalMediaRecord(record_id="y1", patient_mrn="000789", kind=ResourceKind.DOCUMENT,
                              title="Old Note", record_date=datetime(2020, 1, 1), text="old record content"),
        CanonicalMediaRecord(record_id="y2", patient_mrn="000789", kind=ResourceKind.DOCUMENT,
                              title="Recent Note", record_date=datetime(2026, 1, 1), text="recent record content"),
    ]
    service.index_patient(patient, records)

    results = service.search("record content", top_k=5, start_date=datetime(2025, 1, 1).date())
    assert len(results) == 1
    assert results[0].record_id == "record:y2"


def test_search_end_date_excludes_records_after_it():
    service = _service()
    patient = CanonicalPatient(mrn="000790", first_name="C", last_name="D")
    records = [
        CanonicalMediaRecord(record_id="w1", patient_mrn="000790", kind=ResourceKind.DOCUMENT,
                              title="Early Note", record_date=datetime(2026, 1, 1), text="visit record alpha"),
        CanonicalMediaRecord(record_id="w2", patient_mrn="000790", kind=ResourceKind.DOCUMENT,
                              title="Late Note", record_date=datetime(2026, 6, 1), text="visit record beta"),
    ]
    service.index_patient(patient, records)

    results = service.search("visit record", top_k=5, end_date=datetime(2026, 3, 1).date())
    assert len(results) == 1
    assert results[0].record_id == "record:w1"


def test_search_with_date_filter_excludes_undated_records():
    service = _service()
    patient = CanonicalPatient(mrn="000791", first_name="C", last_name="D")
    records = [
        CanonicalMediaRecord(record_id="v1", patient_mrn="000791", kind=ResourceKind.DOCUMENT,
                              title="Undated Note", record_date=None, text="visit record undated"),
        CanonicalMediaRecord(record_id="v2", patient_mrn="000791", kind=ResourceKind.DOCUMENT,
                              title="Dated Note", record_date=datetime(2026, 1, 1), text="visit record dated"),
    ]
    service.index_patient(patient, records)

    # No date filter -> both eligible
    assert len(service.search("visit record", top_k=5)) == 2

    # With a date filter, the undated record can't be verified in-range and is excluded
    results = service.search("visit record", top_k=5, start_date=datetime(2020, 1, 1).date())
    assert len(results) == 1
    assert results[0].record_id == "record:v2"


def test_top_k_limits_result_count():
    service = _service()
    patient = CanonicalPatient(mrn="000999", first_name="E", last_name="F")
    records = [
        CanonicalMediaRecord(record_id=f"z{i}", patient_mrn="000999", kind=ResourceKind.DOCUMENT,
                              title=f"Note {i}", text=f"note number {i} about routine care")
        for i in range(10)
    ]
    service.index_patient(patient, records)

    results = service.search("routine care", top_k=3)
    assert len(results) == 3
