#!/usr/bin/env python3
"""
Synthetic messy-data generator for the EHR Media Intelligence Platform.

Why this exists: real patient data (PHI) obviously wasn't provided for
this assessment, and waiting on a recruiter for sample data isn't
something a take-home should require. This script generates realistic,
100% synthetic patient + document records across both required input
formats (JSON EHR export, CSV scanned notes), deliberately seeding the
exact data-quality problems the cleaning pipeline (`app/ingestion/cleaners.py`)
needs to handle: missing fields, inconsistent date formats, duplicate
records, conflicting patient identifiers, varied MRN formats, trailing
whitespace, and unstructured narrative text.

Usage:
    python scripts/generate_mock_data.py
    python scripts/generate_mock_data.py --num-patients 25 --seed 7

Uses Faker for realistic names if it's installed; falls back to a small
built-in name pool otherwise, so this runs with zero extra dependencies
if needed.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

try:
    from faker import Faker

    _HAS_FAKER = True
except ImportError:
    _HAS_FAKER = False

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_JSON = REPO_ROOT / "sample_data" / "ehr_export.json"
OUTPUT_CSV = REPO_ROOT / "sample_data" / "scanned_notes.csv"

_FALLBACK_FIRST_NAMES = [
    "Jane", "John", "Maria", "Wei", "Amara", "Diego", "Fatima", "Liam",
    "Priya", "Noah", "Aisha", "Lucas", "Sofia", "Kenji", "Olivia", "Omar",
    "Grace", "Mateo", "Chidi", "Ingrid",
]
_FALLBACK_LAST_NAMES = [
    "Doe", "Smith", "Garcia", "Chen", "Okafor", "Alvarez", "Khan", "Murphy",
    "Patel", "Novak", "Hassan", "Silva", "Nguyen", "Tanaka", "Brown",
    "Ibrahim", "Kelly", "Rossi", "Adeyemi", "Larsen",
]

_NARRATIVE_TEMPLATES = [
    "Patient presented to clinic reporting {complaint} over the past {duration}. "
    "Vitals stable on exam. {finding}. Plan: {plan}.",
    "Follow-up visit for {complaint}. Patient reports {progress} since last visit. "
    "{finding}. {plan}.",
    "Scanned note (handwritten, transcribed): pt c/o {complaint} x{duration}. "
    "{finding} noted on exam.   {plan}   ",  # trailing/irregular whitespace, intentional
]
_COMPLAINTS = [
    "intermittent chest pain", "shortness of breath on exertion", "persistent headache",
    "lower back pain", "fatigue and dizziness", "abdominal discomfort", "joint stiffness",
]
_DURATIONS = ["2 days", "1 week", "3 weeks", "several months", "a few hours"]
_FINDINGS = [
    "EKG unremarkable", "Labs within normal limits", "Mild tenderness on palpation",
    "No acute distress observed", "Troponin mildly elevated, flagged for follow-up",
    "Chest X-ray shows no acute findings", "Fasting glucose elevated, possible early diabetes indicator",
]
_PROGRESS = ["improvement", "no significant change", "worsening symptoms", "full resolution"]
_PLANS = [
    "Discharged with follow-up scheduled", "Referred to specialist for further evaluation",
    "Continue current medication, recheck in 2 weeks", "Ordered additional labs",
]

_DOC_TYPES_DOCUMENT = ["Discharge Summary", "Imaging Note", "Progress Note", "Scanned Note"]
_DOC_TYPES_DIAGNOSTIC = ["Lab Result", "Diagnostic Result"]

# Deliberately inconsistent date formats -- the whole point of this generator.
_DATE_FORMATS = [
    "%Y-%m-%d",       # 2026-03-12
    "%m/%d/%Y",        # 03/12/2026
    "%m/%d/%y",        # 03/12/26
    "%B %d, %Y",       # March 12, 2026
    "%Y.%m.%d",        # 2026.03.12
    "%d-%m-%Y",        # 12-03-2026 (day-first, genuinely ambiguous vs MM/DD)
]


def _rand_date_str(rng: random.Random, year_range=(2024, 2026)) -> str:
    from datetime import date, timedelta

    start = date(year_range[0], 1, 1)
    days = rng.randint(0, 365 * (year_range[1] - year_range[0] + 1) - 1)
    d = start + timedelta(days=days)
    fmt = rng.choice(_DATE_FORMATS)
    return d.strftime(fmt)


def _mrn_variant(rng: random.Random, numeric_id: str) -> str:
    """Return one of several equally-valid-looking MRN formats for the same
    underlying numeric id, so the generator exercises MRN normalization."""
    variants = [
        f"MRN-{numeric_id}",
        f"mrn{numeric_id}",
        f"MRN{numeric_id}",
        numeric_id,
        f"  {numeric_id} ",  # trailing/leading whitespace
    ]
    return rng.choice(variants)


def _narrative(rng: random.Random) -> str:
    template = rng.choice(_NARRATIVE_TEMPLATES)
    return template.format(
        complaint=rng.choice(_COMPLAINTS),
        duration=rng.choice(_DURATIONS),
        finding=rng.choice(_FINDINGS),
        progress=rng.choice(_PROGRESS),
        plan=rng.choice(_PLANS),
    )


class NameProvider:
    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self._faker = Faker() if _HAS_FAKER else None
        if self._faker is not None:
            Faker.seed(rng.randint(0, 2**31))

    def name(self) -> tuple[str, str]:
        if self._faker is not None:
            return self._faker.first_name(), self._faker.last_name()
        return self.rng.choice(_FALLBACK_FIRST_NAMES), self.rng.choice(_FALLBACK_LAST_NAMES)


def generate(num_patients: int, seed: int) -> tuple[list[dict], list[dict], list[dict]]:
    """Returns (patients_raw, json_documents_raw, csv_rows). Guarantees the
    required edge cases exist (not left to chance), then fills up to
    `num_patients` with additional "mostly clean" synthetic patients."""
    rng = random.Random(seed)
    names = NameProvider(rng)

    patients: list[dict] = []
    json_docs: list[dict] = []
    csv_rows: list[dict] = []
    next_numeric_id = 100

    def new_id() -> str:
        nonlocal next_numeric_id
        next_numeric_id += 1
        return f"{next_numeric_id:06d}"

    # --- Guaranteed edge case 1: duplicate patient record, same identity,
    # different MRN formats + different date formats for DOB. ---
    dup_id = new_id()
    first, last = names.name()
    dob_date_str_a = _rand_date_str(rng)
    patients.append({"patient_id": _mrn_variant(rng, dup_id), "first_name": first,
                      "last_name": last, "dob": "1985-06-12", "sex": "F"})
    patients.append({"mrn": _mrn_variant(rng, dup_id), "first": first, "last": last,
                      "dob": "06/12/1985", "gender": "Female"})

    # --- Guaranteed edge case 2: conflicting identifiers on the same MRN
    # (MRN recycling / transcription error -- two different-looking patients). ---
    conflict_id = new_id()
    f1, l1 = names.name()
    f2, l2 = names.name()
    patients.append({"patient_id": _mrn_variant(rng, conflict_id), "first_name": f1,
                      "last_name": l1, "dob": "1990-01-01", "gender": "M"})
    patients.append({"mrn": _mrn_variant(rng, conflict_id), "first_name": f2,
                      "last_name": l2, "dob": "1978-11-23", "gender": "F"})

    # --- Guaranteed edge case 3: missing DOB and missing gender. ---
    missing_id = new_id()
    f3, l3 = names.name()
    patients.append({"mrn": _mrn_variant(rng, missing_id), "first_name": f3, "last_name": l3})

    # --- Guaranteed edge case 4: missing first name entirely. ---
    missing_name_id = new_id()
    _, l4 = names.name()
    patients.append({"mrn": _mrn_variant(rng, missing_name_id), "first_name": "",
                      "last_name": l4, "sex": "U"})

    guaranteed_ids = [dup_id, conflict_id, missing_id, missing_name_id]

    # --- Fill up to num_patients with additional synthetic patients. ---
    remaining = max(0, num_patients - len(guaranteed_ids))
    extra_ids = []
    for _ in range(remaining):
        pid = new_id()
        extra_ids.append(pid)
        fn, ln = names.name()
        dob_str = _rand_date_str(rng, year_range=(1950, 2005))
        gender_code = rng.choice(["M", "F", "Male", "Female", "U", "male", "female", ""])
        patients.append({
            "patient_id": _mrn_variant(rng, pid),
            "first_name": fn,
            "last_name": ln,
            "dob": dob_str,
            "gender": gender_code,
        })

    all_ids_for_docs = guaranteed_ids + extra_ids

    # --- Guaranteed edge case 5: an orphan document with no patient link at all. ---
    json_docs.append({
        "doc_id": "orphan-001",
        "type": "Discharge Summary",
        "date": _rand_date_str(rng),
        "text": "Orphan record with no patient identifier attached -- should be dropped "
                "by the cleaning pipeline.",
    })

    # --- Documents for every patient (JSON docs + CSV scanned notes, mixed). ---
    doc_counter = 0
    for pid in all_ids_for_docs:
        n_docs = rng.randint(1, 3)
        for _ in range(n_docs):
            doc_counter += 1
            is_diagnostic = rng.random() < 0.4
            doc_type = rng.choice(_DOC_TYPES_DIAGNOSTIC if is_diagnostic else _DOC_TYPES_DOCUMENT)
            date_str = _rand_date_str(rng)
            text = _narrative(rng)

            # Randomly seed an unparseable date on some records, and leave
            # some records with a blank date entirely -- both are realistic
            # "inconsistent date format" failure modes, distinct from just
            # having *a* format dateutil can parse.
            roll = rng.random()
            if roll < 0.08:
                date_str = "N/A"
            elif roll < 0.12:
                date_str = ""

            target_is_csv = rng.random() < 0.4  # ~40% of docs go out as CSV scanned notes
            if target_is_csv:
                csv_rows.append({
                    "mrn": _mrn_variant(rng, pid),
                    "note_type": doc_type,
                    "note_date": date_str,
                    "note_text": text,
                })
            else:
                json_docs.append({
                    "doc_id": f"d{doc_counter:04d}",
                    "mrn" if rng.random() < 0.5 else "patient_id": _mrn_variant(rng, pid),
                    "type": doc_type,
                    "date": date_str,
                    "text": text,
                })

    # --- Guaranteed edge case 6: an exact duplicate document (same doc_id
    # re-sent, e.g. a re-exported batch) -- content-identical, not just a
    # near-duplicate patient. ---
    if json_docs:
        json_docs.append(dict(json_docs[-1]))

    return patients, json_docs, csv_rows


def write_outputs(patients: list[dict], json_docs: list[dict], csv_rows: list[dict]) -> None:
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "_note": "100% synthetic data, generated by scripts/generate_mock_data.py. "
                 "No real patient information.",
        "patients": patients,
        "documents": json_docs,
    }
    OUTPUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    fieldnames = ["mrn", "note_type", "note_date", "note_text"]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in csv_rows:
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--num-patients", type=int, default=15,
                         help="Total number of patients to generate (default: 15).")
    parser.add_argument("--seed", type=int, default=42,
                         help="Random seed, for reproducible output (default: 42).")
    args = parser.parse_args()

    patients, json_docs, csv_rows = generate(args.num_patients, args.seed)
    write_outputs(patients, json_docs, csv_rows)

    print(f"Wrote {len(patients)} patient records + {len(json_docs)} JSON documents to {OUTPUT_JSON}")
    print(f"Wrote {len(csv_rows)} CSV scanned-note rows to {OUTPUT_CSV}")
    print("Faker used for names:" , _HAS_FAKER)


if __name__ == "__main__":
    main()
