"""
Canonical intermediate representation.

Raw EHR exports arrive in inconsistent shapes (JSON exports, scanned-note
CSVs, etc). Everything gets normalized into these Pydantic v2 models before
it is ever touched by the FHIR mapper. Keeping this layer separate from
`fhir.resources` means cleaning logic can be unit-tested in isolation,
without needing FHIR schema validity for every intermediate step.
"""
from __future__ import annotations

import enum
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class Gender(str, enum.Enum):
    """Canonical FHIR AdministrativeGender codes."""

    MALE = "male"
    FEMALE = "female"
    OTHER = "other"
    UNKNOWN = "unknown"


class ResourceKind(str, enum.Enum):
    DOCUMENT = "document"
    DIAGNOSTIC = "diagnostic"


class AuditAction(str, enum.Enum):
    FIELD_DEFAULTED = "field_defaulted"
    FIELD_NORMALIZED = "field_normalized"
    DUPLICATE_MERGED = "duplicate_merged"
    IDENTIFIER_CONFLICT_RESOLVED = "identifier_conflict_resolved"
    RECORD_DROPPED = "record_dropped"


class AuditLogEntry(BaseModel):
    """One line of the per-record audit trail."""

    record_id: str
    action: AuditAction
    field: Optional[str] = None
    original_value: Optional[str] = None
    new_value: Optional[str] = None
    reason: str


class CanonicalPatient(BaseModel):
    """Normalized patient demographics -> maps 1:1 to FHIR Patient."""

    mrn: str = Field(..., description="Canonical Medical Record Number, digits only")
    first_name: str
    last_name: str
    date_of_birth: Optional[date] = None
    gender: Gender = Gender.UNKNOWN
    source_system: str = "unknown"

    @field_validator("mrn")
    @classmethod
    def mrn_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("mrn must not be empty")
        return v.strip()


class CanonicalMediaRecord(BaseModel):
    """
    Normalized unstructured record: a lab PDF, imaging note, discharge
    summary, or scanned note. Maps to either FHIR DocumentReference (kind=
    DOCUMENT) or DiagnosticReport (kind=DIAGNOSTIC) depending on `kind`.
    """

    record_id: str
    patient_mrn: str
    kind: ResourceKind
    title: str
    content_type: str = "text/plain"
    record_date: Optional[datetime] = None
    text: str = ""
    status: str = "current"
    source_system: str = "unknown"


class CleaningResult(BaseModel):
    """Output of the ingestion pipeline: clean records + full audit trail."""

    patients: list[CanonicalPatient] = Field(default_factory=list)
    media_records: list[CanonicalMediaRecord] = Field(default_factory=list)
    audit_log: list[AuditLogEntry] = Field(default_factory=list)
    dropped_record_ids: list[str] = Field(default_factory=list)
