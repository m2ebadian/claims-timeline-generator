# Tests for the saved timeline output and the offline demo. No API calls.

import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from timeline_pipeline.assembly import GroundingStatus, assemble_timeline
from timeline_pipeline.assembly.demo import REPORT_FILE, TIMELINE_FILE, main, run_demo
from timeline_pipeline.assembly.report import AssemblyReport
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    ExtractedEvent,
    Flag,
    PageRange,
    Timeline,
    load_timeline,
)

CASE_ID = "case-1"
TEXT = "Payment issued on March 3. Noted. Noted."
PAID = "Payment issued on March 3."
DOC_DATE = date(2026, 3, 5)
STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)


def paid_event(amounts=(), summary="Payment issued.", excerpt=PAID):
    return ExtractedEvent(
        summary=summary,
        event_type="payment",
        date_text="March 3",
        event_date="2026-03-03",
        date_precision="day",
        date_basis="explicit",
        excerpt=excerpt,
        amounts=list(amounts),
    )


def make_input(documents, case_id=CASE_ID, report_case_id=None):
    artifacts = []
    extractions = {}
    report = ExtractionReport(
        case_id=report_case_id or case_id, model="test/model", prompt_version="extract_v2",
    )

    for artifact_id, events in documents.items():
        pages = (PageRange(page_number=1, char_start=0, char_end=len(TEXT)),)
        artifacts.append(Artifact(
            artifact_id=artifact_id, case_id=case_id, filename=f"{artifact_id}.txt", text=TEXT, pages=pages,
        ))
        extractions[artifact_id] = ArtifactExtraction(artifact_date=DOC_DATE, events=events)
        report.add(ArtifactExtractionResult(
            artifact_id=artifact_id, filename=f"{artifact_id}.txt", status="extracted", events=len(events),
        ))

    return Case(case_id=case_id, artifacts=tuple(artifacts)), ExtractionRun(report=report, extractions=extractions)


def assemble(documents):
    case, run = make_input(documents)
    return assemble_timeline(case, run, STAMP)


class AmountsTests(unittest.TestCase):
    def test_empty_amounts_become_unknown(self):
        self.assertIsNone(assemble({"art-1": [paid_event()]}).timeline.events[0].amounts)

    def test_nonempty_amounts_are_unchanged(self):
        event = assemble({"art-1": [paid_event(["$5.00", "$1.00"])]}).timeline.events[0]
        self.assertEqual(event.amounts, ["$5.00", "$1.00"])

    def test_merged_event_with_amounts(self):
        events = assemble({"art-1": [paid_event(["$5.00"])], "art-2": [paid_event(["$5.00"])]}).timeline.events

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].amounts, ["$5.00"])

    def test_merged_event_without_amounts_is_unknown(self):
        events = assemble({"art-1": [paid_event()], "art-2": [paid_event()]}).timeline.events

        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0].amounts)

    def test_unknown_amounts_survive_json(self):
        timeline = assemble({"art-1": [paid_event()]}).timeline
        payload = json.loads(timeline.model_dump_json())

        self.assertIsNone(payload["events"][0]["amounts"])
        self.assertIsNone(Timeline.model_validate_json(timeline.model_dump_json()).events[0].amounts)


class AssembleTimelineTests(unittest.TestCase):
    def test_metadata_comes_from_the_extraction_report(self):
        timeline = assemble({"art-1": [paid_event()]}).timeline

        self.assertEqual(timeline.case_id, CASE_ID)
        self.assertEqual(timeline.model, "test/model")
        self.assertEqual(timeline.prompt_version, "extract_v2")
        self.assertEqual(timeline.schema_version, "1.0")

    def test_explicit_timestamp_is_kept(self):
        self.assertEqual(assemble({"art-1": [paid_event()]}).timeline.generated_at, STAMP)

    def test_other_timezones_are_accepted(self):
        case, run = make_input({"art-1": [paid_event()]})
        stamp = datetime(2026, 11, 8, 7, 0, tzinfo=timezone(timedelta(hours=-5)))

        self.assertEqual(assemble_timeline(case, run, stamp).timeline.generated_at, stamp)

    def test_default_timestamp_has_a_timezone(self):
        case, run = make_input({"art-1": [paid_event()]})
        self.assertIsNotNone(assemble_timeline(case, run).timeline.generated_at.utcoffset())

    def test_naive_timestamp_is_rejected(self):
        case, run = make_input({"art-1": [paid_event()]})

        with self.assertRaises(ValueError):
            assemble_timeline(case, run, datetime(2026, 11, 8, 12, 0))

    def test_inconsistent_run_is_rejected(self):
        case, run = make_input({"art-1": [paid_event()]}, report_case_id="case-other")

        with self.assertRaises(ValueError):
            assemble_timeline(case, run, STAMP)

    def test_events_do_not_change_with_the_timestamp(self):
        case, run = make_input({"art-1": [paid_event()]})
        first = assemble_timeline(case, run, STAMP).timeline
        second = assemble_timeline(case, run, STAMP + timedelta(days=30)).timeline

        self.assertEqual(first.events, second.events)


