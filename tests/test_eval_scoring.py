# SG-7 scoring: one-to-one optimal matching, flag recall, and the compare_runs breakdowns.

import unittest

from eval.compare_runs import markdown
from eval.metrics import flag_recall, metrics
from eval.score import score


def event(summary, event_type="payment", event_date="2026-03-04", flags=()):
    return {"summary": summary, "event_type": event_type, "event_date": event_date, "flags": list(flags),
            "source": "art-1", "evidence": [{"artifact_id": "art-1"}]}


class MatchingTests(unittest.TestCase):
    def test_optimal_matching_finds_both_pairs_where_greedy_finds_one(self):
        # no same-day pairs, so everything is matched in the "within 3 days" pass. Model event A
        # (Mar 6) is the best match for key 1 (Mar 4) but also the only one in range of key 2 (Mar 8);
        # B (Mar 2) is in range of key 1 only. Greedy gives A to key 1 and loses key 2;
        # optimal gives key 1 to B and A to key 2
        key = [event("payment issued to the tow company for the tow", event_date="2026-03-04"),
               event("payment issued for the tow", event_date="2026-03-08")]
        model = [event("payment issued to the tow company for the tow", event_date="2026-03-06"),  # A
                 event("payment issued to the tow company", event_date="2026-03-02")]  # B
        result = score(key, model)
        self.assertEqual(result["found_pct"], 1.0)
        self.assertEqual(result["extra"], [])

    def test_still_one_to_one(self):
        key = [event("payment issued")]
        model = [event("payment issued"), event("payment issued")]
        result = score(key, model)
        self.assertEqual((len(result["exact"]), len(result["extra"])), (1, 1))

    def test_no_candidates(self):
        result = score([event("payment issued")], [event("roof inspected", "inspection", "2026-05-01")])
        self.assertEqual((result["found_pct"], len(result["missed"])), (0.0, 1))


    def test_an_undated_key_event_matches_on_type_and_wording(self):
        # AO's Level 5 key leaves a contradicted event undated ("preserve both dates"); the pipeline's merged
        # event keeps one date and the other in conflicts, so before this it could never match
        key = [event("Repair work started", "repair", None, flags=["contradiction"])]
        model = [event("Repair work started under assignment SYN-L5-002-FS", "repair", "2026-02-26",
                       flags=["contradiction"])]
        result = score(key, model)
        self.assertEqual(result["found_pct"], 1.0)
        self.assertEqual(metrics(result)["contradiction_recall"], 1.0)
        # still needs the same type and similar wording
        self.assertEqual(score(key, [event("Repair work started", "inspection", "2026-02-26")])["found_pct"], 0.0)
        self.assertEqual(score(key, [event("Payment issued", "repair", "2026-02-26")])["found_pct"], 0.0)

    def test_an_undated_key_event_never_matches_an_undated_event_of_another_kind(self):
        # found on the Level 5 trial: "no date" == "no date" counted as a same-day match, so the key's
        # undated "Emergency mitigation completed" paired with the model's undated loss report
        key = [event("Emergency mitigation completed", "repair", None, flags=["contradiction"])]
        model = [event("Parker Lane reported a rear-end collision", "loss", None)]
        self.assertEqual(score(key, model)["found_pct"], 0.0)

    def test_an_undated_key_event_only_takes_what_dated_key_events_left(self):
        key = [event("Repair work completed", "repair", "2026-03-10"),
               event("Repair work started", "repair", None, flags=["contradiction"])]
        model = [event("Repair work completed", "repair", "2026-03-10")]
        result = score(key, model)
        self.assertEqual((len(result["exact"]), len(result["missed"])), (1, 1))
        self.assertIsNone(result["missed"][0]["event_date"])


class FlagRecallTests(unittest.TestCase):
    def test_none_when_the_key_has_no_flagged_event(self):
        result = score([event("payment issued")], [event("payment issued")])
        self.assertIsNone(flag_recall(result, "contradiction"))
        self.assertIsNone(metrics(result)["gap_recall"])

    def test_counts_matched_and_flagged_against_every_flagged_key_event(self):
        key = [event("payment issued", flags=["contradiction"]),
               event("roof inspected", "inspection", "2026-03-10", flags=["contradiction"]),
               event("estimate written", "estimate", "2026-04-01", flags=["contradiction"])]  # missed entirely
        model = [event("payment issued", flags=["contradiction"]),
                 event("roof inspected", "inspection", "2026-03-10")]  # matched, not flagged
        result = score(key, model)
        self.assertAlmostEqual(metrics(result)["contradiction_recall"], 1 / 3)


