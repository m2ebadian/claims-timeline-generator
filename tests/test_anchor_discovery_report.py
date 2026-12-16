# Anchor discovery shows up in the report but must never change a date, event id or score.

import json
import unittest
from datetime import date, datetime, timezone
from unittest import mock

from timeline_pipeline.assembly import CandidateLink, DiscoveryStatus, assemble_timeline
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
)

CASE_ID = "case-1"
STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
DOC_DATE = date(2026, 3, 20)
INSPECTED = "Vehicle inspected on March 3, 2026."
REPAIRS = "Repairs began seven days after the inspection."
NOTICE = "Notice sent two days after the meeting."
PAID = "Payment issued on March 4, 2026."

INSPECTION_INDEX = 0
REPAIRS_INDEX = 1


def explicit(excerpt, summary, event_type="inspection", event_date="2026-03-03"):
    return ExtractedEvent(
        summary=summary, event_type=event_type, date_text=excerpt, event_date=event_date,
        date_precision="day", date_basis="explicit", excerpt=excerpt,
    )


def relative(excerpt, summary, anchor="the inspection", event_type="repair", offset=7):
    return ExtractedEvent(
        summary=summary, event_type=event_type, date_text=excerpt, event_date=None,
        date_precision="day", date_basis="relative",
        relative={"offset_days": offset, "anchor": anchor}, excerpt=excerpt,
    )


def make_input(documents):
    artifacts = []
    extractions = {}
    report = ExtractionReport(case_id=CASE_ID, model="test/model", prompt_version="extract_v3")

    for artifact_id, (text, events) in documents.items():
        pages = (PageRange(page_number=1, char_start=0, char_end=len(text)),)
        artifacts.append(Artifact(
            artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=text, pages=pages,
        ))
        extractions[artifact_id] = ArtifactExtraction(artifact_date=DOC_DATE, events=events)
        report.add(ArtifactExtractionResult(
            artifact_id=artifact_id, filename=f"{artifact_id}.txt", status="extracted", events=len(events),
        ))

    return Case(case_id=CASE_ID, artifacts=tuple(artifacts)), ExtractionRun(report=report, extractions=extractions)


def single_proposal_documents():
    return {
        "art-a": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
        "art-b": (REPAIRS, [relative(REPAIRS, "Repairs began.")]),
    }


def assemble(documents, links=None):
    case, run = make_input(documents)
    return assemble_timeline(case, run, STAMP, links)


def event_named(assembled, summary):
    return [event for event in assembled.timeline.events if event.summary == summary][0]


class SavedDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.assembled = assemble({
            "art-a": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-b": (REPAIRS, [
                relative(REPAIRS, "Repairs began."),
                explicit(REPAIRS, "Same-document check.", "inspection", "2026-03-05"),
            ]),
            "art-c": (NOTICE, [relative(NOTICE, "Notice sent.", "the meeting", "contact", 2)]),
        })
        self.report = self.assembled.report
        self.payload = json.loads(self.report.model_dump_json())

    def discovery_for(self, artifact_id):
        return [item for item in self.report.anchor_discoveries if item.dependent_artifact_id == artifact_id][0]

    def test_discoveries_appear_in_saved_json(self):
        saved = self.payload["anchor_discoveries"]

        self.assertEqual([item["status"] for item in saved], ["single_match_with_exclusions", "unsupported_anchor"])
        self.assertEqual(saved[0]["matches"][0]["event_date"], "2026-03-03")
        self.assertEqual(saved[1]["anchor_text"], "the meeting")

    def test_report_round_trips(self):
        self.assertEqual(AssemblyReport.model_validate_json(self.report.model_dump_json()), self.report)

    def test_proposals_and_exclusions_use_report_candidate_indexes(self):
        discovery = self.discovery_for("art-b")
        scores = {item.candidate_index: item.artifact_id for item in self.report.candidate_scores}

        self.assertEqual(scores[discovery.dependent_index], "art-b")
        self.assertEqual(scores[discovery.matches[0].anchor_index], "art-a")
        self.assertEqual(scores[discovery.excluded[0].anchor_index], "art-b")
        self.assertIn("same document", discovery.excluded[0].reason)

    def test_unsupported_description_is_stored(self):
        discovery = self.discovery_for("art-c")

        self.assertEqual(discovery.status, DiscoveryStatus.UNSUPPORTED_ANCHOR)
        self.assertEqual(discovery.matches, [])

    def test_labelled_separately_from_caller_links(self):
        self.assertIn("heuristic", self.report.anchor_discovery_note)
        self.assertIn("unverified", self.report.anchor_discovery_note)
        self.assertIn("never resolve a date", self.report.anchor_discovery_note)
        self.assertIn("supplied by the caller", self.report.date_links_note)
        self.assertNotEqual(self.report.anchor_discovery_note, self.report.date_links_note)

    def test_summary_mentions_discoveries(self):
        self.assertIn("heuristic anchor discoveries, not used for dates: 2", self.report.summary())


