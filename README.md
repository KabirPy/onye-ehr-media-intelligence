# EHR Media Intelligence Platform

Code assessment submission -- AI full-stack intern candidate.

Ingests messy, heterogeneous EHR records, cleans and normalizes them to
**HL7 FHIR R4**, generates AI clinical summaries, and exposes a semantic
search API + clinician-facing frontend so relevant records can be found
in seconds instead of manually reviewed.

> ⚠️ All data in `sample_data/` is 100% synthetic. No real patient data
> is included anywhere in this repository.

## Architecture

```
sample_data/*.json, *.csv          (messy input)
        |
app/ingestion/loaders.py           Task 1: format parsing (JSON, CSV/text)
app/ingestion/cleaners.py          Task 1: cleaning, normalization, audit log
        |  -> CanonicalPatient / CanonicalMediaRecord (Pydantic v2)
app/fhir/builder.py                Task 2: map to FHIR R4 (Patient, DocumentReference,
                                            DiagnosticReport) + Bundle per patient
app/fhir/validator.py              Task 2: validate Bundles, produce a report
        |  -> stored in SQLite (app/storage/db.py)
app/llm/summarizer.py              Task 3: AI clinical summarization (cached)
app/search/                        Task 4: embeddings + vector store + filtered search
        |
app/main.py                        FastAPI: /ingest /search /patients/{mrn}/summary ...
frontend/                          Task 5: search UI, patient detail drawer, filters
```

`app/pipeline.py` wires all of the above into one orchestrator, used by
both the CLI script and the `/ingest` API route.

## Sample data

`sample_data/ehr_export.json` and `sample_data/scanned_notes.csv` are
committed, pre-generated synthetic data (100% synthetic -- no real
patient information), ready to run against immediately.

They were produced by `scripts/generate_mock_data.py`:

```bash
python scripts/generate_mock_data.py --num-patients 15 --seed 42
```

Because real patient data (PHI) is sensitive and wasn't provided, I
built an automated synthetic data generator to simulate heterogeneous,
messy EHR exports across both required input formats (JSON, CSV), rather
than hand-writing a handful of fixture records or waiting on a data
sample. The generator *guarantees* (not just randomly maybe-includes)
every edge case the assessment calls out, so the pipeline's handling of
each is always exercised on a fresh run:

- duplicate patient records (same identity, different MRN/date formats)
- conflicting identifiers (same MRN, two different-looking patients)
- missing fields (blank DOB, blank gender, blank first name)
- inconsistent date formats across `YYYY-MM-DD`, `MM/DD/YYYY`,
  `MM/DD/YY`, `Month DD, YYYY`, `YYYY.MM.DD`, `DD-MM-YYYY`, plus
  outright unparseable (`"N/A"`) and blank dates
- varied MRN formats (`MRN-000123`, `mrn000123`, `MRN000123`, bare
  `000123`, and whitespace-padded variants)
- an orphan document with no patient link at all
- an exact-duplicate document (same `doc_id` re-sent, simulating a
  re-exported batch)
- unstructured clinical narrative text with irregular/trailing whitespace

It's seeded (`--seed`, default 42) for reproducible output, and scales to
any patient count via `--num-patients`. `tests/test_generate_mock_data.py`
asserts the guaranteed edge cases are actually present in the generator's
output, independent of the ingestion pipeline's own tests. Faker is used
for realistic names when installed; the script falls back to a small
built-in name pool otherwise, so it has zero hard dependencies.

## Setup

Requires **Python 3.11+**.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Environment variables

Only needed if you want real AI summaries (otherwise use the mock
provider -- see below). Copy this into a `.env` or export directly:

```bash
export EHR_LLM_PROVIDER=openai        # or "claude"
export OPENAI_API_KEY=sk-...          # if using openai
export ANTHROPIC_API_KEY=sk-ant-...   # if using claude
```

No API key? Set `EHR_USE_MOCK_LLM=1` to run the whole pipeline with a
deterministic offline summarizer (used automatically by the test suite).

## Running the pipeline

Populate the database + search index from the bundled sample data:

```bash
python scripts/run_pipeline.py sample_data/ehr_export.json sample_data/scanned_notes.csv
```

Add `--no-summaries` to skip LLM calls entirely (useful without an API
key -- search and FHIR validation still work fully).

This prints a JSON report: patients ingested, records ingested, dropped
records, audit log size, and the FHIR validation report.

## Running the API

```bash
uvicorn app.main:app --reload --port 8000
```

Interactive API docs: `http://localhost:8000/docs`

