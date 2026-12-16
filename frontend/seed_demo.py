# Loads the hand-made mock timelines in data/samples/demo_timelines.json into the backend,
# so they show up in the UI next to real cases. Run with the backend up:
#
#     uv run python frontend/seed_demo.py
#
# The mocks predate the event schema, so missing fields are filled without inventing facts:
# event_date / type / summary / confidence / excerpt are copied as-is, date_precision is "day"
# when there is a date and "unknown" otherwise, date_text is None, and evidence carries the
# excerpt with character offsets only where the excerpt is found word for word in the source.
# Seeding again replaces the demo cases (stable ids), it doesn't add copies.

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from backend.client import ApiClient, ApiError
from timeline_pipeline.schema import (
    Artifact, Case, Evidence, PageRange, Timeline, TimelineEvent, stable_artifact_id, stable_case_id,
)

STORE_PATH = Path(__file__).resolve().parents[1] / "data" / "samples" / "demo_timelines.json"
DEMO_BATCH_KEY = "frontend_demo"


def demo_run(entry: dict) -> tuple[str, Case, Timeline]:
    case_id = stable_case_id(DEMO_BATCH_KEY, entry["id"])
    ids = {source["name"]: stable_artifact_id(case_id, source["name"]) for source in entry["sources"]}
    texts = {source["name"]: source["text"] for source in entry["sources"]}

    case = Case(case_id=case_id, artifacts=[
        Artifact(
            artifact_id=ids[source["name"]], case_id=case_id, filename=source["name"],
            source_key=source["name"], mime_type="text/plain", text=source["text"],
            pages=[PageRange(page_number=1, char_start=0, char_end=len(source["text"]))], loader="mock",
        )
        for source in entry["sources"]
    ])

    events = []
    for number, event in enumerate(entry["events"], start=1):
        excerpt = event.get("source_excerpt", "")
        start = texts.get(event["source"], "").find(excerpt) if excerpt else -1
        offsets = {"char_start": start, "char_end": start + len(excerpt)} if start >= 0 else {}
        events.append(TimelineEvent(
            event_id=f"evt-demo-{number:03d}",
            event_date=event.get("event_date"),
            date_precision="day" if event.get("event_date") else "unknown",
            date_basis=event.get("date_basis", "unknown"),
            date_text=None,
            event_type=event["event_type"],
            summary=event["summary"],
            source=ids.get(event["source"], event["source"]),
            artifact_date=event.get("artifact_date"),
            source_excerpt=excerpt,
            evidence=[Evidence(artifact_id=ids.get(event["source"], event["source"]), excerpt=excerpt, **offsets)],
            confidence=event.get("confidence", 0.0),
            flags=event.get("flags", []),
        ))

    created = datetime.fromisoformat(entry["created"]).replace(tzinfo=timezone.utc)
    timeline = Timeline(case_id=case_id, generated_at=created, model="mock", prompt_version="mock", events=events)
    return entry["title"], case, timeline


def demo_runs(store_path: Path = STORE_PATH) -> list[tuple[str, Case, Timeline]]:
    store = json.loads(store_path.read_text(encoding="utf-8"))
    return [demo_run(entry) for entry in store["timelines"]]


def seed(client: ApiClient, store_path: Path = STORE_PATH) -> list[str]:
    return [client.import_run(title, case, timeline, None) for title, case, timeline in demo_runs(store_path)]


if __name__ == "__main__":
    try:
        seeded = seed(ApiClient())
    except ApiError as error:
        sys.exit(f"error: {error}")
    print(f"seeded {len(seeded)} demo timeline(s)")
