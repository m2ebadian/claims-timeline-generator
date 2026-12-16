# load_saved_run opens a folder written by the CLI; the app uses it for "Open saved run".
# The entry helpers build the older mock-store format (data/samples/demo_timelines.json).
# Events stay exactly as the schema has them, so JSON downloads match timeline.json.

from collections.abc import Iterable
from pathlib import Path

from timeline_pipeline.run_case import CASE_FILE, RUN_REPORT_FILE, TIMELINE_FILE, CaseRun
from timeline_pipeline.run_report import RunReport
from timeline_pipeline.schema import Case, Timeline, load_timeline

NO_RUN_REPORT_NOTE = "This saved run has no run report, so skipped documents can't be listed."


def store_entry(title: str, timeline: Timeline, case: Case, notes: Iterable[str]) -> dict:
    created = timeline.generated_at.date().isoformat()
    return {
        "id": f"run-{timeline.case_id}",
        "title": title,
        "icon": "📁",
        "created": created,
        "sources": [
            {
                "id": artifact.artifact_id,
                "artifact_id": artifact.artifact_id,
                "name": artifact.source_key or artifact.filename,  # two notes.txt stay distinct
                "text": artifact.text,
                "included": True,
                "added_at": created,
            }
            for artifact in case.artifacts
        ],
        "events": [event.model_dump(mode="json") for event in timeline.events],
        "notes": list(notes),  # why the run was partial, so the reviewer sees what's missing
    }


def entry_from_run(title: str, run: CaseRun) -> dict:
    return store_entry(title, run.timeline, run.case, run.partial_reasons)


def load_saved_run(folder: str | Path) -> tuple[str, Case, Timeline, RunReport | None]:
    # a folder written by `python -m timeline_pipeline run`. makes no model calls.
    # returns (title, case, timeline, run report or None if the folder has none)
    folder = Path(folder)
    case = Case.model_validate_json((folder / CASE_FILE).read_text(encoding="utf-8"))
    timeline = load_timeline(folder / TIMELINE_FILE)

    if timeline.case_id != case.case_id:
        raise ValueError(f"timeline.json is for {timeline.case_id}, but case.json is {case.case_id}")

    report_path = folder / RUN_REPORT_FILE
    report = None
    if report_path.exists():
        report = RunReport.model_validate_json(report_path.read_text(encoding="utf-8"))

    return folder.resolve().name, case, timeline, report


def entry_from_saved_run(folder: str | Path) -> dict:
    title, case, timeline, report = load_saved_run(folder)
    notes = report.partial_reasons if report is not None else [NO_RUN_REPORT_NOTE]
    return store_entry(title, timeline, case, notes)


def upsert_entry(store: dict, entry: dict) -> None:
    # running the same case again replaces it instead of adding a copy
    store["timelines"] = [item for item in store["timelines"] if item["id"] != entry["id"]] + [entry]