Key endpoints:
| Method | Path | Purpose |
|---|---|---|
| POST | `/ingest` | Run the pipeline on submitted raw JSON records |
| POST | `/search` | Semantic search; `resource_type`/`start_date`/`end_date` as query params |
| GET | `/patients` | List ingested patients |
| GET | `/patients/{mrn}/bundle` | Full FHIR Bundle for a patient |
| GET | `/patients/{mrn}/summary` | AI clinical summary (cached or fresh) |
| GET | `/validation-report` | Latest FHIR validation report |

## Running the frontend

The frontend is static (no build step). With the API running on
`localhost:8000`:

```bash
cd frontend
python -m http.server 5500
```

Open `http://localhost:5500`. Search bar, resource-type/date filters,
result cards with relevance scores, and a patient detail drawer showing
the full AI summary + linked FHIR resources.

## Running tests

```bash
pytest
```

Tests use a `MockProvider`/stub LLM and either a fallback embedding
model or an in-memory vector store, so the full suite runs **offline,
with no API keys and no chromadb/sentence-transformers model download
required**. `tests/test_cleaners.py` specifically covers the four
required edge cases: missing fields, inconsistent date formats,
duplicate records, and conflicting patient identifiers.

## Design decisions & tradeoffs

- **Duplicate media records (not just duplicate patients) are deduplicated
  by `record_id`.** This was a real gap found via an actual pipeline run:
  patient-level deduplication was handled from the start, but a document/
  diagnostic record re-sent with the same `doc_id` (e.g. a re-exported
  batch -- exactly what `scripts/generate_mock_data.py` seeds as an edge
  case) flowed through uncaught, producing two `CanonicalMediaRecord`s
  with the same id. That crashed both FHIR resource-id uniqueness
  downstream and chromadb's `upsert()`, which rejects duplicate ids
  within a single batch call even when the content is identical.
  `Cleaner._resolve_media_record_identity()` now mirrors the patient-level
  logic: an exact content match is deduplicated silently (logged as
  `DUPLICATE_MERGED`); a reused id with *different* content is treated as
  a likely id collision, not a legitimate update (this pipeline has no
  document-versioning/supersedes model) -- the first-seen version is kept
  and the conflict is logged (`IDENTIFIER_CONFLICT_RESOLVED`) rather than
  silently overwritten. `tests/test_cleaners.py` covers both cases.
- **`fhir.resources` imports use the explicit `R4B` namespace**
  (`fhir.resources.R4B.patient`, etc.), because 7.x releases of the
  package no longer expose a bare top-level R4 import path -- R4 models
  live under `fhir.resources.R4B` (R4B is a strict superset of R4 for
  every resource type this platform uses: Patient, DocumentReference,
  DiagnosticReport, Bundle). `app/fhir/builder.py` and `app/fhir/validator.py`
  also use a small `fhir_json()` / `model_validate_json()` compatibility
  helper so bundle (de)serialization works whether the installed
  `fhir.resources`/pydantic combination exposes v1-style (`.json()`,
  `.parse_raw()`) or v2-style (`.model_dump_json()`, `.model_validate_json()`)
  methods.
- **Naive datetimes are made timezone-aware before being passed to FHIR
  `instant`/`dateTime` fields** (`DocumentReference.date`,
  `DiagnosticReport.effectiveDateTime`). Both FHIR types require a
  timezone offset whenever a time component is present, but
  `dateutil.parser.parse` returns naive datetimes for source data that
  never specified one -- passing those straight through raised
  `pydantic.v1.error_wrappers.ValidationError: invalid datetime format`
  at Bundle-build time. `app/fhir/builder.py`'s `fhir_datetime()` helper
  assumes UTC for any naive datetime rather than silently guessing a
  different offset; `tests/test_fhir_mapper.py` has a regression test for
  this specifically.
- **`resource_type`, `start_date`, and `end_date` are accepted as URL
  query parameters on `POST /search`** (e.g.
  `POST /search?resource_type=diagnostic&start_date=2026-01-01&end_date=2026-06-01`),
  per the brief's "filtering ... as query parameters" requirement, with
  the free-text `query` (and `top_k`) in the JSON body. The same three
  fields are also accepted in the JSON body as a convenience for
  JSON-only clients; an explicit query parameter takes precedence if both
  are supplied.
- **Date-range filtering is done as an ISO-8601 string comparison in
  Python, not pushed into the vector store's `where` clause.** The
  required stack lists chromadb *or* FAISS as acceptable vector stores,
  and FAISS has no metadata filtering at all -- so relying on chromadb's
  numeric/string range operators would make date filtering backend-
  specific. Instead, every indexed record stores `record_date_iso` (an
  ISO-8601 date string, or `""` if undated), only the equality filter
  (`resource_type`) is pushed into the store's `where` clause, and the
  service over-fetches candidates (`top_k * 5`, min 25) before applying
  the date-range filter and truncating to `top_k` -- so a date-filtered
  query doesn't return fewer than `top_k` results just because some
  close embedding matches happened to fall outside the range. Records
  with no date are excluded whenever a date filter is active, since an
  undated record's membership in a date range can't be verified.
