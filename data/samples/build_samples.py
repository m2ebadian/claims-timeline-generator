# Builds the developer fixture from five Level 1 "Auto Claim 1" documents:
# the police report (txt), the FNOL report (pdf), the insured's email (docx),
# the adjuster's activity log (csv) and the tow receipt (jpg, needs OCR so no events cite it).
# run with: uv run python data/samples/build_samples.py
#
# The ground truth here is hand-written and partial. It's not AO's.

from datetime import date, datetime, timezone
from pathlib import Path

from timeline_pipeline.ingest import InputFile, ingest_files
from timeline_pipeline.schema import (
    DateBasis,
    DatePrecision,
    EventType,
    Evidence,
    Flag,
    GroundTruth,
    GroundTruthEvent,
    GroundTruthEvidence,
    Timeline,
    TimelineEvent,
    stable_artifact_id,
    stable_case_id,
)

REPO = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
CASE_DIR = REPO / "reference" / "test_data" / "level_1" / "Auto Claim 1"

BATCH_KEY = "level_1"
CASE_KEY = "Auto Claim 1"
POLICE = "02_Police_Report_Narrative.txt"
FNOL = "01_FNOL_Report.pdf"
EMAIL = "04_Insured_Email.docx"
LOG = "03_Adjuster_Activity_Log.csv"
TOW = "09_Tow_Receipt.jpg"

DOCUMENTS = [POLICE, FNOL, EMAIL, LOG, TOW]

ARTIFACT_DATES = {
    POLICE: date(2026, 9, 8),  # "Report Completed: September 8, 2026"
    FNOL: date(2026, 9, 8),  # "Date Reported September 8, 2026"
    EMAIL: date(2026, 9, 9),  # "Sent: September 9, 2026 at 8:14 AM"
    LOG: date(2026, 9, 10),  # the log has a date per row, this is the row we cite
}

# evidence is a list of (document, excerpt). the first one is the main source
EVENTS = [
    {
        "event_date": date(2026, 9, 8),
        "event_type": EventType.LOSS,
        "summary": "A 2019 Ford F-150 rear-ended the insured's 2022 Honda CR-V while it was stopped "
                   "at a red light at Cedar Street and West Avenue, Lansing.",
        "date_text": "On September 8, 2026 at 7:42 AM",
        "evidence": [
            (POLICE, "On September 8, 2026 at 7:42 AM, Vehicle 1, a 2022 Honda CR-V operated by Jordan Ellis, "
                     "was stopped at a red traffic signal at Cedar Street and West Avenue in Lansing, Michigan. "
                     "Vehicle 2, a 2019 Ford F-150, failed to stop and contacted the rear of Vehicle 1."),
            (FNOL, "Loss Description: On September 8, 2026 at 7:42 AM, the insured vehicle was stopped for a "
                   "red traffic signal at Cedar Street\nand West Avenue. A 2019 Ford F-150 struck the rear of "
                   "the insured vehicle."),
        ],
    },
    {
        "event_date": date(2026, 9, 8),
        "event_type": EventType.OTHER,
        "summary": "Capital City Towing removed the Honda CR-V from the scene.",
        "date_text": "Capital City Towing arrived on September 8, 2026 at 8:22 AM",
        "evidence": [
            (POLICE, "Capital City Towing arrived on September 8, 2026 at 8:22 AM and removed the Honda CR-V at 8:35 AM."),
            (FNOL, "Immediate Actions: On September 8, 2026, Capital City Towing removed the insured vehicle "
                   "from the loss location at 8:35\nAM and transported it to Lansing Collision Center."),
        ],
    },
    {
        "event_date": date(2026, 9, 8),
        "event_type": EventType.OTHER,
        "summary": "Police cited the driver of Vehicle 2 for failure to stop within assured clear distance.",
        "date_text": "Citation issued to the driver of Vehicle 2 on September 8, 2026",
        "evidence": [
            (POLICE, "Citation issued to the driver of Vehicle 2 on September 8, 2026 "
                     "for failure to stop within assured clear distance."),
        ],
    },
    {
        "event_date": date(2026, 9, 9),
        "event_type": EventType.OTHER,
        "summary": "Jordan Ellis picked up a rental vehicle from Mid-Michigan Rental.",
        "date_text": "on September 9, 2026 at 9:30 AM",
        "evidence": [
            (EMAIL, "I also picked up a rental vehicle from Mid-Michigan Rental on September 9, 2026 at 9:30 AM."),
        ],
    },
    {
        "event_date": date(2026, 9, 10),
        "event_type": EventType.INSPECTION,
        "summary": "The vehicle was inspected at Lansing Collision Center.",
        "date_text": "completed on September 10, 2026 at 2:15 PM",
        "evidence": [
            (LOG, "Vehicle inspection was completed on September 10, 2026 at 2:15 PM at Lansing Collision Center."),
        ],
    },
]


