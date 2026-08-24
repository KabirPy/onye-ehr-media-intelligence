"""
Covers the four data-quality edge cases the assessment explicitly calls
out: missing fields, inconsistent date formats, duplicate records, and
conflicting patient identifiers.
"""
from __future__ import annotations

from app.ingestion.cleaners import clean_batch, normalize_date, normalize_gender, normalize_mrn
from app.models.canonical import AuditAction, Gender


# --------------------------------------------------------------------- #
# normalize_* unit tests
# --------------------------------------------------------------------- #

def test_normalize_mrn_handles_prefixes_and_case():
    assert normalize_mrn("MRN-000123") == "000123"
    assert normalize_mrn("mrn000123") == "000123"
    assert normalize_mrn("  000123 ") == "000123"
    assert normalize_mrn(None) is None
    assert normalize_mrn("") is None


def test_normalize_gender_maps_common_variants():
    assert normalize_gender("F") == Gender.FEMALE
    assert normalize_gender("Female") == Gender.FEMALE
    assert normalize_gender("M") == Gender.MALE
    assert normalize_gender(None) == Gender.UNKNOWN
    assert normalize_gender("nonbinary-code-xyz") == Gender.UNKNOWN


def test_normalize_date_parses_multiple_formats():
    assert normalize_date("2026-01-15").date().isoformat() == "2026-01-15"
    assert normalize_date("01/20/2026").date().isoformat() == "2026-01-20"
    assert normalize_date("March 3, 1975").date().isoformat() == "1975-03-03"
    assert normalize_date("") is None
    assert normalize_date(None) is None
    assert normalize_date("not a date at all !!") is None


# --------------------------------------------------------------------- #
# Edge case 1: missing fields
# --------------------------------------------------------------------- #

def test_missing_patient_name_fields_are_defaulted_and_logged():
    result = clean_batch(
        patients_raw=[{"mrn": "000456", "first_name": "", "last_name": "Nguyen", "sex": "U"}],
        documents_raw=[],
    )
    assert len(result.patients) == 1
    patient = result.patients[0]
    assert patient.first_name == "Unknown"
    assert patient.last_name == "Nguyen"

    defaulted_actions = [e for e in result.audit_log if e.action == AuditAction.FIELD_DEFAULTED]
    assert any(e.field == "first_name" for e in defaulted_actions)


def test_media_record_with_no_mrn_is_dropped():
    result = clean_batch(
        patients_raw=[],
        documents_raw=[{"doc_id": "d4", "type": "Discharge Summary", "date": "2026-02-01", "text": "orphan"}],
    )
    assert result.media_records == []
    assert "d4" in result.dropped_record_ids
    assert any(e.action == AuditAction.RECORD_DROPPED for e in result.audit_log)


# --------------------------------------------------------------------- #
# Edge case 2: inconsistent date formats
# --------------------------------------------------------------------- #

def test_inconsistent_document_date_formats_are_normalized():
    result = clean_batch(
        patients_raw=[{"mrn": "000123", "first_name": "Jane", "last_name": "Doe"}],
        documents_raw=[
            {"doc_id": "d1", "mrn": "000123", "type": "Note", "date": "01/20/2026", "text": "a"},
            {"doc_id": "d2", "mrn": "000123", "type": "Note", "date": "2026.02.10", "text": "b"},
            {"doc_id": "d3", "mrn": "000123", "type": "Note", "date": "not-a-real-date", "text": "c"},
        ],
    )
    by_id = {r.record_id: r for r in result.media_records}
    assert by_id["d1"].record_date.date().isoformat() == "2026-01-20"
    assert by_id["d2"].record_date.date().isoformat() == "2026-02-10"
    assert by_id["d3"].record_date is None  # unparseable -> null, not guessed


# --------------------------------------------------------------------- #
# Edge case 3: duplicate records
# --------------------------------------------------------------------- #

def test_duplicate_patient_records_are_merged_not_duplicated():
    result = clean_batch(
        patients_raw=[
            {"patient_id": "MRN-000123", "first_name": "Jane", "last_name": "Doe",
             "dob": "1985-06-12", "sex": "F"},
            {"mrn": "mrn000123", "first": "Jane", "last": "Doe",
             "dob": "06/12/1985", "gender": "Female"},
        ],
        documents_raw=[],
    )
    # Same person, two different raw formats of the same MRN -> exactly one canonical patient
    assert len(result.patients) == 1
    assert result.patients[0].mrn == "000123"
    assert any(e.action == AuditAction.DUPLICATE_MERGED for e in result.audit_log)


# --------------------------------------------------------------------- #
# Edge case 4: conflicting patient identifiers
# --------------------------------------------------------------------- #

def test_conflicting_identity_on_same_mrn_is_flagged_not_merged():
    result = clean_batch(
        patients_raw=[
            {"patient_id": "MRN-000123", "first_name": "Jane", "last_name": "Doe",
             "dob": "1985-06-12", "sex": "F"},
            {"mrn": "MRN-000123", "first_name": "John", "last_name": "Smith",
             "dob": "1990-01-01", "gender": "M"},
        ],
        documents_raw=[],
    )
    # The conflicting second identity must NOT silently overwrite the first.
    assert len(result.patients) == 1
    assert result.patients[0].first_name == "Jane"
    assert result.patients[0].last_name == "Doe"
    assert any(e.action == AuditAction.IDENTIFIER_CONFLICT_RESOLVED for e in result.audit_log)
