#!/usr/bin/env python3
"""
CLI entry point.

Usage:
    python scripts/run_pipeline.py sample_data/ehr_export.json sample_data/scanned_notes.csv

Runs the full ingest -> clean -> FHIR map -> validate -> summarize -> index
pipeline against one or more input files and prints a summary report.
Run this once before starting the API server / opening the frontend, so
there's data to search and summaries to view.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.pipeline import run_pipeline  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the EHR ingestion pipeline.")
    parser.add_argument("input_files", nargs="+", help="Path(s) to JSON/CSV input files.")
    parser.add_argument("--no-summaries", action="store_true",
                         help="Skip LLM summarization (faster, no API key needed).")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                         format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    result = run_pipeline(args.input_files, generate_summaries=not args.no_summaries)
    print(json.dumps(result.as_dict(), indent=2, default=str))


if __name__ == "__main__":
    main()
