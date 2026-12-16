# eval/extra_events.py (#21) and eval/label_mismatches.py (#22): small saved runs and keys in a temp folder.

import json
import tempfile
import unittest
from pathlib import Path

from eval.extra_events import OTHER, REPEAT, collect as collect_extras, group_of, markdown as extras_markdown
from eval.label_mismatches import collect as collect_labels, markdown as labels_markdown


def event(summary, event_type, event_date, source="doc1"):
    return {"event_id": summary, "summary": summary, "event_type": event_type, "event_date": event_date,
            "source": source, "evidence": [{"artifact_id": source}]}


def write_case(root, batch, case, key, ours, run="run_x"):
    keys, runs = root / "data", root / "runs"
    (keys / batch / case).mkdir(parents=True, exist_ok=True)
    (keys / batch / case / "ground_truth.json").write_text(json.dumps({"events": key}), encoding="utf-8")
    (runs / batch / run / case).mkdir(parents=True, exist_ok=True)
    (runs / batch / run / case / "timeline.json").write_text(json.dumps({"events": ours}), encoding="utf-8")
    return keys, runs


class ExtraEventTests(unittest.TestCase):
    def test_groups(self):
        matched = [event("Repairs were completed at the shop.", "repair", "2026-03-10")]
        self.assertEqual(group_of(event("Repairs were completed.", "repair", None), matched), REPEAT)
        self.assertEqual(group_of(event("Repairs were completed.", "repair", "2026-03-12"), matched),
                         OTHER)  # another day: not a repeat
        self.assertEqual(group_of(event("The car was towed to the shop.", "other", "2026-03-01")), "tow and storage")
        self.assertEqual(group_of(event("EMS evaluated the driver.", "other", "2026-03-01")),
                         "medical (EMS, ER, doctor visits, pain)")
        self.assertEqual(group_of(event("Officer Lee issued a citation.", "other", "2026-03-01")), "police and citations")

    def test_precision_if_dropped(self):
        key = [event("Loss occurred.", "loss", "2026-03-01"), event("Payment issued.", "payment", "2026-03-20")]
        ours = key + [event("The car was towed.", "other", "2026-03-01"),
                      event("Payment issued.", "payment", None)]  # an undated repeat
        with tempfile.TemporaryDirectory() as folder:
            keys, runs = write_case(Path(folder), "level_1", "Claim A", key, ours)
            result = collect_extras("run_x", ["level_1"], runs=runs, data=keys)
        self.assertEqual((result["matched"], result["model"]), (2, 4))
        self.assertEqual({k: len(v) for k, v in result["extras"].items()}, {"tow and storage": 1, REPEAT: 1})
        text = extras_markdown("run_x", ["level_1"], result)
        self.assertIn("Precision 50% (pooled)", text)
        self.assertIn("| tow and storage | 1 | 1 / 0 | 67% (+17 pts)", text)
        self.assertIn("Every group except the repeats dropped (1 events): 67%.", text)

    def test_all_events_extra_does_not_divide_by_zero(self):
        key = [event("Loss occurred.", "loss", "2026-03-01")]
        ours = [event("The car was towed.", "other", "2026-03-02")]  # nothing matches the key
        with tempfile.TemporaryDirectory() as folder:
            keys, runs = write_case(Path(folder), "level_1", "Claim A", key, ours)
            result = collect_extras("run_x", ["level_1"], runs=runs, data=keys)
        text = extras_markdown("run_x", ["level_1"], result)
        self.assertIn("| tow and storage | 1 | 1 / 0 | - |", text)


class LabelMismatchTests(unittest.TestCase):
    def test_real_disagreements_and_filing_notes_are_apart(self):
        key = [event("liability review", "decision", "2026-03-30"), event("stove fire", "loss", "2026-03-02")]
        ours = [event("A liability review occurred.", "other", "2026-03-30"),
                event("Documentation was received and filed.", "contact", "2026-03-02")]
        with tempfile.TemporaryDirectory() as folder:
            keys, runs = write_case(Path(folder), "level_3_packet_b", "Packet 1", key, ours)
            result = collect_labels("run_x", keys=keys, runs=runs)
        self.assertEqual(list(result["labels"]), ["liability review"])
        self.assertEqual([k["summary"] for _, k, _ in result["filler"]], ["stove fire"])
        text = labels_markdown("run_x", result)
        self.assertIn("| liability review | 1 | decision | other |", text)
        self.assertIn("- Packet 1: stove fire (loss)", text)


if __name__ == "__main__":
    unittest.main()
