from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_LEFT
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, ListFlowable, ListItem

styles = getSampleStyleSheet()
h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontSize=14, spaceAfter=4)
h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=10.5, spaceBefore=8, spaceAfter=3, textColor="#0f766e")
body = ParagraphStyle("body", parent=styles["Normal"], fontSize=8.7, leading=11.2, spaceAfter=2)
meta = ParagraphStyle("meta", parent=styles["Normal"], fontSize=8.5, textColor="#555555", spaceAfter=6)

doc = SimpleDocTemplate(
    "/home/claude/onye-ehr-platform/WRITEUP.pdf",
    pagesize=letter,
    topMargin=0.55 * inch, bottomMargin=0.55 * inch,
    leftMargin=0.6 * inch, rightMargin=0.6 * inch,
)

def bullets(items):
    return ListFlowable(
        [ListItem(Paragraph(t, body), leftIndent=6) for t in items],
        bulletType="bullet", start="•", leftIndent=12, spaceBefore=0, spaceAfter=4,
    )

story = []
story.append(Paragraph("EHR Media Intelligence Platform — Write-Up", h1))
story.append(Paragraph("Kabir Shah &nbsp;|&nbsp; Onye AI Full-Stack Internship Assessment", meta))

story.append(Paragraph("Tradeoffs made and why", h2))
story.append(bullets([
    "<b>Synthetic data generator instead of hand-written fixtures.</b> Real patient data (PHI) wasn't "
    "provided and shouldn't be requested for a take-home — I built <i>scripts/generate_mock_data.py</i> to "
    "programmatically produce heterogeneous, messy EHR exports across both required formats (JSON, CSV), "
    "guaranteeing every required edge case (duplicate records, conflicting identifiers, missing fields, "
    "6 distinct date formats plus unparseable/blank dates, varied MRN formats, an orphan document, an exact "
    "duplicate, and irregular whitespace in narrative text) is present on every run rather than left to chance.",
    "<b>MRN as the universal join key</b> across the JSON export and CSV scanned notes — the one identifier "
    "present in both formats — canonicalized (case, prefix, punctuation stripped) before use.",
    "<b>Conflicting identities are never auto-merged.</b> If the same MRN appears with clearly different "
    "name/DOB pairs, the pipeline keeps the first-seen identity, logs an audit entry, and drops the "
    "conflicting record for human review rather than guessing which is correct.",
    "<b>fhir.resources imports use the explicit R4B namespace</b> — 7.x releases moved resource models there "
    "(R4B is a strict superset of R4 for the resource types used here), with a small compatibility helper so "
    "Bundle (de)serialization works across pydantic v1/v2-style method names.",
    "<b>LLM provider is a swappable interface</b> (OpenAI default, Claude alternate, mock for tests) — "
    "business logic never talks to a provider SDK directly, so switching providers is a one-line config change.",
    "<b>Summary cache keyed on MRN + sha256(sorted record contents)</b>, order-independent, so unchanged "
    "re-runs are always cache hits but any edited record invalidates just that patient's entry.",
    "<b>Date-range search filtering is done as an ISO-8601 string comparison in application code, not pushed "
    "into the vector store's query.</b> The required stack allows chromadb or FAISS, and FAISS has no metadata "
    "filtering at all, so keeping resource-type as the only store-level filter and doing date-range filtering "
    "in Python keeps the same code portable across either backend.",
]))

story.append(Paragraph("What I'd improve with more time", h2))
story.append(bullets([
    "A review-queue UI for conflicting patient identities instead of just an audit log line.",
    "Hybrid search (BM25 + embeddings) — pure semantic search can miss exact-match queries like an MRN "
    "or a specific medication name.",
    "Streaming summarization for long document histories instead of truncating each record to 800 "
    "characters in the prompt.",
    "Basic auth on the API — there is currently none, which is fine for this assessment but not for "
    "anything touching real PHI.",
]))

story.append(Paragraph("FHIR / clinical concepts I had to research", h2))
story.append(bullets([
    "FHIR <b>Bundle</b> types (collection vs. transaction vs. searchset) — used <i>collection</i> since this "
    "packages related resources rather than performing a transactional write to a FHIR server.",
    "<b>DocumentReference.content[].attachment</b> requires base64-encoded <i>data</i> when text is embedded "
    "directly rather than referenced by URL.",
    "The distinction between <b>DocumentReference</b> (unstructured documents — notes, discharge summaries, "
    "scans) and <b>DiagnosticReport</b> (structured-ish reports referencing results) — the cleaner classifies "
    "incoming records into one or the other based on keywords in the source type field.",
]))

story.append(Paragraph("How I validated AI summary quality", h2))
story.append(bullets([
    "<b>Format compliance:</b> unit tests assert the four required sections (chief concern, diagnoses, media "
    "records, anomalies) are correctly extracted from a well-formed response, with graceful fallback to raw "
    "text if a model doesn't follow the format.",
    "<b>Word budget:</b> prompt caps summaries at 200 words; word count is tracked on every summary.",
    "<b>Grounding:</b> the prompt instructs the model not to invent facts or provide its own diagnosis, only "
    "summarize what's documented, reinforced by a disclaimer field on every summary.",
    "<b>Honest gap:</b> without a licensed clinician available, I validated that summaries are well-formed and "
    "instruction-grounded — not that they are clinically accurate. That review would be required before this "
    "went anywhere near real patient data.",
]))

doc.build(story)
print("done")
