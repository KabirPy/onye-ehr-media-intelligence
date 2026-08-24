"""
FastAPI application for the EHR Media Intelligence Platform.

Endpoints:
  POST /ingest                    -> run the full pipeline on submitted raw records
  GET  /patients                  -> list ingested patients
  GET  /patients/{mrn}/bundle     -> FHIR Bundle (JSON) for a patient
  GET  /patients/{mrn}/summary    -> AI clinical summary (cached or freshly generated)
  POST /search                    -> semantic search (Task 4)
  GET  /validation-report         -> most recent FHIR validation report
  GET  /health                    -> liveness check
"""
from __future__ import annotations

import time

from datetime import date

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app.llm.summarizer import Summarizer
from app.models.canonical import ResourceKind
from app.pipeline import run_pipeline_on_records
from app.schemas import (
    ClinicalSummaryResponse,
    IngestRequest,
    IngestResponse,
    PatientSummary,
    SearchRequest,
    SearchResponse,
    SearchResultResponse,
)
from app.search.service import SearchService
from app.storage.db import get_db

app = FastAPI(
    title="Onye EHR Media Intelligence Platform",
    description="Ingest, normalize to FHIR R4, summarize with AI, and semantically search patient media records.",
    version="0.1.0",
)

# Wide-open CORS for local/demo use. In a real deployment this would be
# locked to the actual frontend origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_search_service = SearchService()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/ingest", response_model=IngestResponse)
def ingest(payload: IngestRequest) -> IngestResponse:
    if not payload.patients and not payload.documents:
        raise HTTPException(status_code=400, detail="Provide at least one patient or document record.")

    result = run_pipeline_on_records(
        payload.patients,
        payload.documents,
        source_system=payload.source_system,
        search_service=_search_service,
        generate_summaries=payload.generate_summaries,
    )
    return IngestResponse(**result.as_dict())


@app.get("/patients", response_model=list[PatientSummary])
def list_patients() -> list[PatientSummary]:
    db = get_db()
    patients = []
    for mrn in db.list_bundle_mrns():
        bundle = db.get_bundle(mrn) or {}
        patient_resource = next(
            (e["resource"] for e in bundle.get("entry", []) if e["resource"].get("resourceType") == "Patient"),
            None,
        )
        name = mrn
        dob = None
        if patient_resource:
            names = patient_resource.get("name") or []
            if names:
                given = " ".join(names[0].get("given", []))
                family = names[0].get("family", "")
                name = f"{given} {family}".strip() or mrn
            dob = patient_resource.get("birthDate")
        patients.append(PatientSummary(mrn=mrn, name=name, date_of_birth=dob))
    return patients


@app.get("/patients/{mrn}/bundle")
def get_patient_bundle(mrn: str) -> dict:
    db = get_db()
    bundle = db.get_bundle(mrn)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"No FHIR bundle found for MRN {mrn}.")
    return bundle


@app.get("/patients/{mrn}/summary", response_model=ClinicalSummaryResponse)
def get_patient_summary(mrn: str, refresh: bool = False) -> ClinicalSummaryResponse:
    db = get_db()
    bundle = db.get_bundle(mrn)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"No patient found for MRN {mrn}.")

    from app.models.canonical import CanonicalMediaRecord, CanonicalPatient, Gender
    import base64

    patient_resource = next(
        (e["resource"] for e in bundle.get("entry", []) if e["resource"].get("resourceType") == "Patient"),
        None,
    )
    if patient_resource is None:
        raise HTTPException(status_code=404, detail=f"Bundle for MRN {mrn} has no Patient resource.")

    names = patient_resource.get("name") or [{}]
    first_name = " ".join(names[0].get("given", [])) or "Unknown"
    last_name = names[0].get("family", "Unknown")
    dob = patient_resource.get("birthDate")

    patient = CanonicalPatient(
        mrn=mrn, first_name=first_name, last_name=last_name,
        date_of_birth=dob, gender=Gender(patient_resource.get("gender", "unknown")),
    )

    records: list[CanonicalMediaRecord] = []
    for entry in bundle.get("entry", []):
        resource = entry["resource"]
        rtype = resource.get("resourceType")
        if rtype == "DocumentReference":
            content = (resource.get("content") or [{}])[0].get("attachment", {})
            text = base64.b64decode(content.get("data", "")).decode("utf-8", errors="replace")
            records.append(CanonicalMediaRecord(
                record_id=resource["id"], patient_mrn=mrn, kind=ResourceKind.DOCUMENT,
                title=(resource.get("type") or {}).get("text", "Document"),
                record_date=resource.get("date"), text=text,
            ))
        elif rtype == "DiagnosticReport":
            records.append(CanonicalMediaRecord(
                record_id=resource["id"], patient_mrn=mrn, kind=ResourceKind.DIAGNOSTIC,
                title=(resource.get("code") or {}).get("text", "Diagnostic Report"),
                record_date=resource.get("effectiveDateTime"), text=resource.get("conclusion", ""),
            ))

    summarizer = Summarizer(db=db)
    summary = summarizer.summarize_patient(patient, records, force_refresh=refresh)
    return ClinicalSummaryResponse(**summary.model_dump(mode="json"))


@app.post("/search", response_model=SearchResponse)
def search(
    payload: SearchRequest,
    resource_type: str | None = Query(
        default=None, description="Filter by FHIR resource type: document | diagnostic | summary"
    ),
    start_date: date | None = Query(default=None, description="Only include records on/after this date"),
    end_date: date | None = Query(default=None, description="Only include records on/before this date"),
) -> SearchResponse:
    """
    Free-text `query` (and optionally `top_k`) is submitted in the JSON
    body; `resource_type` / `start_date` / `end_date` are accepted as URL
    query parameters (e.g. `POST /search?resource_type=diagnostic&start_date=2026-01-01`)
    per the assessment brief. The same fields are also accepted in the
    request body as a convenience for JSON-only clients -- if both are
    given, the explicit query parameter wins.
    """
    start = time.perf_counter()
    results = _search_service.search(
        query=payload.query,
        top_k=payload.top_k,
        resource_type=resource_type or payload.resource_type,
        start_date=start_date or payload.start_date,
        end_date=end_date or payload.end_date,
    )
    took_ms = (time.perf_counter() - start) * 1000
    return SearchResponse(
        query=payload.query,
        took_ms=round(took_ms, 2),
        results=[SearchResultResponse(**r.as_dict()) for r in results],
    )


@app.get("/validation-report")
def get_validation_report() -> dict:
    db = get_db()
    report = db.get_latest_validation_report()
    if report is None:
        raise HTTPException(status_code=404, detail="No pipeline run has been executed yet.")
    return report
