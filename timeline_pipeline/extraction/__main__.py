"""Extract per-document events for one case and write the raw result as JSON.

This is the SG-2 smoke tool, not the SG-6 entry point: it stops after extraction
and does not assemble, deduplicate or order a timeline.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, OpenRouterClient
from timeline_pipeline.extraction.extract import extract_case
from timeline_pipeline.ingest import ingest_case


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m timeline_pipeline.extraction",
        description="Extract structured events from each artifact of one case (SG-2).",
    )
    parser.add_argument("case", help="case folder or .zip")
    parser.add_argument("--out", type=Path, help="write JSON here instead of stdout")
    parser.add_argument("--cache", type=Path, help="cache directory (default: TIMELINE_CACHE_DIR)")
    parser.add_argument("--no-cache", action="store_true", help="ignore and do not write the cache")
    parser.add_argument("--model", help="OpenRouter model slug (default: TIMELINE_EXTRACTION_MODEL)")
    parser.add_argument("--has-header", action="store_true",
                        help="first CSV/XLSX row is a header (needed for AO packets)")
    parser.add_argument("--batch-key", help="stable AO batch key")
    parser.add_argument("--case-key", help="stable case key used by the importer")
    parser.add_argument("--strip-folder", help="exact wrapper folder to remove from ZIP paths")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="relative source path to exclude; can be repeated",
    )

    args = parser.parse_args(argv)

    if (args.batch_key is None) != (args.case_key is None):
        parser.error("--batch-key and --case-key must be provided together")

    case, ingestion = ingest_case(
        Path(args.case),
        batch_key=args.batch_key,
        case_key=args.case_key,
        has_header=True if args.has_header else None,
        strip_folder=args.strip_folder,
        exclude=set(args.exclude),
    )

    print(
        f"Ingestion: {len(ingestion.loaded)} loaded, "
        f"{len(ingestion.failed)} failed, "
        f"{len(ingestion.warnings)} warnings, "
        f"{len(ingestion.incomplete_coverage)} with incomplete coverage or OCR needed",
        file=sys.stderr,
    )

    try:
        client = OpenRouterClient(model=args.model)
    except ExtractionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    cache = None if args.no_cache else ExtractionCache(args.cache)
    run = extract_case(case, client, cache)
    print(run.report.summary(), file=sys.stderr)

    payload = {
        "case_id": case.case_id,
        "model": run.report.model,
        "prompt_version": run.report.prompt_version,
        "report": run.report.model_dump(mode="json"),
        "extractions": {
            artifact_id: extraction.model_dump(mode="json")
            for artifact_id, extraction in run.extractions.items()
        },
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(text)

    return 1 if run.report.of_status("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
