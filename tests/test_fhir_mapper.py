from __future__ import annotations

from datetime import date, datetime

from app.fhir.builder import build_bundles_for_patients, build_patient_bundle
from app.fhir.validator import validate_bundle, validate_bundles
from app.models.canonical import CanonicalMediaRecord, CanonicalPatient, Gender, ResourceKind


def _sample_patient() -> CanonicalPatient:
    return CanonicalPatient(
        mrn="000123", first_name="Jane", last_name="Doe",
        date_of_birth=date(1985, 6, 12), gender=Gender.FEMALE,
    )


def _sample_records() -> list[CanonicalMediaRecord]:
    return [
        CanonicalMediaRecord(
            record_id="d1", patient_mrn="000123", kind=ResourceKind.DOCUMENT,
            title="Discharge Summary", record_date=datetime(2026, 1, 15),
            text="Patient discharged in stable condition.",
        ),
        CanonicalMediaRecord(
            record_id="d2", patient_mrn="000123", kind=ResourceKind.DIAGNOSTIC,
            title="Lab Result", record_date=datetime(2026, 1, 20),
            text="Troponin elevated at 0.8 ng/mL.",
        ),
    ]


def test_build_patient_bundle_has_correct_resource_types_and_references():
    bundle = build_patient_bundle(_sample_patient(), _sample_records())

    resource_types = [e.resource.resource_type for e in bundle.entry]
    assert resource_types == ["Patient", "DocumentReference", "DiagnosticReport"]

    patient_id = bundle.entry[0].resource.id
    for entry in bundle.entry[1:]:
        assert entry.resource.subject.reference == f"Patient/{patient_id}"


def test_build_patient_bundle_with_no_records_still_valid():
    bundle = build_patient_bundle(_sample_patient(), [])
    assert len(bundle.entry) == 1
    assert bundle.entry[0].resource.resource_type == "Patient"


def test_valid_bundle_passes_validation():
    bundle = build_patient_bundle(_sample_patient(), _sample_records())
    issues = validate_bundle("000123", bundle)
    assert issues == []


def test_validate_bundles_reports_summary_counts():
    patients = [_sample_patient()]
    bundles = build_bundles_for_patients(patients, _sample_records())
    report = validate_bundles(bundles)
    assert report.total_bundles == 1
    assert report.valid_bundles == 1
    assert report.is_all_valid
    as_dict = report.as_dict()
    assert as_dict["invalid_bundles"] == 0