class BreakdownTests(unittest.TestCase):
    def test_tables_by_line_of_business_and_prompt(self):
        row = {"recall": 1.0, "reachable_recall": 1.0, "precision": 0.5, "f1": 0.67, "date_acc": 1.0,
               "type_acc": 1.0, "evidence_acc": 1.0, "hallucination": 0.5, "contradiction_recall": None,
               "gap_recall": None, "level": 2, "line_of_business": "Homeowners", "prompt_version": "extract_v3",
               "model": "test/model", "case": "b/c"}
        rows = {("run", 2): [row], ("run", "all"): [row], ("run", "lob", "Homeowners"): [row]}
        text = markdown(["run"], rows, [])
        self.assertIn("## By line of business", text)
        self.assertIn("| Homeowners | run | 1 | 100% |", text)
        self.assertIn("| run | extract_v3 | test/model | 1 |", text)
        self.assertIn("| - | - |", text)  # no flagged key events: shown as "-", not 0%


class OtherKeysTests(unittest.TestCase):
    """compare_runs --keys / --batches: score against another copy of the answer keys."""

    def write(self, root, *parts, data):
        import json
        path = root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def key(self, summary, event_date):
        return {"case_id": "case-1", "level": 3, "line_of_business": "Homeowners",
                "events": [dict(event(summary, "inspection", event_date), event_id="evt-k")]}

    def test_other_keys_and_batch_filter(self):
        import tempfile
        from pathlib import Path
        from eval.compare_runs import collect

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            timeline = {"events": [event("Roof inspected.", "inspection", "2026-03-09")]}
            for batch in ("level_3_packet_b", "level_2_packet_a"):
                self.write(root, "runs", batch, "r1", "Case 1", "timeline.json", data=timeline)
                # the AO key dates every event on the last document's date; the repaired one doesn't
                self.write(root, "data", batch, "Case 1", "ground_truth.json", data=self.key("Roof inspected.", "2026-04-30"))
                self.write(root, "fixed", batch, "Case 1", "ground_truth.json", data=self.key("Roof inspected.", "2026-03-09"))

            def scored(keys, batches="*"):
                rows, missing = collect(["r1"], keys=root / keys, batches=batches, runs=root / "runs", data=root / "data")
                return rows[("r1", "all")], missing

            ao, _ = scored("data")
            fixed, missing = scored("fixed", "level_3_*")
            self.assertEqual(len(ao), 2)
            self.assertEqual([r["case"] for r in fixed], ["level_3_packet_b/Case 1"])
            self.assertEqual(missing, [])
            self.assertEqual(fixed[0]["date_acc"], 1.0)
            self.assertLess(ao[0]["date_acc"] or 0.0, 1.0)

    def test_two_key_folders_with_the_same_name_do_not_overwrite_one_report(self):
        import contextlib
        import io
        import tempfile
        from pathlib import Path
        from unittest import mock
        from eval import compare_runs

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keys = [root / "one" / "keys", root / "two" / "keys"]
            for folder in keys:
                folder.mkdir(parents=True)
            out = root / "eval"
            for folder in keys:
                with mock.patch.object(compare_runs, "OUT", out), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(compare_runs.main(["r1", "--keys", str(folder)]), 0)
            names = sorted(p.name for p in out.iterdir())
        self.assertEqual(len(names), 2)
        self.assertTrue(all(name.endswith(".md") for name in names))

    def test_note_on_the_report(self):
        row = {"recall": 1.0, "reachable_recall": 1.0, "precision": 1.0, "f1": 1.0, "date_acc": 1.0,
               "type_acc": 1.0, "evidence_acc": 1.0, "hallucination": 0.0, "contradiction_recall": None,
               "gap_recall": None, "level": 3, "line_of_business": "x", "prompt_version": "p", "model": "m",
               "case": "b/c"}
        text = markdown(["run"], {("run", 3): [row], ("run", "all"): [row]}, [], "Scored against `fixed`.")
        self.assertIn("Scored against `fixed`.", text.splitlines()[2])


if __name__ == "__main__":
    unittest.main()
