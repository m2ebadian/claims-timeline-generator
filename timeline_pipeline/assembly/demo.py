# Offline demo: small made-up documents and scripted model answers, no API calls.
# It shows the path from ingestion to saved JSON. It says nothing about real model accuracy.
#
#   uv run python -m timeline_pipeline.assembly.demo --out some/folder [--overwrite]

import argparse
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from timeline_pipeline.assembly.timeline import assemble_timeline
from timeline_pipeline.extraction.client import LLMResponse
from timeline_pipeline.extraction.extract import extract_case
from timeline_pipeline.ingest import ingest_case

TIMELINE_FILE = "timeline.json"
REPORT_FILE = "assembly_report.json"

LOSS_TEXT = "Date of loss: March 3, 2026. The insured vehicle was rear-ended on Cedar Street."
TOW_TEXT = "The car was towed on March 3, 2026."
CALL_TEXT = "Called the insured two days ago."
REVIEW_TEXT = "Reviewed file."
SHOP_TEXT = "Spoke with the shop last week."
PAYMENT_TEXT = "Check issued March 15, 2026 for $1,250.00."

DOCUMENTS = {
    "01_fnol.txt": f"First notice of loss, dated March 5, 2026.\n{LOSS_TEXT}\n{TOW_TEXT}\n",
    "02_fnol_copy.txt": f"Forwarded copy, dated March 6, 2026.\n{LOSS_TEXT}\n",
    "03_adjuster_notes.txt": (
        f"Adjuster notes, written March 12, 2026.\n{TOW_TEXT}\n{CALL_TEXT}\n"
        f"{REVIEW_TEXT}\n{REVIEW_TEXT}\n{SHOP_TEXT}\n"
    ),
    "04_payment_record.txt": f"Payment record.\n{PAYMENT_TEXT}\n",
    "05_photo.jpg": b"\xff\xd8\xff\xe0 not a real photo",
    "06_broken_note.txt": "The scripted model gives a bad answer for this one.\n",
}


def event(summary, event_type, excerpt, date_text=None, event_date=None, basis="unknown",
          precision="unknown", relative=None, amounts=()):
    return {
        "summary": summary,
        "event_type": event_type,
        "date_text": date_text,
        "event_date": event_date,
        "date_precision": precision,
        "date_basis": basis,
        "relative": relative,
        "excerpt": excerpt,
        "amounts": list(amounts),
    }


def explicit_event(summary, event_type, excerpt, date_text, event_date, amounts=()):
    return event(summary, event_type, excerpt, date_text, event_date, "explicit", "day", amounts=amounts)


LOSS_EVENT = explicit_event("The insured vehicle was rear-ended.", "loss", LOSS_TEXT, "March 3, 2026", "2026-03-03")

RESPONSES = {
    "01_fnol.txt": {
        "artifact_date": "2026-03-05",
        "events": [
            LOSS_EVENT,
            explicit_event("The car was towed.", "other", TOW_TEXT, "March 3, 2026", "2026-03-03"),
        ],
    },
    "02_fnol_copy.txt": {"artifact_date": "2026-03-06", "events": [LOSS_EVENT]},
    "03_adjuster_notes.txt": {
        "artifact_date": "2026-03-12",
        "events": [
            explicit_event("A tow company removed the car.", "other", TOW_TEXT, "March 3, 2026", "2026-03-03"),
            event("Adjuster called the insured.", "contact", CALL_TEXT, "two days ago", None, "relative", "day",
                  relative={"offset_days": -2, "anchor": "artifact_date"}),
            event("Adjuster reviewed the file.", "other", REVIEW_TEXT),
            event("Adjuster spoke with the shop.", "contact", SHOP_TEXT, "last week"),
        ],
    },
    "04_payment_record.txt": {
        "artifact_date": None,
        "events": [
            explicit_event("A check was issued.", "payment", PAYMENT_TEXT, "March 15, 2026", "2026-03-15",
                           amounts=["$1,250.00"]),
            explicit_event("A second check was issued.", "payment", "Second check issued March 15, 2026.",
                           "March 15, 2026", "2026-03-15"),
        ],
    },
}


class ScriptedClient:
    model = "scripted/offline-demo"
    temperature = 0.0
    max_tokens = 1000

    def complete(self, messages, response_schema, schema_name):
        first_line = messages[1]["content"].split("\n")[0]
        filename = first_line[len("DOCUMENT: "):]

        if filename in RESPONSES:
            content = json.dumps(RESPONSES[filename])
        else:
            content = "this is not json"

        return LLMResponse(content=content, model=self.model)


def write_documents(folder: Path) -> None:
    for filename, content in DOCUMENTS.items():
        if isinstance(content, str):
            content = content.encode("utf-8")
        (folder / filename).write_bytes(content)


def check_outputs_are_free(paths: list[Path]) -> None:
    existing = [str(path) for path in paths if path.exists()]
    if existing:
        raise FileExistsError(f"already exists (use --overwrite to replace): {', '.join(existing)}")


def run_demo(out_dir: Path, overwrite: bool = False, generated_at: datetime | None = None):
    timeline_path = out_dir / TIMELINE_FILE
    report_path = out_dir / REPORT_FILE

    # checked first so nothing gets written if either file is already there
    if not overwrite:
        check_outputs_are_free([timeline_path, report_path])

    with tempfile.TemporaryDirectory() as tmp:
        write_documents(Path(tmp))
        case, _ = ingest_case(Path(tmp), batch_key="offline_demo", case_key="demo_claim")

    extraction_run = extract_case(case, ScriptedClient())
    assembled = assemble_timeline(case, extraction_run, generated_at)

    out_dir.mkdir(parents=True, exist_ok=True)
    timeline_path.write_text(assembled.timeline.model_dump_json(indent=2) + "\n", encoding="utf-8")
    report_path.write_text(assembled.report.model_dump_json(indent=2) + "\n", encoding="utf-8")

    return assembled, timeline_path, report_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m timeline_pipeline.assembly.demo",
        description="Write a timeline and assembly report from made-up documents and scripted answers.",
    )
    parser.add_argument("--out", type=Path, required=True, help="folder for the two JSON files")
    parser.add_argument("--overwrite", action="store_true", help="replace the files if they exist")
    args = parser.parse_args(argv)

    try:
        assembled, timeline_path, report_path = run_demo(args.out, args.overwrite)
    except (FileExistsError, NotADirectoryError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    print("scripted answers, not a real model")
    print(assembled.report.summary())
    print(f"wrote {timeline_path}")
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
