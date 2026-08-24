from __future__ import annotations

from datetime import date

from app.llm.base import LLMProvider
from app.llm.summarizer import Summarizer, _record_hash
from app.models.canonical import CanonicalMediaRecord, CanonicalPatient, Gender, ResourceKind


class _StubProvider(LLMProvider):
    """Counts calls so tests can assert the cache actually prevents a
    second LLM call, and returns a fixed, well-formed response."""

    name = "stub"

    def __init__(self) -> None:
        self.call_count = 0

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        self.call_count += 1
        return (
            "Chief Concern: Chest pain, resolved.\n"
            "Key Diagnoses: None documented\n"
            "Recent Media Records: Discharge Summary (2026-01-15)\n"
            "Flagged Anomalies: Elevated troponin\n"
        )


def _patient() -> CanonicalPatient:
    return CanonicalPatient(mrn="000123", first_name="Jane", last_name="Doe",
                             date_of_birth=date(1985, 6, 12), gender=Gender.FEMALE)


def _records() -> list[CanonicalMediaRecord]:
    return [
        CanonicalMediaRecord(record_id="d1", patient_mrn="000123", kind=ResourceKind.DOCUMENT,
                              title="Discharge Summary", text="Patient discharged, chest pain resolved."),
    ]


def test_summary_is_parsed_into_structured_fields(tmp_db):
    provider = _StubProvider()
    summarizer = Summarizer(provider=provider, db=tmp_db)

    summary = summarizer.summarize_patient(_patient(), _records())

    assert summary.chief_concern == "Chest pain, resolved."
    assert summary.flagged_anomalies == ["Elevated troponin"]
    assert summary.key_diagnoses == []
    assert summary.is_ai_generated is True
    assert "not a clinical decision" in summary.disclaimer


def test_repeated_summarization_hits_cache_and_skips_llm_call(tmp_db):
    provider = _StubProvider()
    summarizer = Summarizer(provider=provider, db=tmp_db)
    patient, records = _patient(), _records()

    summarizer.summarize_patient(patient, records)
    summarizer.summarize_patient(patient, records)  # should be a cache hit

    assert provider.call_count == 1


def test_changing_record_content_invalidates_cache(tmp_db):
    provider = _StubProvider()
    summarizer = Summarizer(provider=provider, db=tmp_db)
    patient = _patient()

    summarizer.summarize_patient(patient, _records())
    changed_records = _records()
    changed_records[0].text = "A materially different note."
    summarizer.summarize_patient(patient, changed_records)

    assert provider.call_count == 2  # different record hash -> cache miss


def test_force_refresh_bypasses_cache(tmp_db):
    provider = _StubProvider()
    summarizer = Summarizer(provider=provider, db=tmp_db)
    patient, records = _patient(), _records()

    summarizer.summarize_patient(patient, records)
    summarizer.summarize_patient(patient, records, force_refresh=True)

    assert provider.call_count == 2


def test_record_hash_is_order_independent():
    patient = _patient()
    records = _records() + [
        CanonicalMediaRecord(record_id="d2", patient_mrn="000123", kind=ResourceKind.DIAGNOSTIC,
                              title="Lab", text="normal"),
    ]
    assert _record_hash(patient, records) == _record_hash(patient, list(reversed(records)))
