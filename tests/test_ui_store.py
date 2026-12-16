# Tests for ui_store.py: load_saved_run and the older mock-store entry helpers.

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from timeline_pipeline.schema import (
    Artifact,
    Case,
    DateBasis,
    DatePrecision,
    Evidence,
    EventType,
    PageRange,
    Timeline,
    TimelineEvent,
)
from timeline_pipeline.ui_store import (
    NO_RUN_REPORT_NOTE,
    entry_from_saved_run,
    store_entry,
    upsert_entry,
)

TEXT = "Inspected on March 3, 2026."


def make_run(event_date=date(2026, 3, 3), timeline_case="case-1"):
    artifact = Artifact(
        artifact_id="art-1", case_id="case-1", filename="note.txt", source_key="letters/note.txt",
        text=TEXT, pages=(PageRange(page_number=1, char_start=0, char_end=len(TEXT)),),
    )
    event = TimelineEvent(
        event_id="evt-1", event_date=event_date, date_precision=DatePrecision.DAY if event_date else DatePrecision.UNKNOWN,
        date_basis=DateBasis.EXPLICIT if event_date else DateBasis.UNKNOWN, date_text=None,
        event_type=EventType.INSPECTION, summary="Inspected.", source="art-1", artifact_date=None,
        source_excerpt=TEXT, evidence=[Evidence(artifact_id="art-1", excerpt=TEXT)], confidence=0.9,
    )
    timeline = Timeline(
        case_id=timeline_case, generated_at=datetime(2026, 11, 8, tzinfo=timezone.utc),
        model="m", prompt_version="p", events=[event],
    )
    return timeline, Case(case_id="case-1", artifacts=(artifact,))


class StoreEntryTests(unittest.TestCase):
    def test_events_keep_the_artifact_id_as_source(self):
        timeline, case = make_run()
        entry = store_entry("claim", timeline, case, [])

        self.assertEqual(entry["events"][0], timeline.events[0].model_dump(mode="json"))
        self.assertEqual(entry["events"][0]["source"], "art-1")

    def test_source_can_be_matched_to_its_event_and_shown_by_path(self):
        timeline, case = make_run()
        source = store_entry("claim", timeline, case, [])["sources"][0]

        self.assertEqual((source["artifact_id"], source["name"]), ("art-1", "letters/note.txt"))
        self.assertEqual(source["text"], TEXT)

    def test_entry_can_be_saved_as_json(self):
        timeline, case = make_run(event_date=None)
        entry = json.loads(json.dumps(store_entry("claim", timeline, case, ["2 skipped"])))

        self.assertIsNone(entry["events"][0]["event_date"])
        self.assertEqual(entry["notes"], ["2 skipped"])


class UpsertTests(unittest.TestCase):
    def test_same_case_is_replaced_and_others_are_kept(self):
        store = {"timelines": [{"id": "other"}, {"id": "run-1", "title": "old"}]}

        upsert_entry(store, {"id": "run-1", "title": "new"})

        self.assertEqual([(t["id"], t.get("title")) for t in store["timelines"]],
                         [("other", None), ("run-1", "new")])


class SavedRunTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "my_run"
        self.folder.mkdir()

    def save(self, timeline, case):
        (self.folder / "timeline.json").write_text(timeline.model_dump_json(), encoding="utf-8")
        (self.folder / "case.json").write_text(case.model_dump_json(), encoding="utf-8")

    def test_missing_run_report_is_said_out_loud(self):
        self.save(*make_run())

        entry = entry_from_saved_run(self.folder)

        self.assertEqual(entry["title"], "my_run")
        self.assertEqual(entry["notes"], [NO_RUN_REPORT_NOTE])

    def test_files_from_different_cases_are_refused(self):
        self.save(*make_run(timeline_case="case-2"))

        with self.assertRaises(ValueError):
            entry_from_saved_run(self.folder)

    def test_folder_without_a_run_is_an_oserror(self):
        with self.assertRaises(OSError):
            entry_from_saved_run(self.folder)


if __name__ == "__main__":
    unittest.main()
