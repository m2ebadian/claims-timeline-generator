# Tests for keeping the anchor's evidence on events whose date came from a caller-supplied link.

import unittest
from datetime import date, datetime, timezone

from timeline_pipeline.assembly import CandidateLink, assemble_timeline
from timeline_pipeline.assembly.report import AssemblyReport
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    DateBasis,
    ExtractedEvent,
    Flag,
    PageRange,
    Timeline,
)

CASE_ID = "case-1"
STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
DOC_DATE = date(2026, 3, 20)
INSPECTED = "Vehicle inspected on March 3, 2026."
LOOKED = "Vehicle looked at on March 3, 2026."
REPAIRS = "Repairs began seven days after the inspection."
HEADER = "Header line of this document. "


def explicit(excerpt, summary, event_type="inspection", event_date="2026-03-03", precision="day"):
    return ExtractedEvent(
        summary=summary, event_type=event_type, date_text=excerpt, event_date=event_date,
        date_precision=precision, date_basis="explicit", excerpt=excerpt,
    )


def linked_repairs(excerpt=REPAIRS, summary="Repairs began.", offset=7):
    return ExtractedEvent(
        summary=summary, event_type="repair", date_text="seven days after the inspection", event_date=None,
        date_precision="day", date_basis="relative",
        relative={"offset_days": offset, "anchor": "the inspection"}, excerpt=excerpt,
    )


def make_input(documents):
    # documents is {artifact_id: (excerpt in the text, [events])}, in case order
    artifacts = []
    extractions = {}
    report = ExtractionReport(case_id=CASE_ID, model="test/model", prompt_version="extract_v3")

    for artifact_id, (body, events) in documents.items():
        text = HEADER + body
        pages = (PageRange(page_number=1, char_start=0, char_end=len(text)),)
        artifacts.append(Artifact(
            artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=text, pages=pages,
        ))
        extractions[artifact_id] = ArtifactExtraction(artifact_date=DOC_DATE, events=events)
        report.add(ArtifactExtractionResult(
            artifact_id=artifact_id, filename=f"{artifact_id}.txt", status="extracted", events=len(events),
        ))

    return Case(case_id=CASE_ID, artifacts=tuple(artifacts)), ExtractionRun(report=report, extractions=extractions)


def assemble(documents, pairs=None):
    case, run = make_input(documents)
    links = None
    if pairs is not None:
        links = [CandidateLink(dependent, anchor) for dependent, anchor in pairs]
    return case, assemble_timeline(case, run, STAMP, links)


def by_summary(assembled, summary):
    return [event for event in assembled.timeline.events if event.summary == summary][0]


def link_for(assembled, event):
    return [item for item in assembled.report.event_links if item.event_id == event.event_id][0]


def assert_evidence_points_at_text(test, case, event):
    texts = {artifact.artifact_id: artifact.text for artifact in case.artifacts}
    for evidence in event.evidence:
        test.assertEqual(texts[evidence.artifact_id][evidence.char_start:evidence.char_end], evidence.excerpt)


class SeparateLinkedEventTests(unittest.TestCase):
    documents = {
        "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
        "art-dep": (REPAIRS, [linked_repairs()]),
    }

    def setUp(self):
        self.case, self.assembled = assemble(self.documents, [(1, 0)])
        self.event = by_summary(self.assembled, "Repairs began.")
        self.anchor_event = by_summary(self.assembled, "Vehicle inspected.")

    def test_both_sources_are_kept_with_the_dependent_first(self):
        self.assertEqual([item.artifact_id for item in self.event.evidence], ["art-dep", "art-anchor"])
        self.assertEqual(self.event.evidence[0].excerpt, REPAIRS)
        self.assertEqual(self.event.evidence[1].excerpt, INSPECTED)

    def test_both_excerpts_have_correct_offsets(self):
        self.assertEqual(self.event.evidence[0].char_start, len(HEADER))
        self.assertEqual(self.event.evidence[1].char_start, len(HEADER))
        assert_evidence_points_at_text(self, self.case, self.event)

    def test_primary_source_is_unchanged(self):
        self.assertEqual(self.event.source, "art-dep")
        self.assertEqual(self.event.source_excerpt, REPAIRS)
        self.assertEqual(self.event.date_basis, DateBasis.CROSS_ARTIFACT)

    def test_anchor_keeps_its_own_event(self):
        self.assertEqual(len(self.assembled.timeline.events), 2)
        self.assertEqual([item.artifact_id for item in self.anchor_event.evidence], ["art-anchor"])
        self.assertEqual(self.anchor_event.source, "art-anchor")

    def test_nothing_is_marked_as_merged(self):
        self.assertNotIn(Flag.MERGED_DUPLICATE, self.event.flags)
        self.assertNotIn(Flag.MERGED_DUPLICATE, self.anchor_event.flags)
        self.assertEqual(self.assembled.report.merges, [])

    def test_confidence_is_not_raised_by_the_anchor(self):
        self.assertEqual(self.event.confidence, 0.50)
        self.assertEqual(self.anchor_event.confidence, 0.80)

    def test_event_ids_do_not_change(self):
        _, without_links = assemble(self.documents)

        self.assertEqual(self.event.event_id, by_summary(without_links, "Repairs began.").event_id)
        self.assertEqual(self.anchor_event.event_id, by_summary(without_links, "Vehicle inspected.").event_id)

    def test_report_keeps_anchors_apart_from_members(self):
        link = link_for(self.assembled, self.event)

        self.assertEqual(link.candidate_indexes, [1])
        self.assertEqual(link.anchor_candidate_indexes, [0])
        self.assertEqual(link_for(self.assembled, self.anchor_event).anchor_candidate_indexes, [])

    def test_report_still_says_links_are_unverified(self):
        self.assertIn("not automatically verified", self.assembled.report.date_links_note)

    def test_json_round_trip(self):
        timeline = self.assembled.timeline
        report = self.assembled.report

        self.assertEqual(Timeline.model_validate_json(timeline.model_dump_json()), timeline)
        self.assertEqual(AssemblyReport.model_validate_json(report.model_dump_json()), report)