- **MRN as the join key.** Cleaning, FHIR mapping, storage, and search
  all key off a canonicalized MRN (non-alphanumerics stripped, "MRN"
  prefix dropped, case-normalized). This is the one identifier present
  in both the JSON export and the CSV scanned notes, so it's the natural
  join point across heterogeneous sources.
- **Conflicting identifiers are never silently merged.** If the same MRN
  shows up twice with clearly different names/DOBs (MRN recycling,
  transcription error), the pipeline keeps the first-seen identity, logs
  an `IDENTIFIER_CONFLICT_RESOLVED` audit entry, and drops the
  conflicting record rather than guessing which one is "right." In a real
  clinical system this should route to a human reviewer, not auto-resolve.
- **DocumentReference content is base64-encoded** per the FHIR
  `Attachment.data` spec, then decoded again on the way back out for
  summarization/search -- slightly more code than storing plain text, but
  it's what makes the Bundles spec-valid.
- **LLM provider is a swappable interface** (`app/llm/base.py`), not a
  hardcoded OpenAI/Claude call. `EHR_LLM_PROVIDER` picks the
  implementation; a `MockProvider` exists purely so tests and
  `--no-summaries` runs never need a network call.
- **Summary cache key = MRN + sha256(sorted record contents).** Order-
  independent (sorting by record_id before hashing) so re-running the
  pipeline against unchanged data is always a cache hit, but editing even
  one record's text invalidates just that patient's cache entry.
- **Search fallbacks (in-memory vector store, hashing-based embeddings)
  exist alongside the real chromadb/sentence-transformers path.** This
  was a pragmatic call for a sandboxed dev/CI environment without
  reliable network access to download a ~90MB model or install
  chromadb -- the fallback keeps the *ranking and filtering logic*
  testable even when the real dependencies aren't available. In a real
  deployment, the chromadb + sentence-transformers path is what actually
  runs (see `get_vector_store()` / `EmbeddingModel._load()` -- they
  prefer the real implementation and only degrade on import failure).

## What I'd improve with more time

- **Better conflict resolution UX.** Right now conflicting identities are
  dropped with an audit log entry; a real system would need a review
  queue UI, not just a log line.
- **Hybrid search (BM25 + embeddings).** Pure semantic search can miss
  exact-match queries like a specific MRN or medication name; a hybrid
  reranker would be more robust for clinical search.
- **Streaming summarization** for very long document histories instead of
  truncating each record to 800 characters in the prompt.
- **Auth.** There's no authentication on the API at all right now --
  fine for a local assessment, not fine for anything touching real PHI.
- **Bulk re-indexing endpoint** so the search index can be rebuilt from
  what's already in SQLite without re-running the full ingestion pipeline.

## FHIR / clinical concepts I had to research

- FHIR `Bundle` types (`collection` vs `transaction` vs `searchset`) --
  used `collection` since this isn't a transactional write to a FHIR
  server, just a packaged set of related resources.
- `DocumentReference.content[].attachment` requiring base64-encoded
  `data` rather than plain text, if the text is embedded directly in the
  resource rather than referenced by URL.
- The difference between `DocumentReference` (an unstructured document
  reference, used for notes/discharge summaries/scanned images) and
  `DiagnosticReport` (a structured-ish report referencing observations,
  used here for lab/imaging results) -- this is why the cleaner classifies
  incoming records into one or the other based on keywords in their type
  field.

## Validating AI summary quality

Given the no-real-PHI constraint, summary quality was validated
structurally rather than clinically:
1. **Format compliance** -- `tests/test_summarizer.py` asserts the
   parser correctly extracts all four required sections (chief concern,
   diagnoses, media records, anomalies) from a well-formed response, and
   degrades gracefully (falls back to raw text) if a model doesn't follow
   the format exactly.
2. **Word budget** -- the prompt caps summaries at `EHR_SUMMARY_MAX_WORDS`
   (default 200); `word_count` is tracked on every summary so this is
   easy to spot-check.
3. **Grounding** -- the prompt explicitly instructs the model not to
   invent facts or provide its own diagnosis, only summarize what's
   documented, with the disclaimer field reinforcing that the output is
   not a clinical decision. I did not have a licensed clinician available
   to review summary *accuracy* against source records -- that's the gap
   I'd flag most honestly: automated tests can confirm the summary is
   well-formed and grounded in instructions, but not that it's clinically
   correct. That would need real clinical review before this went anywhere
   near production.