class SingleProposalTests(unittest.TestCase):
    def setUp(self):
        self.assembled = assemble(single_proposal_documents())
        self.report = self.assembled.report
        self.event = event_named(self.assembled, "Repairs began.")

    def test_proposal_exists(self):
        self.assertEqual(self.report.anchor_discoveries[0].status, DiscoveryStatus.SINGLE_MATCH)

    def test_event_stays_unresolved(self):
        self.assertIsNone(self.event.event_date)
        self.assertEqual(self.event.date_basis, DateBasis.RELATIVE)
        self.assertIn(Flag.UNDATED, self.event.flags)
        self.assertEqual(
            [item.candidate.candidate_index for item in self.report.unresolved_dates],
            [REPAIRS_INDEX],
        )

    def test_no_link_or_anchor_evidence_is_created(self):
        link = [item for item in self.report.event_links if item.event_id == self.event.event_id][0]

        self.assertEqual(self.report.date_link_resolutions, [])
        self.assertEqual(link.anchor_candidate_indexes, [])
        self.assertEqual([item.artifact_id for item in self.event.evidence], ["art-b"])
        self.assertEqual(self.event.confidence, 0.40)


class ExplicitLinkTests(unittest.TestCase):
    def setUp(self):
        self.assembled = assemble(single_proposal_documents(), [CandidateLink(REPAIRS_INDEX, INSPECTION_INDEX)])
        self.event = event_named(self.assembled, "Repairs began.")

    def test_link_still_resolves(self):
        self.assertEqual(self.event.event_date, date(2026, 3, 10))
        self.assertEqual(self.event.date_basis, DateBasis.CROSS_ARTIFACT)
        self.assertEqual(self.event.confidence, 0.50)
        self.assertEqual([item.artifact_id for item in self.event.evidence], ["art-b", "art-a"])

    def test_discovery_shows_the_state_before_links(self):
        discovery = self.assembled.report.anchor_discoveries[0]

        self.assertEqual(discovery.dependent_index, REPAIRS_INDEX)
        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH)

    def test_discovery_does_not_decide_when_a_link_disagrees(self):
        documents = single_proposal_documents()
        documents["art-c"] = ("Second look on March 8, 2026.", [
            explicit("Second look on March 8, 2026.", "Looked again.", "inspection", "2026-03-08"),
        ])
        assembled = assemble(documents, [CandidateLink(REPAIRS_INDEX, 2)])

        self.assertEqual(assembled.report.anchor_discoveries[0].status, DiscoveryStatus.AMBIGUOUS)
        self.assertEqual(event_named(assembled, "Repairs began.").event_date, date(2026, 3, 15))


class NoSideEffectTests(unittest.TestCase):
    def compare_with_and_without_discovery(self, documents, links=None):
        with_discovery = assemble(documents, links)

        with mock.patch("timeline_pipeline.assembly.report.discover_anchors", return_value=[]):
            without_discovery = assemble(documents, links)

        return with_discovery, without_discovery

    def merged_documents(self):
        return {
            "art-a": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-b": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")]),
            "art-c": (REPAIRS, [relative(REPAIRS, "Repairs began.")]),
            "art-d": (PAID, [explicit(PAID, "Payment issued.", "payment", "2026-03-04")]),
        }

    def test_timeline_is_identical(self):
        with_discovery, without_discovery = self.compare_with_and_without_discovery(self.merged_documents())

        self.assertTrue(with_discovery.report.anchor_discoveries)
        self.assertEqual(with_discovery.timeline, without_discovery.timeline)

    def test_ids_merges_and_scores_are_identical(self):
        with_discovery, without_discovery = self.compare_with_and_without_discovery(self.merged_documents())

        self.assertEqual(len(with_discovery.report.merges), 1)
        self.assertEqual(with_discovery.report.merges, without_discovery.report.merges)
        self.assertEqual(with_discovery.report.candidate_scores, without_discovery.report.candidate_scores)
        self.assertEqual(with_discovery.report.event_links, without_discovery.report.event_links)
        self.assertEqual(with_discovery.report.possible_duplicates, without_discovery.report.possible_duplicates)

    def test_identical_with_explicit_links_too(self):
        links = [CandidateLink(1, 0)]
        with_discovery, without_discovery = self.compare_with_and_without_discovery(single_proposal_documents(), links)

        self.assertEqual(with_discovery.timeline, without_discovery.timeline)
        self.assertEqual(
            with_discovery.report.date_link_resolutions,
            without_discovery.report.date_link_resolutions,
        )

    def test_case_without_relative_dates_has_no_discoveries(self):
        assembled = assemble({"art-a": (INSPECTED, [explicit(INSPECTED, "Vehicle inspected.")])})

        self.assertEqual(assembled.report.anchor_discoveries, [])
        self.assertNotIn("anchor discoveries", assembled.report.summary())


if __name__ == "__main__":
    unittest.main()
