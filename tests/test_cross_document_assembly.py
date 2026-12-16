# End-to-end scripted test for caller-supplied date links. No model calls.

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from timeline_pipeline.assembly import CandidateLink, LinkStatus, ReasonCode, assemble_timeline
from timeline_pipeline.assembly.report import AssemblyReport
from timeline_pipeline.extraction import LLMResponse, extract_case
from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.schema import DateBasis, Flag, load_timeline

STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
DOC_DATE = "2026-03-20"

FIRST_INSPECTION = 0
SECOND_INSPECTION = 1
REPAIRS = 2
RENTAL = 3
TOW_BILL = 4
FILE_REVIEW = 5
LETTER = 6

LINKS = [
    CandidateLink(REPAIRS, FIRST_INSPECTION),
    CandidateLink(RENTAL, FIRST_INSPECTION),
    CandidateLink(RENTAL, SECOND_INSPECTION),
    CandidateLink(TOW_BILL, FILE_REVIEW),
    CandidateLink(LETTER, FIRST_INSPECTION),
]


def explicit(summary, event_type, excerpt, event_date, precision="day"):
    return {
        "summary": summary, "event_type": event_type, "date_text": event_date, "event_date": event_date,
        "date_precision": precision, "date_basis": "explicit", "excerpt": excerpt,
    }


def relative(summary, event_type, excerpt, offset, anchor="the inspection"):
    return {
        "summary": summary, "event_type": event_type, "date_text": excerpt, "event_date": None,
        "date_precision": "day", "date_basis": "relative",
        "relative": {"offset_days": offset, "anchor": anchor}, "excerpt": excerpt,
    }


DOCUMENTS = {
    "a_inspection.txt": ("Vehicle inspected on March 3, 2026.", DOC_DATE, lambda text: explicit(
        "Vehicle inspected.", "inspection", text, "2026-03-03")),
    "b_inspection.txt": ("Second look at the car on March 6, 2026.", DOC_DATE, lambda text: explicit(
        "Vehicle looked at again.", "inspection", text, "2026-03-06")),
    "c_repairs.txt": ("Repairs began seven days after the inspection.", DOC_DATE, lambda text: relative(
        "Repairs began.", "repair", text, 7)),
    "d_rental.txt": ("Rental returned three days after the inspection.", DOC_DATE, lambda text: relative(
        "Rental returned.", "other", text, 3)),
    "e_tow_bill.txt": ("Tow bill paid two days after the review.", DOC_DATE, lambda text: relative(
        "Tow bill paid.", "payment", text, 2, "the review")),
    "f_review.txt": ("File reviewed in March 2026.", DOC_DATE, lambda text: explicit(
        "File reviewed.", "decision", text, "2026-03-01", "month")),
    "g_letter.txt": ("Letter sent four days after the inspection.", None, lambda text: relative(
        "Letter sent.", "contact", text, 4)),
}


class ScriptedClient:
    model = "scripted/test"
    temperature = 0.0
    max_tokens = 1000

    def complete(self, messages, response_schema, schema_name):
        filename = messages[1]["content"].split("\n")[0][len("DOCUMENT: "):]
        text, artifact_date, make_event = DOCUMENTS[filename]
        content = json.dumps({"artifact_date": artifact_date, "events": [make_event(text)]})
        return LLMResponse(content=content, model=self.model)


def build_input():
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        for filename, (text, _, _) in DOCUMENTS.items():
            (folder / filename).write_text(text, encoding="utf-8")
        case, _ = ingest_case(folder, batch_key="links_test", case_key="claim_1")

    return case, extract_case(case, ScriptedClient())


class LinkedAssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case, cls.run_input = build_input()
        cls.assembled = assemble_timeline(cls.case, cls.run_input, STAMP, LINKS)
        cls.timeline = cls.assembled.timeline
        cls.report = cls.assembled.report

    def event_for(self, candidate_index):
        for link in self.report.event_links:
            if link.candidate_indexes == [candidate_index]:
                return [event for event in self.timeline.events if event.event_id == link.event_id][0]
        self.fail(f"no event for candidate {candidate_index}")

    def resolution_for(self, candidate_index):
        return [item for item in self.report.date_link_resolutions if item.dependent_index == candidate_index][0]

    def score_for(self, candidate_index):
        return self.report.candidate_scores[candidate_index]

    def unresolved_indexes(self):
        return [item.candidate.candidate_index for item in self.report.unresolved_dates]

    def test_successful_link_sets_the_date_and_basis(self):
        event = self.event_for(REPAIRS)

        self.assertEqual(event.event_date, date(2026, 3, 10))
        self.assertEqual(event.date_basis, DateBasis.CROSS_ARTIFACT)
        self.assertEqual(event.date_text, "Repairs began seven days after the inspection.")
        self.assertEqual(event.artifact_date, date(2026, 3, 20))
        self.assertNotIn(Flag.UNDATED, event.flags)
        self.assertEqual(event.evidence[0].char_start, 0)

    def test_successful_link_leaves_unresolved_dates(self):
        self.assertNotIn(REPAIRS, self.unresolved_indexes())
        self.assertNotIn(LETTER, self.unresolved_indexes())

    def test_successful_link_gets_the_cross_artifact_cap(self):
        score = self.score_for(REPAIRS)

        self.assertEqual(self.event_for(REPAIRS).confidence, 0.50)
        self.assertEqual(score.score, 0.50)
        self.assertIn(ReasonCode.DATE_CROSS_ARTIFACT, [reason.code for reason in score.reasons])

    def test_missing_document_date_is_kept_on_a_linked_event(self):
        event = self.event_for(LETTER)

        self.assertEqual(event.event_date, date(2026, 3, 7))
        self.assertIsNone(event.artifact_date)
        self.assertIn(Flag.MISSING_ARTIFACT_DATE, event.flags)
        self.assertNotIn(Flag.UNDATED, event.flags)
        self.assertEqual(event.confidence, 0.45)

    def test_ambiguous_anchors_stay_unresolved(self):
        event = self.event_for(RENTAL)
        resolution = self.resolution_for(RENTAL)

        self.assertIsNone(event.event_date)
        self.assertIn(Flag.UNDATED, event.flags)
        self.assertIn(RENTAL, self.unresolved_indexes())
        self.assertEqual(event.confidence, 0.40)
        self.assertEqual(resolution.status, LinkStatus.AMBIGUOUS_ANCHORS)
        self.assertEqual(resolution.anchor_indexes, [FIRST_INSPECTION, SECOND_INSPECTION])

    def test_unusable_anchor_stays_unresolved(self):
        event = self.event_for(TOW_BILL)
        resolution = self.resolution_for(TOW_BILL)

        self.assertIsNone(event.event_date)
        self.assertEqual(event.date_basis, DateBasis.RELATIVE)
        self.assertIn(Flag.UNDATED, event.flags)
        self.assertIn(TOW_BILL, self.unresolved_indexes())
        self.assertEqual(resolution.status, LinkStatus.ANCHOR_NOT_USABLE)
        self.assertIn("exact to the day", resolution.reason)

    def test_report_records_the_anchor(self):
        resolution = self.resolution_for(REPAIRS)
        artifact_ids = [artifact.artifact_id for artifact in self.case.artifacts]

        self.assertEqual(resolution.status, LinkStatus.RESOLVED)
        self.assertEqual(resolution.anchor_indexes, [FIRST_INSPECTION])
        self.assertEqual(resolution.anchor_artifact_id, artifact_ids[FIRST_INSPECTION])
        self.assertEqual(resolution.anchor_date, date(2026, 3, 3))
        self.assertEqual(resolution.offset_days, 7)

    def test_report_says_links_are_caller_supplied(self):
        self.assertIn("supplied by the caller", self.report.date_links_note)
        self.assertIn("not automatically verified", self.report.date_links_note)
        self.assertIn("caller-supplied date links, not verified: 4", self.report.summary())

    def test_events_are_sorted_with_undated_last(self):
        dates = [event.event_date for event in self.timeline.events]
        known = [item for item in dates if item is not None]

        self.assertEqual(known, sorted(known))
        self.assertEqual(len(known), 5)
        self.assertEqual(dates[len(known):], [None, None])
        self.assertLess(
            [event.summary for event in self.timeline.events].index("Letter sent."),
            [event.summary for event in self.timeline.events].index("Repairs began."),
        )

    def test_every_event_links_to_the_right_candidate(self):
        self.assertEqual(
            [link.event_id for link in self.report.event_links],
            [event.event_id for event in self.timeline.events],
        )

        linked = sorted(index for link in self.report.event_links for index in link.candidate_indexes)
        self.assertEqual(linked, list(range(7)))

        for link in self.report.event_links:
            event = [item for item in self.timeline.events if item.event_id == link.event_id][0]
            self.assertEqual(self.report.candidate_scores[link.candidate_indexes[0]].score, event.confidence)
            self.assertEqual(link.primary_artifact_id, event.source)

    def test_saved_json_round_trips(self):
        with tempfile.TemporaryDirectory() as temporary:
            timeline_path = Path(temporary) / "timeline.json"
            report_path = Path(temporary) / "assembly_report.json"
            timeline_path.write_text(self.timeline.model_dump_json(indent=2), encoding="utf-8")
            report_path.write_text(self.report.model_dump_json(indent=2), encoding="utf-8")

            self.assertEqual(load_timeline(timeline_path), self.timeline)
            loaded = AssemblyReport.model_validate_json(report_path.read_text(encoding="utf-8"))
            payload = json.loads(report_path.read_text(encoding="utf-8"))

        self.assertEqual(loaded, self.report)
        self.assertEqual(
            sorted(item["status"] for item in payload["date_link_resolutions"]),
            ["ambiguous_anchors", "anchor_not_usable", "resolved", "resolved"],
        )
        self.assertIn("not automatically verified", payload["date_links_note"])


class NoLinksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case, cls.run_input = build_input()
        cls.without = assemble_timeline(cls.case, cls.run_input, STAMP)

    def test_none_and_empty_links_match_the_default(self):
        self.assertEqual(assemble_timeline(self.case, self.run_input, STAMP, None), self.without)
        self.assertEqual(assemble_timeline(self.case, self.run_input, STAMP, []), self.without)

    def test_relative_events_stay_unresolved(self):
        indexes = [item.candidate.candidate_index for item in self.without.report.unresolved_dates]

        self.assertEqual(indexes, [REPAIRS, RENTAL, TOW_BILL, LETTER])
        self.assertEqual(self.without.report.date_link_resolutions, [])

    def test_no_event_is_cross_artifact(self):
        for event in self.without.timeline.events:
            self.assertNotEqual(event.date_basis, DateBasis.CROSS_ARTIFACT)

    def test_summary_does_not_mention_links(self):
        self.assertNotIn("date links", self.without.report.summary())


class InputTests(unittest.TestCase):
    def test_bad_link_is_reported_not_raised(self):
        case, run_input = build_input()
        report = assemble_timeline(case, run_input, STAMP, [CandidateLink(REPAIRS, 99)]).report

        self.assertEqual(report.date_link_resolutions[0].status, LinkStatus.INVALID_LINK)
        self.assertIn(REPAIRS, [item.candidate.candidate_index for item in report.unresolved_dates])

    def test_inputs_are_not_changed(self):
        case, run_input = build_input()
        case_before = case.model_dump()
        extractions_before = {key: value.model_dump() for key, value in run_input.extractions.items()}
        links = list(LINKS)

        assemble_timeline(case, run_input, STAMP, links)

        self.assertEqual(case.model_dump(), case_before)
        self.assertEqual({key: value.model_dump() for key, value in run_input.extractions.items()}, extractions_before)
        self.assertEqual(links, LINKS)


if __name__ == "__main__":
    unittest.main()
