# SG-10 failure log (eval/failure_log.py): categories counted from one case.

import json
import tempfile
import unittest
from pathlib import Path

from eval.failure_log import bad_merges, case_failures
from eval.score import score
from timeline_pipeline.schema import stable_artifact_id

CASE_ID = "case-test"
LETTER = stable_artifact_id(CASE_ID, "01_letter.txt")
PHOTO = stable_artifact_id(CASE_ID, "02_photo.jpg")


def event(summary, event_type, event_date, source=LETTER, flags=()):
    return {"event_id": f"evt-{summary}", "summary": summary, "event_type": event_type, "event_date": event_date,
            "source": source, "evidence": [{"artifact_id": source}], "flags": list(flags)}


class FailureLogTests(unittest.TestCase):
    def run_case(self, key, model):
        with tempfile.TemporaryDirectory() as folder:
            case_dir = Path(folder) / "case"
            case_dir.mkdir()
            (case_dir / "01_letter.txt").write_text("x", encoding="utf-8")
            (case_dir / "02_photo.jpg").write_bytes(b"\xff\xd8\xff")
            (case_dir / "ground_truth.json").write_text(json.dumps(
                {"case_id": CASE_ID, "level": 2, "events": key}), encoding="utf-8")
            timeline = Path(folder) / "timeline.json"
            timeline.write_text(json.dumps({"events": model}), encoding="utf-8")
            return case_failures(case_dir, timeline)

    def test_categories(self):
        key = [
            event("payment issued", "payment", "2026-03-04"),
            event("roof inspected", "inspection", "2026-03-10"),
            event("tow receipt", "repair", "2026-03-01", source=PHOTO),  # only in an image
            event("estimate written", "estimate", "2026-03-20", flags=["contradiction"]),
        ]
        model = [
            event("payment issued", "payment", "2026-03-04"),
            event("roof inspected", "other", "2026-03-10"),  # wrong type
            event("estimate written", "estimate", "2026-03-22"),  # wrong date, contradiction not flagged
            event("documentation filed", "contact", None, flags=["ungrounded"]),  # extra, undated, ungrounded
        ]
        level, failures = self.run_case(key, model)
        counts = {category: len(items) for category, items in failures.items()}
        self.assertEqual(level, 2)
        self.assertEqual(counts, {"missed_image": 1, "wrong_date": 1, "wrong_type": 1, "extra_undated": 1,
                                  "ungrounded": 1, "missed_contradiction": 1})

    def test_bad_merge_needs_two_same_type_same_day_key_events(self):
        key = [event("first payment", "payment", "2026-03-04"),
               event("second payment", "payment", "2026-03-04", source=PHOTO)]
        merged = event("first payment", "payment", "2026-03-04", flags=["merged_duplicate"])
        merged["evidence"] = [{"artifact_id": LETTER}, {"artifact_id": PHOTO}]
        self.assertEqual(len(bad_merges(key, [merged], score(key, [merged]))), 1)

        key[1]["event_type"] = "contact"  # different events of different types: not our merge's mistake
        self.assertEqual(bad_merges(key, [merged], score(key, [merged])), [])


if __name__ == "__main__":
    unittest.main()
