"""
Data-quality cleaning for messy, heterogeneous EHR records.

This module is the part of the pipeline most worth unit-testing well: it
is where "missing fields, inconsistent date formats, duplicate records,
conflicting patient identifiers" (per the assessment brief) actually get
resolved, and every decision is written to an audit log so a clinician (or
a reviewer) can see exactly what changed and why.

Design choice: cleaning never silently fixes ambiguous data without a
trace. Every default, normalization, merge, or drop appends an
`AuditLogEntry`. That trades a bit of verbosity for the auditability a
clinical data pipeline needs.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any, Optional

from dateutil import parser as dateutil_parser

from app.models.canonical import (
    AuditAction,
    AuditLogEntry,
    CanonicalMediaRecord,
    CanonicalPatient,
    CleaningResult,
    Gender,
    ResourceKind,
)

_GENDER_MAP = {
    "m": Gender.MALE,
    "male": Gender.MALE,
    "f": Gender.FEMALE,
    "female": Gender.FEMALE,
    "o": Gender.OTHER,
    "other": Gender.OTHER,
    "u": Gender.UNKNOWN,
    "unk": Gender.UNKNOWN,
    "unknown": Gender.UNKNOWN,
    "": Gender.UNKNOWN,
}

_MRN_STRIP_RE = re.compile(r"[^0-9A-Za-z]")


def normalize_mrn(raw: Optional[str]) -> Optional[str]:
    """
    Canonicalize MRN formats like "MRN-000123", "mrn000123", "  123  " into
    a single comparable form: uppercase, non-alphanumeric characters
    stripped, leading zeros preserved (they can be clinically meaningful in
    some MRN schemes, so we don't strip them).
    """
    if raw is None:
        return None
    cleaned = _MRN_STRIP_RE.sub("", str(raw)).upper()
    cleaned = re.sub(r"^MRN", "", cleaned)  # drop a literal "MRN" prefix
    return cleaned or None


def normalize_gender(raw: Optional[str]) -> Gender:
    if raw is None:
        return Gender.UNKNOWN
    return _GENDER_MAP.get(str(raw).strip().lower(), Gender.UNKNOWN)


def normalize_date(raw: Any) -> Optional[datetime]:
    """
    Parse dates from inconsistent formats (MM/DD/YYYY, YYYY-MM-DD,
    "March 1 2026", "2026.03.01", Excel-style, etc). Returns None (rather
    than raising) if the value is genuinely unparseable, since a bad date
    should not crash the whole ingestion run -- it should be flagged.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, (datetime, date)):
        return raw if isinstance(raw, datetime) else datetime(raw.year, raw.month, raw.day)
    try:
        # dayfirst=False assumes US-style MM/DD/YYYY when ambiguous, which
        # matches the Epic-style exports this platform targets.
        return dateutil_parser.parse(str(raw), dayfirst=False, fuzzy=True)
    except (ValueError, OverflowError):
        return None


