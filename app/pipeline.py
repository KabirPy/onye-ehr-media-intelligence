"""
End-to-end pipeline orchestrator, used by both the CLI entry point
(`scripts/run_pipeline.py`) and the FastAPI `/ingest` endpoint. Keeping
this logic out of `main.py` means it can be exercised in tests without
spinning up an HTTP server.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.fhir.builder import build_bundles_for_patients, fhir_json
from app.fhir.validator import validate_bundles
from app.ingestion.cleaners import clean_batch
from app.ingestion.loaders import load_any
from app.llm.summarizer import Summarizer
from app.models.canonical import CleaningResult
from app.search.service import SearchService
from app.storage.db import Database, get_db

logger = logging.getLogger("ehr_platform.pipeline")


class PipelineResult:
    def __init__(self) -> None:
        self.cleaning: CleaningResult | None = None
        self.validation_report: dict[str, Any] | None = None
        self.summaries: dict[str, Any] = {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "patients_ingested": len(self.cleaning.patients) if self.cleaning else 0,
            "media_records_ingested": len(self.cleaning.media_records) if self.cleaning else 0,
            "dropped_records": self.cleaning.dropped_record_ids if self.cleaning else [],
            "audit_log_entries": len(self.cleaning.audit_log) if self.cleaning else 0,
            "validation_report": self.validation_report,
            "summaries_generated": len(self.summaries),
        }


def run_pipeline(
    input_paths: list[str | Path],
    db: Database | None = None,
    search_service: SearchService | None = None,
    generate_summaries: bool = True,
) -> PipelineResult:
    """Load one or more files from disk, then delegate to
    `run_pipeline_on_records`. Used by the CLI entry point."""
    all_patients_raw: list[dict] = []
    all_documents_raw: list[dict] = []
    for path in input_paths:
        loaded = load_any(path)
        all_patients_raw.extend(loaded["patients"])
        all_documents_raw.extend(loaded["documents"])
        logger.info("Loaded %s: %d patients, %d documents",
                    path, len(loaded["patients"]), len(loaded["documents"]))

    return run_pipeline_on_records(
        all_patients_raw, all_documents_raw,
        source_system="epic_export", db=db, search_service=search_service,
        generate_summaries=generate_summaries,
    )


def run_pipeline_on_records(
    patients_raw: list[dict[str, Any]],
    documents_raw: list[dict[str, Any]],
    source_system: str = "api_upload",
    db: Database | None = None,
    search_service: SearchService | None = None,
    generate_summaries: bool = True,
) -> PipelineResult:
    """
    Core pipeline, operating on already-loaded raw record dicts: clean ->
    FHIR map -> validate -> persist -> (optionally) summarize -> index.
    This is the function both the CLI (via `run_pipeline`) and the
    `POST /ingest` API route ultimately call.
    """
    db = db or get_db()
    search_service = search_service or SearchService()
    result = PipelineResult()

    cleaning = clean_batch(patients_raw, documents_raw, source_system=source_system)
    result.cleaning = cleaning
    logger.info("Cleaned batch: %d patients, %d media records, %d audit entries, %d dropped",
                len(cleaning.patients), len(cleaning.media_records),
                len(cleaning.audit_log), len(cleaning.dropped_record_ids))

    bundles = build_bundles_for_patients(cleaning.patients, cleaning.media_records)

    report = validate_bundles(bundles)
    result.validation_report = report.as_dict()
    db.save_validation_report(json.dumps(report.as_dict()))
    if not report.is_all_valid:
        logger.warning("FHIR validation found %d issue(s) across %d bundle(s)",
                        len(report.issues), report.total_bundles)

    for mrn, bundle in bundles.items():
        db.upsert_bundle(mrn, fhir_json(bundle))

    records_by_mrn: dict[str, list] = {}
    for r in cleaning.media_records:
        records_by_mrn.setdefault(r.patient_mrn, []).append(r)

    if generate_summaries:
        summarizer = Summarizer(db=db)
        for patient in cleaning.patients:
            records = records_by_mrn.get(patient.mrn, [])
            summary = summarizer.summarize_patient(patient, records)
            result.summaries[patient.mrn] = summary.model_dump(mode="json")
            search_service.index_patient(patient, records, summary)
    else:
        for patient in cleaning.patients:
            search_service.index_patient(patient, records_by_mrn.get(patient.mrn, []), None)

    return result