def find_evidence(artifact, excerpt):
    start = artifact.text.find(excerpt)
    if start < 0:
        raise SystemExit(f"excerpt not found in {artifact.filename}: {excerpt!r}")

    return Evidence(
        artifact_id=artifact.artifact_id,
        excerpt=excerpt,
        page=artifact.page_for_offset(start),
        char_start=start,
        char_end=start + len(excerpt),
    )


def make_timeline_event(number, event, artifacts):
    evidence = [find_evidence(artifacts[doc], excerpt) for doc, excerpt in event["evidence"]]
    main_doc, main_excerpt = event["evidence"][0]

    flags = []
    if len(evidence) > 1:
        flags.append(Flag.MERGED_DUPLICATE)

    return TimelineEvent(
        event_id=f"evt_{number:03d}",
        event_date=event["event_date"],
        date_precision=DatePrecision.DAY,
        date_basis=DateBasis.EXPLICIT,
        date_text=event["date_text"],
        event_type=event["event_type"],
        summary=event["summary"],
        source=artifacts[main_doc].artifact_id,
        artifact_date=ARTIFACT_DATES[main_doc],
        source_excerpt=main_excerpt,
        evidence=evidence,
        amounts=[],
        confidence=0.95,  # placeholder until real scoring exists
        flags=flags,
    )


def make_truth_event(number, event, artifacts):
    evidence = []
    for doc, excerpt in event["evidence"]:
        evidence.append(GroundTruthEvidence(
            artifact_id=artifacts[doc].artifact_id,
            artifact_date=ARTIFACT_DATES[doc],
            excerpt=excerpt,
        ))
    main_doc, main_excerpt = event["evidence"][0]

    return GroundTruthEvent(
        event_id=f"gt_{number:03d}",
        event_date=event["event_date"],
        date_precision=DatePrecision.DAY,
        date_basis=DateBasis.EXPLICIT,
        date_text=event["date_text"],
        event_type=event["event_type"],
        summary=event["summary"],
        source=artifacts[main_doc].artifact_id,
        artifact_date=ARTIFACT_DATES[main_doc],
        source_excerpt=main_excerpt,
        evidence=evidence,
        amounts=[],
    )


def build():
    case_id = stable_case_id(BATCH_KEY, CASE_KEY)

    files = []
    for doc in DOCUMENTS:
        artifact_id = stable_artifact_id(case_id, doc)
        files.append(InputFile(artifact_id, CASE_DIR / doc, doc, doc, has_header=True))  # AO csvs have headers

    case, report = ingest_files(case_id, files)
    if report.failed or report.warnings:
        raise SystemExit(f"fixture documents didn't load cleanly: {report.failed} {report.warnings}")

    artifacts = {a.source_key: a for a in case.artifacts}

    timeline_events = []
    truth_events = []
    for number, event in enumerate(EVENTS, start=1):
        timeline_events.append(make_timeline_event(number, event, artifacts))
        truth_events.append(make_truth_event(number, event, artifacts))

    timeline = Timeline(
        case_id=case_id,
        generated_at=datetime(2026, 11, 1, tzinfo=timezone.utc),  # fixed so rebuilds match
        model="mock (hand-labelled, no LLM)",
        prompt_version="none",
        events=timeline_events,
    )

    truth = GroundTruth(
        case_id=case_id,
        level=1,
        line_of_business="auto",
        claim_id="SYN-AUTO-2026-0017",
        origin=f"developer fixture: partial, hand-written, covers only {POLICE}, {FNOL}, {EMAIL} and {LOG} "
               "of Level 1 Auto Claim 1. not AO-provided ground truth",
        events=truth_events,
    )

    artifacts_dir = OUT / "artifacts"
    artifacts_dir.mkdir(exist_ok=True)
    for doc, artifact in artifacts.items():
        path = artifacts_dir / (Path(doc).stem + ".json")
        path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")

    (OUT / "timeline.json").write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
    (OUT / "ground_truth.json").write_text(truth.model_dump_json(indent=2), encoding="utf-8")

    print(f"wrote fixture for {case_id} ({len(artifacts)} artifacts, {len(timeline_events)} events) to {OUT}")


if __name__ == "__main__":
    build()
