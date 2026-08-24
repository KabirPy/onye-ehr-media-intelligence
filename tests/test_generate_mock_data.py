"""
Tests for scripts/generate_mock_data.py -- confirms the generator always
seeds the required edge cases (not left to chance) and produces output
that's actually parseable by the ingestion loaders' expected shapes.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from generate_mock_data import generate  # noqa: E402


def test_generate_is_deterministic_given_a_seed():
    p1, d1, c1 = generate(num_patients=10, seed=123)
    p2, d2, c2 = generate(num_patients=10, seed=123)
    assert p1 == p2
    assert d1 == d2
    assert c1 == c2


def test_generate_produces_requested_patient_count_or_more():
    # Guaranteed edge-case patients are always included on top of the
    # requested count, so len(patients) >= num_patients.
    patients, _, _ = generate(num_patients=10, seed=1)
    assert len(patients) >= 10


def test_generate_seeds_duplicate_patient_with_matching_identity():
    patients, _, _ = generate(num_patients=10, seed=1)
    # First two patient records are the guaranteed duplicate-identity case.
    p_a, p_b = patients[0], patients[1]
    name_a = (p_a.get("first_name") or p_a.get("first"), p_a.get("last_name") or p_a.get("last"))
    name_b = (p_b.get("first_name") or p_b.get("first"), p_b.get("last_name") or p_b.get("last"))
    assert name_a == name_b  # same identity, different raw dict shapes


def test_generate_seeds_conflicting_identity_on_same_mrn():
    patients, _, _ = generate(num_patients=10, seed=1)
    # 3rd and 4th patient records are the guaranteed MRN-conflict case.
    p_c, p_d = patients[2], patients[3]
    name_c = (p_c.get("first_name") or p_c.get("first"), p_c.get("last_name") or p_c.get("last"))
    name_d = (p_d.get("first_name") or p_d.get("first"), p_d.get("last_name") or p_d.get("last"))
    assert name_c != name_d  # different identities sharing an MRN


def test_generate_seeds_missing_fields():
    patients, _, _ = generate(num_patients=10, seed=1)
    # 5th record: missing DOB and gender entirely.
    p_missing_demo = patients[4]
    assert "dob" not in p_missing_demo and "gender" not in p_missing_demo and "sex" not in p_missing_demo
    # 6th record: missing first name.
    p_missing_name = patients[5]
    assert p_missing_name["first_name"] == ""


def test_generate_includes_an_orphan_document_with_no_patient_link():
    _, json_docs, _ = generate(num_patients=10, seed=1)
    orphan = next((d for d in json_docs if d.get("doc_id") == "orphan-001"), None)
    assert orphan is not None
    assert "mrn" not in orphan and "patient_id" not in orphan and "patient_mrn" not in orphan


def test_generate_includes_an_exact_duplicate_document():
    _, json_docs, _ = generate(num_patients=10, seed=1)
    assert json_docs[-1] == json_docs[-2]


def test_generate_produces_multiple_distinct_date_formats():
    _, json_docs, csv_rows = generate(num_patients=15, seed=1)
    all_dates = [d.get("date", "") for d in json_docs] + [r.get("note_date", "") for r in csv_rows]
    # A healthy variety of *shapes* -- not asserting exact formats, since
    # that's randomized, just that this isn't accidentally uniform.
    distinct_lengths = {len(d) for d in all_dates if d}
    assert len(distinct_lengths) > 1


def test_csv_rows_have_expected_columns():
    _, _, csv_rows = generate(num_patients=10, seed=1)
    assert csv_rows  # non-empty
    for row in csv_rows:
        assert set(row.keys()) == {"mrn", "note_type", "note_date", "note_text"}
