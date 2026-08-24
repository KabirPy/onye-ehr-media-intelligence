"""
Maps CanonicalPatient / CanonicalMediaRecord objects to valid HL7 FHIR R4
resources (Patient, DocumentReference, DiagnosticReport) using the
`fhir.resources` library, which gives us pydantic-backed FHIR schema
validation for free -- if a resource is malformed, `fhir.resources` raises
at construction time rather than producing a Bundle that silently fails
downstream.

One FHIR Bundle is generated per patient, containing that patient's
Patient resource plus all of their DocumentReference / DiagnosticReport
resources, wired together with `subject` references.

Note on R4 vs. R4B: `fhir.resources` 7.x moved resource models under
explicit release-line namespaces (`fhir.resources.R4B.*`, `.R5.*`, etc.)
rather than exposing R4 directly at the top level. R4B is a strict
superset of R4 for every resource type used here (Patient,
DocumentReference, DiagnosticReport, Bundle) -- R4B only adds a handful of
new resources and optional fields elsewhere in the spec -- so bundles
built against `fhir.resources.R4B` remain valid R4 content for this
platform's purposes. Importing from `fhir.resources.R4B` is also what
`pip install fhir.resources` actually gives you on any 7.x release; there
is no bare-R4 top-level import path anymore.
"""
from __future__ import annotations

import base64
from typing import Optional

from fhir.resources.R4B.bundle import Bundle, BundleEntry
from fhir.resources.R4B.diagnosticreport import DiagnosticReport
from fhir.resources.R4B.documentreference import (
    DocumentReference,
    DocumentReferenceContent,
)
from fhir.resources.R4B.attachment import Attachment
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.humanname import HumanName
from fhir.resources.R4B.identifier import Identifier
from fhir.resources.R4B.patient import Patient
from fhir.resources.R4B.reference import Reference

from app.models.canonical import (
    CanonicalMediaRecord,
    CanonicalPatient,
    Gender,
    ResourceKind,
)

MRN_SYSTEM_URI = "urn:onye:mrn"


def fhir_json(resource) -> str:
    """pydantic v1/v2-safe JSON serialization for any fhir.resources model.
    `fhir.resources` 7.x models are pydantic v2 `BaseModel`s -- prefer the
    v2-native `model_dump_json()`, falling back to the deprecated v1-style
    `.json()` shim for older installs."""
    if hasattr(resource, "model_dump_json"):
        return resource.model_dump_json()
    return resource.json()  # pydantic v1 fallback


def _patient_fhir_id(mrn: str) -> str:
    """FHIR resource ids must be [A-Za-z0-9\\-\\.]{1,64}; MRNs are already
    alphanumeric after normalization, so this is mostly a safety net."""
    return f"patient-{mrn}"


def fhir_datetime(dt) -> str | None:
    """
    Format a datetime for FHIR `instant` / `dateTime` fields.

    Both FHIR types require a timezone offset whenever a time component is
    present (`instant` always; `dateTime` whenever hours/minutes are
    populated) -- a bare `datetime.isoformat()` on a naive datetime (no
    tzinfo, which is what `dateutil.parser.parse` returns for source data
    that never specified one) produces a string like
    "2026-01-15T00:00:00" that `fhir.resources`' validator correctly
    rejects with "invalid datetime format".

    Since the source data in this pipeline never carries timezone
    information, naive datetimes are treated as UTC -- not because that's
    guaranteed to be correct, but because asserting an unverifiable
    timezone would be worse than being explicit that "no timezone was
    given, so UTC was assumed."
    """
    if dt is None:
        return None
    from datetime import timezone

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def build_patient_resource(patient: CanonicalPatient) -> Patient:
    gender_map = {
        Gender.MALE: "male",
        Gender.FEMALE: "female",
        Gender.OTHER: "other",
        Gender.UNKNOWN: "unknown",
    }
    return Patient(
        id=_patient_fhir_id(patient.mrn),
        identifier=[Identifier(system=MRN_SYSTEM_URI, value=patient.mrn)],
        name=[HumanName(family=patient.last_name, given=[patient.first_name])],
        gender=gender_map[patient.gender],
        # birthDate is FHIR `date` (not `dateTime`/`instant`) -- no time
        # component, so it never needs a timezone. Plain date isoformat is correct here.
        birthDate=patient.date_of_birth.isoformat() if patient.date_of_birth else None,
    )


def build_document_reference(record: CanonicalMediaRecord, patient_fhir_id: str) -> DocumentReference:
    encoded = base64.b64encode(record.text.encode("utf-8")).decode("ascii")
    return DocumentReference(
        id=f"docref-{record.record_id}",
        status=record.status if record.status in {"current", "superseded", "entered-in-error"} else "current",
        type=CodeableConcept(text=record.title),
        subject=Reference(reference=f"Patient/{patient_fhir_id}"),
        date=fhir_datetime(record.record_date),  # DocumentReference.date is FHIR `instant` -- timezone required
        content=[
            DocumentReferenceContent(
                attachment=Attachment(
                    contentType=record.content_type or "text/plain",
                    data=encoded,
                    title=record.title,
                )
            )
        ],
    )


def build_diagnostic_report(record: CanonicalMediaRecord, patient_fhir_id: str) -> DiagnosticReport:
    return DiagnosticReport(
        id=f"diag-{record.record_id}",
        status=record.status if record.status in {
            "registered", "partial", "preliminary", "final", "amended",
            "corrected", "appended", "cancelled", "entered-in-error", "unknown",
        } else "final",
        code=CodeableConcept(text=record.title),
        subject=Reference(reference=f"Patient/{patient_fhir_id}"),
        effectiveDateTime=fhir_datetime(record.record_date),
        conclusion=record.text or None,
    )


def build_patient_bundle(
    patient: CanonicalPatient, media_records: list[CanonicalMediaRecord]
) -> Bundle:
    """Build one `Bundle` (type=collection) containing a patient's Patient
    resource plus every DocumentReference / DiagnosticReport that
    references it, with correct `subject` references."""
    patient_resource = build_patient_resource(patient)
    entries: list[BundleEntry] = [
        BundleEntry(fullUrl=f"urn:uuid:{patient_resource.id}", resource=patient_resource)
    ]

    for record in media_records:
        if record.kind is ResourceKind.DOCUMENT:
            resource = build_document_reference(record, patient_resource.id)
        else:
            resource = build_diagnostic_report(record, patient_resource.id)
        entries.append(BundleEntry(fullUrl=f"urn:uuid:{resource.id}", resource=resource))

    return Bundle(
        id=f"bundle-{patient.mrn}",
        type="collection",
        entry=entries,
    )


def build_bundles_for_patients(
    patients: list[CanonicalPatient], media_records: list[CanonicalMediaRecord]
) -> dict[str, Bundle]:
    """Group media records by patient MRN and build one Bundle per patient.
    Returns {mrn: Bundle}."""
    by_mrn: dict[str, list[CanonicalMediaRecord]] = {}
    for record in media_records:
        by_mrn.setdefault(record.patient_mrn, []).append(record)

    bundles: dict[str, Bundle] = {}
    for patient in patients:
        bundles[patient.mrn] = build_patient_bundle(patient, by_mrn.get(patient.mrn, []))
    return bundles
