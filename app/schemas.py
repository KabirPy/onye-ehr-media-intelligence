from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field


class IngestRequest(BaseModel):
    """Accepts raw, messy records directly in the request body -- handy for
    the frontend demo and for tests -- as an alternative to pointing the
    pipeline at files on disk via the CLI."""

    patients: list[dict] = Field(default_factory=list)
    documents: list[dict] = Field(default_factory=list)
    source_system: str = "api_upload"
    generate_summaries: bool = True


class IngestResponse(BaseModel):
    patients_ingested: int
    media_records_ingested: int
    dropped_records: list[str]
    audit_log_entries: int
    validation_report: dict
    summaries_generated: int


class SearchRequest(BaseModel):
    query: str
    top_k: int = 5
    resource_type: Optional[str] = None  # "document" | "diagnostic" | "summary"
    start_date: Optional[date] = None
    end_date: Optional[date] = None


class SearchResultResponse(BaseModel):
    record_id: str
    patient_mrn: str
    patient_name: str
    resource_type: str
    title: str
    record_date: Optional[str]
    snippet: str
    relevance_score: float


class SearchResponse(BaseModel):
    query: str
    took_ms: float
    results: list[SearchResultResponse]


class PatientSummary(BaseModel):
    mrn: str
    name: str
    date_of_birth: Optional[str]


class ClinicalSummaryResponse(BaseModel):
    patient_mrn: str
    chief_concern: str
    key_diagnoses: list[str]
    recent_media_records: list[str]
    flagged_anomalies: list[str]
    raw_text: str
    provider: str
    is_ai_generated: bool
    disclaimer: str
