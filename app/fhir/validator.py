"""
Validates FHIR Bundles against the R4 specification and produces a clear,
human-readable report.

Because `fhir.resources` (backed by Pydantic) raises `ValidationError` at
construction time, most invalid resources never make it into a Bundle in
the first place. This module re-validates by round-tripping each bundle
through its JSON representation -- catching anything that construction-time
validation might miss (e.g. a resource mutated after creation) and
producing the "surface validation errors clearly in a report" deliverable
the assessment asks for.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fhir.resources.R4B.bundle import Bundle
from pydantic import ValidationError

from app.fhir.builder import fhir_json


@dataclass
class ValidationIssue:
    patient_mrn: str
    resource_type: str
    resource_id: str | None
    message: str


@dataclass
class ValidationReport:
    total_bundles: int = 0
    valid_bundles: int = 0
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_all_valid(self) -> bool:
        return not self.issues

    def as_dict(self) -> dict:
        return {
            "total_bundles": self.total_bundles,
            "valid_bundles": self.valid_bundles,
            "invalid_bundles": self.total_bundles - self.valid_bundles,
            "issues": [
                {
                    "patient_mrn": i.patient_mrn,
                    "resource_type": i.resource_type,
                    "resource_id": i.resource_id,
                    "message": i.message,
                }
                for i in self.issues
            ],
        }


def _from_json(raw_json: str) -> Bundle:
    if hasattr(Bundle, "model_validate_json"):
        return Bundle.model_validate_json(raw_json)
    return Bundle.parse_raw(raw_json)  # pydantic v1 fallback


def validate_bundle(mrn: str, bundle: Bundle) -> list[ValidationIssue]:
    """Round-trip the bundle through JSON to re-run schema validation, and
    sanity-check that every non-Patient entry actually references a
    subject (a common, easy-to-miss FHIR mapping bug)."""
    issues: list[ValidationIssue] = []

    try:
        raw_json = fhir_json(bundle)
        _from_json(raw_json)
    except ValidationError as exc:
        for err in exc.errors():
            issues.append(
                ValidationIssue(
                    patient_mrn=mrn,
                    resource_type="Bundle",
                    resource_id=bundle.id,
                    message=f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}",
                )
            )
        return issues  # if the bundle itself is malformed, skip entry checks

    for entry in bundle.entry or []:
        resource = entry.resource
        resource_type = resource.resource_type
        if resource_type == "Patient":
            continue
        subject = getattr(resource, "subject", None)
        if subject is None or not getattr(subject, "reference", None):
            issues.append(
                ValidationIssue(
                    patient_mrn=mrn,
                    resource_type=resource_type,
                    resource_id=getattr(resource, "id", None),
                    message="Missing required `subject` reference to a Patient resource.",
                )
            )

    return issues


def validate_bundles(bundles: dict[str, Bundle]) -> ValidationReport:
    report = ValidationReport(total_bundles=len(bundles))
    for mrn, bundle in bundles.items():
        issues = validate_bundle(mrn, bundle)
        if issues:
            report.issues.extend(issues)
        else:
            report.valid_bundles += 1
    return report