class EventLinkTests(unittest.TestCase):
    def setUp(self):
        self.assembled = assemble({
            "art-2": [paid_event(), paid_event(excerpt="Noted.", summary="Noted it.")],
            "art-1": [paid_event(), paid_event(excerpt="Missing.", summary="Other.")],
        })
        self.report = self.assembled.report
        self.events = self.assembled.timeline.events
        self.links = {link.event_id: link for link in self.report.event_links}

    def test_one_link_per_event_in_timeline_order(self):
        self.assertEqual([link.event_id for link in self.report.event_links], [e.event_id for e in self.events])

    def test_every_candidate_is_linked_once(self):
        linked = []
        for link in self.report.event_links:
            linked.extend(link.candidate_indexes)

        self.assertEqual(sorted(linked), list(range(self.report.candidate_count)))

    def test_primary_artifact_is_the_event_source(self):
        for event in self.events:
            self.assertEqual(self.links[event.event_id].primary_artifact_id, event.source)

    def test_merged_event_links_every_member(self):
        merged = [event for event in self.events if Flag.MERGED_DUPLICATE in event.flags]
        link = self.links[merged[0].event_id]

        self.assertEqual(len(merged), 1)
        self.assertEqual(len(link.candidate_indexes), 2)
        self.assertEqual(
            [member.candidate_index for member in self.report.merges[0].members],
            link.candidate_indexes,
        )
        self.assertEqual(self.report.merges[0].confidence.score, merged[0].confidence)

    def test_separate_event_links_to_its_score_and_reasons(self):
        scores = {item.candidate_index: item for item in self.report.candidate_scores}

        for event in self.events:
            link = self.links[event.event_id]
            if Flag.MERGED_DUPLICATE not in event.flags:
                self.assertEqual(scores[link.candidate_indexes[0]].score, event.confidence)
                self.assertTrue(scores[link.candidate_indexes[0]].reasons)

    def test_link_reaches_the_grounding_problem(self):
        problems = {item.candidate.candidate_index: item for item in self.report.grounding_problems}
        ambiguous = [event for event in self.events if event.summary == "Noted it."][0]
        index = self.links[ambiguous.event_id].candidate_indexes[0]

        self.assertEqual(problems[index].status, GroundingStatus.AMBIGUOUS)

    def test_assembly_run_alone_has_no_links(self):
        from timeline_pipeline.assembly import run_assembly

        case, run = make_input({"art-1": [paid_event()]})
        self.assertEqual(run_assembly(case, run).report.event_links, [])


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.assembled = assemble({
            "art-1": [paid_event(["$5.00"]), paid_event(excerpt="Noted.", summary="Noted it.")],
            "art-2": [paid_event(["$5.00"])],
        })

    def test_timeline_round_trip(self):
        text = self.assembled.timeline.model_dump_json()
        self.assertEqual(Timeline.model_validate_json(text), self.assembled.timeline)

    def test_report_round_trip(self):
        text = self.assembled.report.model_dump_json()
        self.assertEqual(AssemblyReport.model_validate_json(text), self.assembled.report)


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.out = Path(self.temporary.name) / "nested" / "out"

    def run_quietly(self, argv):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return main(argv)

    def test_complete_scripted_path_makes_no_network_calls(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network call")) as urlopen:
            run_demo(self.out, generated_at=STAMP)

        urlopen.assert_not_called()

    def test_saved_files_load_and_show_the_uncertainty(self):
        run_demo(self.out, generated_at=STAMP)
        timeline = load_timeline(self.out / TIMELINE_FILE)
        report = AssemblyReport.model_validate_json((self.out / REPORT_FILE).read_text(encoding="utf-8"))

        self.assertEqual(timeline.model, "scripted/offline-demo")
        self.assertEqual(report.candidate_count, 9)
        self.assertEqual(len(timeline.events), 8)
        self.assertEqual(len(report.merges), 1)
        self.assertEqual(len(report.possible_duplicates), 1)
        self.assertEqual(
            sorted((issue.filename, issue.status) for issue in report.artifact_issues),
            [("05_photo.jpg", "skipped"), ("06_broken_note.txt", "failed")],
        )
        self.assertEqual([item.filename for item in report.missing_artifact_dates], ["04_payment_record.txt"])
        self.assertEqual(report.grounding_count(GroundingStatus.AMBIGUOUS), 1)
        self.assertEqual(report.grounding_count(GroundingStatus.UNMATCHED), 1)
        self.assertEqual(len(report.unresolved_dates), 2)

    def test_saved_events_link_to_the_saved_report(self):
        run_demo(self.out, generated_at=STAMP)
        timeline = load_timeline(self.out / TIMELINE_FILE)
        report = AssemblyReport.model_validate_json((self.out / REPORT_FILE).read_text(encoding="utf-8"))

        self.assertEqual([link.event_id for link in report.event_links], [e.event_id for e in timeline.events])

    def test_events_are_ordered_with_undated_last(self):
        assembled, _, _ = run_demo(self.out, generated_at=STAMP)
        dates = [event.event_date for event in assembled.timeline.events]
        known = [item for item in dates if item is not None]

        self.assertEqual(known, sorted(known))
        self.assertEqual(dates[len(known):], [None, None])

    def test_every_event_is_unverified_and_amounts_are_right(self):
        assembled, _, _ = run_demo(self.out, generated_at=STAMP)
        with_amounts = [event for event in assembled.timeline.events if event.amounts is not None]

        self.assertEqual([event.amounts for event in with_amounts], [["$1,250.00"]])
        for event in assembled.timeline.events:
            self.assertIn(Flag.UNVERIFIED, event.flags)

    def test_same_timestamp_gives_identical_files(self):
        first = Path(self.temporary.name) / "first"
        second = Path(self.temporary.name) / "second"
        run_demo(first, generated_at=STAMP)
        run_demo(second, generated_at=STAMP)

        self.assertEqual((first / TIMELINE_FILE).read_bytes(), (second / TIMELINE_FILE).read_bytes())
        self.assertEqual((first / REPORT_FILE).read_bytes(), (second / REPORT_FILE).read_bytes())

    def test_existing_files_are_not_overwritten(self):
        run_demo(self.out, generated_at=STAMP)
        (self.out / TIMELINE_FILE).write_text("keep me", encoding="utf-8")

        with self.assertRaises(FileExistsError):
            run_demo(self.out, generated_at=STAMP)

        self.assertEqual((self.out / TIMELINE_FILE).read_text(encoding="utf-8"), "keep me")

    def test_one_existing_file_blocks_both(self):
        self.out.mkdir(parents=True)
        (self.out / REPORT_FILE).write_text("keep me", encoding="utf-8")

        with self.assertRaises(FileExistsError):
            run_demo(self.out, generated_at=STAMP)

        self.assertFalse((self.out / TIMELINE_FILE).exists())
        self.assertEqual((self.out / REPORT_FILE).read_text(encoding="utf-8"), "keep me")

    def test_overwrite_replaces_files(self):
        run_demo(self.out, generated_at=STAMP)
        (self.out / TIMELINE_FILE).write_text("old", encoding="utf-8")

        run_demo(self.out, overwrite=True, generated_at=STAMP)

        load_timeline(self.out / TIMELINE_FILE)

    def test_command_line_writes_then_refuses_then_overwrites(self):
        argv = ["--out", str(self.out)]

        self.assertEqual(self.run_quietly(argv), 0)
        self.assertEqual(self.run_quietly(argv), 1)
        self.assertEqual(self.run_quietly(argv + ["--overwrite"]), 0)

    def test_command_line_needs_an_output_folder(self):
        with self.assertRaises(SystemExit):
            self.run_quietly([])


if __name__ == "__main__":
    unittest.main()
