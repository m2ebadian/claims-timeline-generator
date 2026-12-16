"""Scoring rules of eval/extraction_check.py, offline (no model, no data/v1)."""

import unittest
from datetime import date

from eval.extraction_check import excerpt_grounded, expected_date, find_cases, score_case
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    GroundTruth,
    GroundTruthEvent,
    PageRange,
)

CASE_ID = "case-00000000000000000000000000000001"


def artifact(text: str, filename: str, needs_ocr: bool = False) -> Artifact:
    return Artifact(
        case_id=CASE_ID, filename=filename, text=text, needs_ocr=needs_ocr,
        pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),),
    )


def gt_event(event_id, event_type, event_date, artifacts, *, basis="explicit",
             artifact_date=None, chain=None) -> GroundTruthEvent:
    return GroundTruthEvent.model_validate({
        "event_id": event_id,
        "event_date": event_date,
        "date_precision": "day" if event_date else "unknown",
        "date_basis": basis,
        "event_type": event_type,
        "summary": f"{event_type} event",
        "source": artifacts[0].artifact_id,
        "artifact_date": artifact_date,
        "evidence": [{"artifact_id": a.artifact_id, "artifact_date": artifact_date} for a in artifacts],
        "dependency_chain": chain,
    })


def extraction(artifact_date, *events) -> ArtifactExtraction:
    return ArtifactExtraction.model_validate({"artifact_date": artifact_date, "events": list(events)})


def ev(event_type, event_date=None, *, excerpt="x", relative=None):
    out = {
        "summary": "s", "event_type": event_type, "date_text": None, "excerpt": excerpt,
        "event_date": event_date,
        "date_precision": "day" if event_date or relative else "unknown",
        "date_basis": "explicit" if event_date else ("relative" if relative else "unknown"),
    }
    if relative:
        out["relative"] = {"offset_days": relative, "anchor": "artifact_date"}
    return out


class GroundingTests(unittest.TestCase):
    def test_whitespace_and_typographic_quotes_are_normalized(self):
        text = "Adjuster noted:\n  “Roof   damaged” — see photos."
        self.assertTrue(excerpt_grounded('"Roof damaged" - see photos.', text))

    def test_paraphrase_is_not_grounded(self):
        self.assertFalse(excerpt_grounded("The roof was damaged.", "Roof damaged on 03/02."))

    def test_empty_excerpt_is_not_grounded(self):
        self.assertFalse(excerpt_grounded("   ", "anything"))


class ExpectedDateTests(unittest.TestCase):
    a = artifact("t", "a.txt")

    def test_level_2_uses_event_date(self):
        e = gt_event("g1", "loss", "2026-01-10", [self.a])
        self.assertEqual(expected_date(e, 2), date(2026, 1, 10))

    def test_level_3_derives_date_from_chain_not_event_date(self):
        e = gt_event("g1", "other", "2026-03-27", [self.a], basis="relative",
                     chain="one week ago (anchor 2026-03-23)")
        self.assertEqual(expected_date(e, 3), date(2026, 3, 16))

    def test_level_3_without_chain_has_no_scorable_date(self):
        e = gt_event("g1", "loss", "2026-03-27", [self.a], basis="referenced")
        self.assertIsNone(expected_date(e, 3))


class ScoreCaseTests(unittest.TestCase):
    def setUp(self):
        self.letter = artifact("Loss on 01/10/2026. Inspected two days ago.", "letter.txt")
        self.photo = artifact("", "photo.jpg", needs_ocr=True)
        self.case = Case(case_id=CASE_ID, artifacts=(self.letter, self.photo))

    def truth(self, *events, level=2):
        return GroundTruth(case_id=CASE_ID, level=level, events=list(events))

    def test_type_and_date_hit(self):
        truth = self.truth(gt_event("g1", "loss", "2026-01-10", [self.letter], artifact_date="2026-01-20"))
        ex = {self.letter.artifact_id: extraction("2026-01-20", ev("loss", "2026-01-10", excerpt="Loss on 01/10/2026."))}
        s = score_case("c", self.case, truth, ex)
        self.assertEqual((s.reachable, s.type_hits, s.date_scorable, s.date_hits), (1, 1, 1, 1))
        self.assertEqual((s.artifact_date_hits, s.grounded, s.extra), (1, 1, 0))
        self.assertEqual(s.misses, [])

    def test_relative_date_resolves_against_artifact_date(self):
        truth = self.truth(gt_event("g1", "inspection", "2026-01-18", [self.letter]))
        ex = {self.letter.artifact_id: extraction("2026-01-20", ev("inspection", relative=-2))}
        self.assertEqual(score_case("c", self.case, truth, ex).date_hits, 1)

    def test_right_date_wrong_type_is_a_type_miss_but_date_found_any_type(self):
        truth = self.truth(gt_event("g1", "estimate", "2026-01-10", [self.letter]))
        ex = {self.letter.artifact_id: extraction(None, ev("repair", "2026-01-10"))}
        s = score_case("c", self.case, truth, ex)
        self.assertEqual((s.type_hits, s.date_hits, s.date_any_type_hits, s.extra), (0, 0, 1, 1))
        self.assertEqual(s.misses[0]["miss"], "type")

    def test_event_cited_only_by_ocr_artifact_is_unreachable(self):
        truth = self.truth(gt_event("g1", "payment", "2026-01-30", [self.photo]))
        s = score_case("c", self.case, truth, {})
        self.assertEqual((s.gt_events, s.reachable, s.misses), (1, 0, []))

    def test_failed_artifact_counts_as_a_miss(self):
        truth = self.truth(gt_event("g1", "loss", "2026-01-10", [self.letter]))
        s = score_case("c", self.case, truth, {}, failed={self.letter.artifact_id})
        self.assertEqual((s.reachable, s.type_hits, s.failed_artifacts), (1, 0, 1))
        self.assertEqual(s.misses[0]["failed_artifacts"], ["letter.txt"])

    def test_cross_artifact_dates_are_scored_separately(self):
        truth = self.truth(gt_event("g1", "repair", "2026-01-16", [self.letter], basis="cross_artifact"))
        ex = {self.letter.artifact_id: extraction(None, ev("repair"))}
        s = score_case("c", self.case, truth, ex)
        self.assertEqual((s.date_scorable, s.cross_scorable, s.cross_hits), (0, 1, 0))
        self.assertEqual(s.misses[0]["miss"], "cross_date")

    def test_undated_extracted_event_of_right_type_is_not_extra(self):
        truth = self.truth(gt_event("g1", "loss", "2026-01-10", [self.letter]))
        ex = {self.letter.artifact_id: extraction(None, ev("loss"), ev("contact", "2026-01-12"))}
        s = score_case("c", self.case, truth, ex)
        self.assertEqual((s.extracted, s.extra), (2, 1))
        self.assertEqual(s.extras[0]["type"], "contact")


class FindCasesTests(unittest.TestCase):
    def test_single_case_folder_and_batch_filter(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for batch, case in [("level_2_packet_a", "P1"), ("level_3_packet_b", "P2")]:
                (root / batch / case).mkdir(parents=True)
                (root / batch / case / "ground_truth.json").write_text("{}")
            self.assertEqual(len(find_cases(root, None)), 2)
            self.assertEqual([c.name for c in find_cases(root, {"level_3_packet_b"})], ["P2"])
            self.assertEqual(find_cases(root / "level_2_packet_a" / "P1", None), [root / "level_2_packet_a" / "P1"])


if __name__ == "__main__":
    unittest.main()
