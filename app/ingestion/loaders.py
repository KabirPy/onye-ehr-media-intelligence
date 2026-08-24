"""
Format-specific loaders. Each loader's only job is to turn a raw file into
plain Python dicts -- no cleaning or validation happens here. That keeps
format parsing (I/O concerns) separate from data-quality logic, which lives
entirely in `cleaners.py` and is unit-testable without touching disk.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def load_json_export(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """
    Load a simulated EHR JSON export.

    Expected (loose) shape:
        {
          "patients": [ {...}, ... ],
          "documents": [ {...}, ... ]
        }
    Missing top-level keys default to an empty list rather than raising,
    since a real export might omit a section entirely.
    """
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    return {
        "patients": raw.get("patients", []) or [],
        "documents": raw.get("documents", []) or [],
    }


def load_csv_notes(path: str | Path) -> list[dict[str, Any]]:
    """
    Load scanned notes / lab results delivered as CSV. Also handles
    plain-text files that use a delimiter csv.Sniffer can detect (tab,
    pipe, semicolon), which is common for exports scraped from scanners.
    """
    with open(path, "r", encoding="utf-8", newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t|;")
        except csv.Error:
            dialect = csv.excel  # fall back to plain comma-CSV
        reader = csv.DictReader(fh, dialect=dialect)
        rows = [dict(row) for row in reader]
    return rows


def load_any(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Dispatch by extension. Returns the same {'patients', 'documents'} shape
    for JSON; for CSV/text, everything lands under 'documents' since scanned
    notes describe media records, referencing a patient by MRN/name column.
    """
    p = Path(path)
    if p.suffix.lower() == ".json":
        return load_json_export(p)
    if p.suffix.lower() in {".csv", ".txt", ".tsv"}:
        return {"patients": [], "documents": load_csv_notes(p)}
    raise ValueError(f"Unsupported input format: {p.suffix}")