class Cleaner:
    """
    Stateful cleaning session. Instantiate once per ingestion run so the
    audit log and dedup/conflict bookkeeping accumulate across every
    record processed in that run.
    """

    def __init__(self) -> None:
        self.audit_log: list[AuditLogEntry] = []
        self.dropped_record_ids: list[str] = []
        # canonical mrn -> the CanonicalPatient currently kept for it
        self._patients_by_mrn: dict[str, CanonicalPatient] = {}
        # canonical mrn -> raw identity signature (name+dob) first seen,
        # used to detect conflicting identifiers reusing the same MRN.
        self._identity_by_mrn: dict[str, tuple[str, str, Optional[date]]] = {}
        # record_id -> the CanonicalMediaRecord currently kept for it, so a
        # re-exported batch (same doc_id sent twice) is deduplicated rather
        # than producing two records with the same id downstream (which
        # both FHIR resource ids and the search index require to be unique).
        self._media_records_by_id: dict[str, CanonicalMediaRecord] = {}

    def _log(
        self,
        record_id: str,
        action: AuditAction,
        reason: str,
        field: Optional[str] = None,
        original_value: Optional[Any] = None,
        new_value: Optional[Any] = None,
    ) -> None:
        self.audit_log.append(
            AuditLogEntry(
                record_id=record_id,
                action=action,
                field=field,
                original_value=None if original_value is None else str(original_value),
                new_value=None if new_value is None else str(new_value),
                reason=reason,
            )
        )

    # ------------------------------------------------------------------ #
    # Patients
    # ------------------------------------------------------------------ #
    def clean_patient(self, raw: dict[str, Any], source_system: str) -> Optional[CanonicalPatient]:
        raw_mrn = raw.get("mrn") or raw.get("MRN") or raw.get("patient_id") or raw.get("mrn_number")
        record_id = str(raw_mrn or raw.get("id") or uuid.uuid4())
        mrn = normalize_mrn(raw_mrn)

        if not mrn:
            self._log(
                record_id, AuditAction.RECORD_DROPPED,
                reason="Patient record had no usable MRN/identifier.",
            )
            self.dropped_record_ids.append(record_id)
            return None

        first_name = (raw.get("first_name") or raw.get("first") or "").strip()
        last_name = (raw.get("last_name") or raw.get("last") or "").strip()
        if not first_name:
            self._log(record_id, AuditAction.FIELD_DEFAULTED, field="first_name",
                       original_value=first_name, new_value="Unknown",
                       reason="Missing first name; defaulted so downstream FHIR mapping doesn't fail.")
            first_name = "Unknown"
        if not last_name:
            self._log(record_id, AuditAction.FIELD_DEFAULTED, field="last_name",
                       original_value=last_name, new_value="Unknown",
                       reason="Missing last name; defaulted so downstream FHIR mapping doesn't fail.")
            last_name = "Unknown"

        raw_dob = raw.get("dob") or raw.get("date_of_birth") or raw.get("birth_date")
        parsed_dob_dt = normalize_date(raw_dob)
        dob = parsed_dob_dt.date() if parsed_dob_dt else None
        if raw_dob and dob is None:
            self._log(record_id, AuditAction.FIELD_NORMALIZED, field="date_of_birth",
                       original_value=raw_dob, new_value=None,
                       reason="DOB present but unparseable; stored as null rather than guessing.")
        elif raw_dob:
            self._log(record_id, AuditAction.FIELD_NORMALIZED, field="date_of_birth",
                       original_value=raw_dob, new_value=dob.isoformat(),
                       reason="Normalized inconsistent date format to ISO-8601.")

        raw_gender = raw.get("gender") or raw.get("sex")
        gender = normalize_gender(raw_gender)
        if raw_gender and gender is Gender.UNKNOWN and str(raw_gender).strip().lower() not in _GENDER_MAP:
            self._log(record_id, AuditAction.FIELD_NORMALIZED, field="gender",
                       original_value=raw_gender, new_value=gender.value,
                       reason="Unrecognized gender code mapped to 'unknown' rather than guessed.")

        candidate = CanonicalPatient(
            mrn=mrn,
            first_name=first_name,
            last_name=last_name,
            date_of_birth=dob,
            gender=gender,
            source_system=source_system,
        )

        return self._resolve_patient_identity(record_id, mrn, candidate)

    def _resolve_patient_identity(
        self, record_id: str, mrn: str, candidate: CanonicalPatient
    ) -> Optional[CanonicalPatient]:
        """
        Handles both duplicate-record merging (same MRN, same identity,
        arriving twice -- e.g. once from Epic export, once re-scanned) and
        identifier conflicts (same MRN reused for what looks like a
        different patient, which happens with MRN recycling or transcription
        errors and must NOT be silently merged).
        """
        signature = (
            candidate.first_name.strip().lower(),
            candidate.last_name.strip().lower(),
            candidate.date_of_birth,
        )

        if mrn not in self._patients_by_mrn:
            self._patients_by_mrn[mrn] = candidate
            self._identity_by_mrn[mrn] = signature
            return candidate

        existing = self._patients_by_mrn[mrn]
        existing_signature = self._identity_by_mrn[mrn]

        same_identity = (
            signature[0] == existing_signature[0]
            and signature[1] == existing_signature[1]
            and (
                signature[2] == existing_signature[2]
                or signature[2] is None
                or existing_signature[2] is None
            )
        )

        if same_identity:
            # Duplicate record for the same patient -> merge, preferring
            # whichever record has more complete data per field.
            merged = CanonicalPatient(
                mrn=mrn,
                first_name=existing.first_name or candidate.first_name,
                last_name=existing.last_name or candidate.last_name,
                date_of_birth=existing.date_of_birth or candidate.date_of_birth,
                gender=existing.gender if existing.gender != Gender.UNKNOWN else candidate.gender,
                source_system=existing.source_system,
            )
            self._log(record_id, AuditAction.DUPLICATE_MERGED,
                       reason=f"MRN {mrn} seen more than once with matching identity; merged into one patient record.")
            self._patients_by_mrn[mrn] = merged
            return merged

        # Same MRN, different apparent identity -> conflict. We do not
        # silently overwrite: keep the first-seen patient as the record of
        # truth and flag the conflict for human review, dropping the
        # newer, contradictory identity rather than risk a data mix-up.
        self._log(
            record_id, AuditAction.IDENTIFIER_CONFLICT_RESOLVED,
            field="mrn", original_value=str(existing_signature), new_value=str(signature),
            reason=(f"MRN {mrn} is claimed by two different-looking patient identities "
                    f"({existing_signature} vs {signature}). Kept the first-seen identity; "
                    "flagged for manual review rather than auto-merging."),
        )
        self.dropped_record_ids.append(record_id)
        return None

    # ------------------------------------------------------------------ #
    # Media records (documents / diagnostics)
    # ------------------------------------------------------------------ #
    def clean_media_record(self, raw: dict[str, Any], source_system: str) -> Optional[CanonicalMediaRecord]:
        record_id = str(
            raw.get("doc_id") or raw.get("record_id") or raw.get("id") or uuid.uuid4()
        )

        raw_mrn = raw.get("mrn") or raw.get("patient_mrn") or raw.get("patient_id")
        mrn = normalize_mrn(raw_mrn)
        if not mrn:
            self._log(record_id, AuditAction.RECORD_DROPPED,
                       reason="Media record has no patient MRN reference; cannot link to a patient.")
            self.dropped_record_ids.append(record_id)
            return None

        raw_type = str(raw.get("type") or raw.get("record_type") or raw.get("note_type") or "").lower()
        kind = ResourceKind.DIAGNOSTIC if any(
            k in raw_type for k in ("lab", "diagnostic", "result")
        ) else ResourceKind.DOCUMENT

        title = raw.get("title") or raw.get("type") or raw.get("note_type") or "Untitled record"

        raw_date = raw.get("date") or raw.get("record_date") or raw.get("note_date")
        record_dt = normalize_date(raw_date)
        if raw_date and record_dt is None:
            self._log(record_id, AuditAction.FIELD_NORMALIZED, field="record_date",
                       original_value=raw_date, new_value=None,
                       reason="Record date unparseable; stored as null rather than guessing.")
        elif raw_date:
            self._log(record_id, AuditAction.FIELD_NORMALIZED, field="record_date",
                       original_value=raw_date, new_value=record_dt.isoformat(),
                       reason="Normalized inconsistent date format to ISO-8601.")

        text = raw.get("text") or raw.get("note_text") or raw.get("content") or ""
        if not text.strip():
            self._log(record_id, AuditAction.FIELD_DEFAULTED, field="text",
                       reason="Record body was empty; kept as empty string so it still surfaces in search results as 'no content'.")

        candidate = CanonicalMediaRecord(
            record_id=record_id,
            patient_mrn=mrn,
            kind=kind,
            title=str(title),
            record_date=record_dt,
            text=text,
            source_system=source_system,
        )

        return self._resolve_media_record_identity(record_id, candidate)

    def _resolve_media_record_identity(
        self, record_id: str, candidate: CanonicalMediaRecord
    ) -> Optional[CanonicalMediaRecord]:
        """
        Handles the "duplicate records" edge case for documents/diagnostics,
        mirroring `_resolve_patient_identity` for patients: if the same
        `record_id` is seen twice (e.g. a re-exported batch resending the
        same document), keep exactly one canonical record rather than
        letting duplicates flow through to FHIR mapping and the search
        index, both of which require unique ids and will error (or worse,
        silently overwrite) on a genuine duplicate.
        """
        existing = self._media_records_by_id.get(record_id)
        if existing is None:
            self._media_records_by_id[record_id] = candidate
            return candidate

        content_matches = (
            existing.patient_mrn == candidate.patient_mrn
            and existing.kind == candidate.kind
            and existing.title == candidate.title
            and existing.record_date == candidate.record_date
            and existing.text == candidate.text
        )

        if content_matches:
            # Exact duplicate (e.g. the same document re-sent in a batch
            # re-export) -- nothing new to capture, just log and keep the
            # first-seen copy.
            self._log(
                record_id, AuditAction.DUPLICATE_MERGED,
                reason=f"Document/diagnostic record_id {record_id} was submitted more than once "
                       "with identical content; kept a single copy.",
            )
            return None

        # Same record_id, but different content -- most likely the same id
        # accidentally reused for a different document (a transcription or
        # export error) rather than a legitimate update, since this
        # pipeline has no versioning/supersedes model. Keep the first-seen
        # version and flag the conflict rather than silently overwriting it,
        # consistent with how conflicting patient identifiers are handled.
        self._log(
            record_id, AuditAction.IDENTIFIER_CONFLICT_RESOLVED,
            field="record_id",
            original_value=f"{existing.title} ({existing.record_date})",
            new_value=f"{candidate.title} ({candidate.record_date})",
            reason=(f"record_id {record_id} was reused for what looks like a different document "
                    "(title/date/text differ). Kept the first-seen version; flagged for manual "
                    "review rather than overwriting it."),
        )
        self.dropped_record_ids.append(record_id)
        return None


def clean_batch(
    patients_raw: list[dict[str, Any]],
    documents_raw: list[dict[str, Any]],
    source_system: str = "unknown",
) -> CleaningResult:
    """
    Entry point used by the ingestion pipeline: clean a full batch of raw
    patient + document dicts (from one or more source files) and return
    the canonical records plus the full audit trail.
    """
    cleaner = Cleaner()

    patients: list[CanonicalPatient] = []
    for raw in patients_raw:
        cleaned = cleaner.clean_patient(raw, source_system=source_system)
        if cleaned is not None:
            patients.append(cleaned)

    media_records: list[CanonicalMediaRecord] = []
    for raw in documents_raw:
        cleaned = cleaner.clean_media_record(raw, source_system=source_system)
        if cleaned is not None:
            media_records.append(cleaned)

    # De-duplicate the final patient list by MRN (the resolver above may
    # have updated `_patients_by_mrn` after `patients` already captured an
    # older version of a merged record).
    final_patients = list(cleaner._patients_by_mrn.values())

    return CleaningResult(
        patients=final_patients,
        media_records=media_records,
        audit_log=cleaner.audit_log,
        dropped_record_ids=cleaner.dropped_record_ids,
    )