class MergedLinkedEventTests(unittest.TestCase):
    def assemble_merged(self):
        documents = {
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-dep": (REPAIRS, [linked_repairs()]),
            "art-other": (REPAIRS, [explicit(REPAIRS, "Repairs began.", "repair", "2026-03-10")]),
        }
        return assemble(documents, [(1, 0)])

    def test_merged_event_keeps_members_then_anchor(self):
        case, assembled = self.assemble_merged()
        event = by_summary(assembled, "Repairs began.")

        self.assertIn(Flag.MERGED_DUPLICATE, event.flags)
        self.assertEqual([item.artifact_id for item in event.evidence], ["art-other", "art-dep", "art-anchor"])
        assert_evidence_points_at_text(self, case, event)

    def test_primary_is_still_chosen_from_the_members(self):
        _, assembled = self.assemble_merged()
        event = by_summary(assembled, "Repairs began.")

        self.assertEqual(event.source, "art-other")
        self.assertEqual(event.date_basis, DateBasis.EXPLICIT)

    def test_merged_confidence_is_unchanged(self):
        _, assembled = self.assemble_merged()
        event = by_summary(assembled, "Repairs began.")

        self.assertEqual(event.confidence, assembled.report.merges[0].confidence.score)
        self.assertEqual(event.confidence, 0.50)

    def test_anchor_is_not_a_member_of_the_merge(self):
        _, assembled = self.assemble_merged()
        event = by_summary(assembled, "Repairs began.")
        link = link_for(assembled, event)

        self.assertEqual(link.candidate_indexes, [1, 2])
        self.assertEqual(link.anchor_candidate_indexes, [0])
        self.assertEqual(len(assembled.timeline.events), 2)
        self.assertNotIn(Flag.MERGED_DUPLICATE, by_summary(assembled, "Vehicle inspected.").flags)

    def test_same_anchor_for_two_members_is_listed_once(self):
        _, assembled = assemble({
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-b": (REPAIRS, [linked_repairs()]),
            "art-c": (REPAIRS, [linked_repairs()]),
        }, [(1, 0), (2, 0)])
        event = by_summary(assembled, "Repairs began.")

        self.assertEqual([item.artifact_id for item in event.evidence], ["art-b", "art-c", "art-anchor"])
        self.assertEqual(link_for(assembled, event).anchor_candidate_indexes, [0])

    def test_different_anchors_sort_the_same_in_any_case_order(self):
        forward = {
            "art-a1": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-a2": (LOOKED, [explicit(LOOKED, "Vehicle looked at.")]),
            "art-b": (REPAIRS, [linked_repairs()]),
            "art-c": (REPAIRS, [linked_repairs()]),
        }
        backward = {key: forward[key] for key in ["art-c", "art-b", "art-a2", "art-a1"]}

        _, first = assemble(forward, [(2, 0), (3, 1)])
        _, second = assemble(backward, [(1, 3), (0, 2)])

        first_event = by_summary(first, "Repairs began.")
        second_event = by_summary(second, "Repairs began.")

        self.assertEqual([item.artifact_id for item in first_event.evidence], ["art-b", "art-c", "art-a1", "art-a2"])
        self.assertEqual(first_event.evidence, second_event.evidence)


class FailedLinkTests(unittest.TestCase):
    def assert_no_anchor_evidence(self, documents, pairs, dependent_summary="Repairs began."):
        _, assembled = assemble(documents, pairs)
        event = by_summary(assembled, dependent_summary)

        self.assertEqual(len(event.evidence), 1)
        self.assertEqual(link_for(assembled, event).anchor_candidate_indexes, [])

    def test_ambiguous_anchors(self):
        self.assert_no_anchor_evidence({
            "art-a1": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-a2": (LOOKED, [explicit(LOOKED, "Vehicle looked at.")]),
            "art-dep": (REPAIRS, [linked_repairs()]),
        }, [(2, 0), (2, 1)])

    def test_invalid_link(self):
        self.assert_no_anchor_evidence({
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-dep": (REPAIRS, [linked_repairs()]),
        }, [(1, 99)])

    def test_unusable_anchor(self):
        self.assert_no_anchor_evidence({
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.", event_date="2026-03-01", precision="month")]),
            "art-dep": (REPAIRS, [linked_repairs()]),
        }, [(1, 0)])

    def test_failed_date_arithmetic(self):
        self.assert_no_anchor_evidence({
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-dep": (REPAIRS, [linked_repairs(offset=5000)]),
        }, [(1, 0)])

    def test_already_resolved_dependent(self):
        self.assert_no_anchor_evidence({
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-dep": (REPAIRS, [explicit(REPAIRS, "Repairs began.", "repair", "2026-03-10")]),
        }, [(1, 0)])

    def test_no_links(self):
        self.assert_no_anchor_evidence({
            "art-anchor": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-dep": (REPAIRS, [linked_repairs()]),
        }, None)


if __name__ == "__main__":
    unittest.main()
