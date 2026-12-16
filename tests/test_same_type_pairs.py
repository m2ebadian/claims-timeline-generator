# eval/same_type_pairs.py: same-type event pairs found in a saved run and checked against the key.

import json
import tempfile
import unittest
from pathlib import Path

from eval.same_type_pairs import case_pairs, find_pairs


def event(summary, event_date, source, event_type="inspection", **extra):
    return {"event_id": summary, "summary": summary, "event_type": event_type, "event_date": event_date,
            "source": source, **extra}


class SameTypePairTests(unittest.TestCase):
    def test_pairs_need_different_documents_and_1_to_n_days(self):
        events = [
            event("a", "2026-10-14", "notes"),
            event("b", "2026-10-16", "email"),       # a-b: 2 days, other documents: a pair
            event("c", "2026-10-14", "email"),       # a-c same day; b-c same document
            event("d", "2026-10-30", "letter"),      # too far from all
            event("e", "2026-10-15", "notes"),       # a-e same document; b-e and c-e: pairs
            event("f", "2026-10-15", "x", event_type="payment"),        # other type
            event("g", "2026-10-15", "y", flags=["ungrounded"]),        # quote not found
            event("h", "2026-10-15", "z", date_precision="month"),      # not a day
        ]
        pairs = {(a["summary"], b["summary"]) for a, b in case_pairs(events, "inspection", 7)}
        self.assertEqual(pairs, {("a", "b"), ("b", "e"), ("c", "e")})

    def test_only_two(self):
        two = [event("a", "2026-10-14", "notes"), event("b", "2026-10-16", "email")]
        self.assertEqual(len(case_pairs(two, "inspection", 7, only_two=True)), 1)
        three = two + [event("c", "2026-10-20", "letter")]
        self.assertEqual(case_pairs(three, "inspection", 7, only_two=True), [])

    def test_pairs_are_checked_against_the_key(self):
        with tempfile.TemporaryDirectory() as folder:
            runs, data = Path(folder) / "runs", Path(folder) / "data"
            for case, key_dates in (("Real", ["2026-08-17", "2026-08-18"]), ("One", ["2026-08-17"])):
                out = runs / "level_1" / "run_x" / case
                out.mkdir(parents=True)
                out.joinpath("timeline.json").write_text(json.dumps({"events": [
                    event("a", "2026-08-17", "doc1"), event("b", "2026-08-18", "doc2")]}), encoding="utf-8")
                key = data / "level_1" / case
                key.mkdir(parents=True)
                key.joinpath("ground_truth.json").write_text(json.dumps({"events": [
                    {"event_type": "inspection", "event_date": d} for d in key_dates]}), encoding="utf-8")
            pairs = find_pairs("run_x", runs=runs, data=data)
        self.assertEqual({p.case: p.both_in_key for p in pairs}, {"Real": True, "One": False})


if __name__ == "__main__":
    unittest.main()
