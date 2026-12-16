# Tests for the SG-4 assembly report. No model calls: responses are scripted.

import json
import unittest

from timeline_pipeline.assembly import GroundingStatus, MergeBlocker, DuplicateSignal, run_assembly
from timeline_pipeline.extraction import (
    ArtifactExtractionResult,
    ExtractionReport,
    ExtractionRun,
    LLMResponse,
    extract_case,
)
from timeline_pipeline.schema import Artifact, ArtifactExtraction, Case, ExtractedEvent, PageRange

CASE_ID = "case-1"
TEXT = "Payment issued on March 3. Noted. Noted. Called last week."
PAID = "Payment issued on March 3."


def make_artifact(artifact_id, text=TEXT, needs_ocr=False):
    pages = (PageRange(page_number=1, char_start=0, char_end=len(text)),)
    return Artifact(
        artifact_id=artifact_id,
        case_id=CASE_ID,
        filename="notes.txt",
        source_key=f"{artifact_id}/notes.txt",
        text=text,
        pages=pages,
        needs_ocr=needs_ocr,
    )


def make_case():
    return Case(case_id=CASE_ID, artifacts=(make_artifact("art-1"), make_artifact("art-2")))


def dated_event(excerpt=PAID, summary="Payment issued."):
    return ExtractedEvent(
        summary=summary,
        event_type="payment",
        date_text="March 3",
        event_date="2026-03-03",
        date_precision="day",
        date_basis="explicit",
        excerpt=excerpt,
    )


def undated_event(excerpt="Called last week.", date_text="last week"):
    return ExtractedEvent(
        summary="Called someone.",
        event_type="contact",
        date_text=date_text,
        event_date=None,
        date_precision="unknown",
        date_basis="unknown",
        excerpt=excerpt,
    )


def make_extraction(*events):
    return ArtifactExtraction(artifact_date="2026-03-10", events=list(events))


def make_result(artifact_id, status="extracted", events=0, error=None):
    return ArtifactExtractionResult(
        artifact_id=artifact_id, filename="notes.txt", status=status, events=events, error=error
    )


def make_run(extractions, results=None, case_id=CASE_ID):
    report = ExtractionReport(case_id=case_id, model="test/model", prompt_version="extract_v2")

    if results is None:
        results = []
        for artifact_id, extraction in extractions.items():
            results.append(make_result(artifact_id, events=len(extraction.events)))

    for result in results:
        report.add(result)

    return ExtractionRun(report=report, extractions=extractions)


def full_run(first_events, second_events):
    return make_run({"art-1": make_extraction(*first_events), "art-2": make_extraction(*second_events)})


class ArtifactIssueTests(unittest.TestCase):
    def test_failed_and_skipped_are_reported(self):
        case = Case(case_id=CASE_ID, artifacts=(
            make_artifact("art-1"), make_artifact("art-2"), make_artifact("art-3"),
        ))
        extraction = make_extraction(dated_event())
        run = make_run({"art-2": extraction}, [
            make_result("art-3", "failed", error="bad output"),
            make_result("art-2", events=1),
            make_result("art-1", "skipped", error="needs OCR"),
        ])
        report = run_assembly(case, run).report

        self.assertEqual(
            [(issue.artifact_id, issue.status, issue.error) for issue in report.artifact_issues],
            [("art-1", "skipped", "needs OCR"), ("art-3", "failed", "bad output")],
        )
        self.assertEqual(report.artifact_issues[0].source_key, "art-1/notes.txt")
        self.assertEqual(report.candidate_count, 1)

    def test_cached_artifact_is_not_an_issue(self):
        run = make_run({"art-1": make_extraction(), "art-2": make_extraction()}, [
            make_result("art-1", "cached"),
            make_result("art-2"),
        ])
        self.assertEqual(run_assembly(make_case(), run).report.artifact_issues, [])


class GroundingProblemTests(unittest.TestCase):
    def test_each_status_is_kept_apart(self):
        run = full_run(
            [dated_event("Not in the document."), dated_event("Noted."), dated_event("   ")],
            [],
        )
        report = run_assembly(make_case(), run).report

        self.assertEqual(
            [(item.status, item.match_count) for item in report.grounding_problems],
            [
                (GroundingStatus.UNMATCHED, 0),
                (GroundingStatus.AMBIGUOUS, 2),
                (GroundingStatus.INVALID, 0),
            ],
        )
        self.assertEqual(report.grounding_count(GroundingStatus.AMBIGUOUS), 1)
        self.assertEqual(report.grounding_problems[1].candidate.candidate_index, 1)
        self.assertEqual(report.grounding_problems[1].candidate.excerpt, "Noted.")

    def test_matched_candidates_are_not_listed(self):
        report = run_assembly(make_case(), full_run([dated_event()], [])).report
        self.assertEqual(report.grounding_problems, [])


class UnresolvedDateTests(unittest.TestCase):
    def test_unresolved_date_keeps_text_basis_and_reason(self):
        report = run_assembly(make_case(), full_run([undated_event()], [])).report

        self.assertEqual(len(report.unresolved_dates), 1)
        item = report.unresolved_dates[0]
        self.assertEqual(item.date_text, "last week")
        self.assertEqual(item.date_basis.value, "unknown")
        self.assertIn("not an exact day", item.reason)

    def test_resolved_dates_are_not_listed(self):
        report = run_assembly(make_case(), full_run([dated_event()], [])).report
        self.assertEqual(report.unresolved_dates, [])


class MergeReportTests(unittest.TestCase):
    def test_merge_lists_every_member(self):
        run = full_run([dated_event()], [dated_event()])
        assembly = run_assembly(make_case(), run)
        report = assembly.report

        self.assertEqual(len(report.merges), 1)
        self.assertEqual([ref.artifact_id for ref in report.merges[0].members], ["art-1", "art-2"])
        self.assertEqual(report.possible_duplicates, [])
        self.assertEqual(report.separate_count, 0)

    def test_possible_duplicate_shows_signals_and_blockers(self):
        run = full_run([dated_event(summary="Paid the insured.")], [dated_event(summary="Paid the shop.")])
        report = run_assembly(make_case(), run).report

        self.assertEqual(report.merges, [])
        self.assertEqual(len(report.possible_duplicates), 1)
        entry = report.possible_duplicates[0]
        self.assertEqual(entry.first.artifact_id, "art-1")
        self.assertEqual(entry.second.artifact_id, "art-2")
        self.assertEqual(entry.signals, [DuplicateSignal.SAME_EXCERPT])
        self.assertEqual(entry.blockers, [MergeBlocker.SUMMARY_DISAGREES])
        self.assertEqual(report.separate_count, 2)

    def test_indexes_point_into_the_merge_result(self):
        run = full_run([undated_event(), dated_event("Missing.")], [dated_event()])
        assembly = run_assembly(make_case(), run)

        for item in assembly.report.grounding_problems + assembly.report.unresolved_dates:
            candidate = assembly.merge_result.candidates[item.candidate.candidate_index]
            self.assertEqual(candidate.event.excerpt, item.candidate.excerpt)
            self.assertEqual(candidate.artifact_id, item.candidate.artifact_id)


class MissingArtifactDateTests(unittest.TestCase):
    def undated_document(self, *events):
        return ArtifactExtraction(artifact_date=None, events=list(events))

    def missing_ids(self, report):
        return [item.artifact_id for item in report.missing_artifact_dates]

    def test_dated_event_from_undated_document(self):
        run = make_run({"art-1": self.undated_document(dated_event()), "art-2": make_extraction()})
        report = run_assembly(make_case(), run).report

        self.assertEqual(self.missing_ids(report), ["art-1"])
        self.assertEqual(report.missing_artifact_dates[0].filename, "notes.txt")
        self.assertEqual(report.missing_artifact_dates[0].source_key, "art-1/notes.txt")
        self.assertEqual(report.unresolved_dates, [])

    def test_undated_document_is_listed_once_for_many_events(self):
        events = [dated_event(), undated_event(), dated_event("Missing.")]
        run = make_run({"art-1": self.undated_document(*events), "art-2": make_extraction()})
        report = run_assembly(make_case(), run).report

        self.assertEqual(self.missing_ids(report), ["art-1"])

    def test_empty_extraction_is_listed(self):
        run = make_run({"art-1": self.undated_document(), "art-2": make_extraction()})
        report = run_assembly(make_case(), run).report

        self.assertEqual(report.candidate_count, 0)
        self.assertEqual(self.missing_ids(report), ["art-1"])

    def test_listed_in_case_order(self):
        run = make_run({"art-2": self.undated_document(), "art-1": self.undated_document()})
        self.assertEqual(self.missing_ids(run_assembly(make_case(), run).report), ["art-1", "art-2"])

    def test_dated_documents_are_not_listed(self):
        report = run_assembly(make_case(), full_run([dated_event()], [])).report
        self.assertEqual(report.missing_artifact_dates, [])

    def test_failed_and_skipped_artifacts_stay_in_artifact_issues(self):
        run = make_run({}, [
            make_result("art-1", "failed", error="bad output"),
            make_result("art-2", "skipped", error="needs OCR"),
        ])
        report = run_assembly(make_case(), run).report

        self.assertEqual(report.missing_artifact_dates, [])
        self.assertEqual(len(report.artifact_issues), 2)

    def test_summary_has_the_count(self):
        run = make_run({"art-1": self.undated_document(), "art-2": self.undated_document()})
        self.assertIn("2 missing artifact dates", run_assembly(make_case(), run).report.summary())

    def test_section_is_saved_in_json(self):
        run = make_run({"art-1": self.undated_document(dated_event()), "art-2": make_extraction()})
        payload = json.loads(run_assembly(make_case(), run).report.model_dump_json())

        self.assertEqual(payload["missing_artifact_dates"], [{
            "artifact_id": "art-1",
            "filename": "notes.txt",
            "source_key": "art-1/notes.txt",
        }])


class ConsistencyTests(unittest.TestCase):
    def assert_rejected(self, run, text):
        with self.assertRaises(ValueError) as raised:
            run_assembly(make_case(), run)
        self.assertIn(text, str(raised.exception))

    def test_wrong_case_id(self):
        self.assert_rejected(make_run({}, [], case_id="case-other"), "case-other")

    def test_unknown_extraction_id(self):
        self.assert_rejected(make_run({"art-other": make_extraction()}), "art-other")

    def test_artifact_missing_from_report(self):
        run = make_run({"art-1": make_extraction()}, [make_result("art-1")])
        self.assert_rejected(run, "missing artifacts")

    def test_artifact_in_report_twice(self):
        run = make_run({"art-1": make_extraction()}, [
            make_result("art-1"), make_result("art-1"), make_result("art-2", "skipped"),
        ])
        self.assert_rejected(run, "twice")

    def test_report_entry_for_unknown_artifact(self):
        run = make_run({}, [
            make_result("art-1", "skipped"),
            make_result("art-2", "skipped"),
            make_result("art-other", "skipped"),
        ])
        self.assert_rejected(run, "art-other")

    def test_extracted_without_an_extraction(self):
        run = make_run({}, [make_result("art-1"), make_result("art-2", "skipped")])
        self.assert_rejected(run, "has no extraction")

    def test_failed_with_an_extraction(self):
        run = make_run({"art-1": make_extraction()}, [
            make_result("art-1", "failed", error="bad"),
            make_result("art-2", "skipped"),
        ])
        self.assert_rejected(run, "has an extraction")

    def test_event_count_mismatch(self):
        run = make_run({"art-1": make_extraction(dated_event())}, [
            make_result("art-1", events=2),
            make_result("art-2", "skipped"),
        ])
        self.assert_rejected(run, "reports 2 events")


class ScriptedClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000

    def __init__(self, *responses):
        self.responses = list(responses)

    def complete(self, messages, response_schema, schema_name):
        return LLMResponse(content=self.responses.pop(0), model=self.model)


class WholeRunTests(unittest.TestCase):
    def test_real_extract_case_output_is_accepted(self):
        case = Case(case_id=CASE_ID, artifacts=(
            make_artifact("art-1"),
            make_artifact("art-2"),
            make_artifact("art-3", text="", needs_ocr=True),
        ))
        valid = json.dumps({
            "artifact_date": "2026-03-10",
            "events": [{
                "summary": "Called someone.",
                "event_type": "contact",
                "date_text": "last week",
                "event_date": None,
                "date_precision": "unknown",
                "date_basis": "unknown",
                "excerpt": "Called last week.",
            }],
        })
        run = extract_case(case, ScriptedClient(valid, "nope", "nope"))
        report = run_assembly(case, run).report

        self.assertEqual(report.candidate_count, 1)
        self.assertEqual(len(report.unresolved_dates), 1)
        self.assertEqual(
            [(issue.artifact_id, issue.status) for issue in report.artifact_issues],
            [("art-2", "failed"), ("art-3", "skipped")],
        )

    def test_summary_mentions_the_problems(self):
        run = make_run({"art-1": make_extraction(undated_event(), dated_event("Noted."))}, [
            make_result("art-1", events=2),
            make_result("art-2", "failed", error="bad output"),
        ])
        summary = run_assembly(make_case(), run).report.summary()

        self.assertIn("2 candidates", summary)
        self.assertIn("1 ambiguous", summary)
        self.assertIn("1 unresolved dates", summary)
        self.assertIn("bad output", summary)

    def test_report_can_be_saved_as_json(self):
        run = full_run([dated_event(summary="A.")], [dated_event(summary="B.")])
        report = run_assembly(make_case(), run).report

        payload = json.loads(report.model_dump_json())

        self.assertEqual(payload["possible_duplicates"][0]["signals"], ["same_excerpt"])

    def test_inputs_are_not_changed(self):
        case = make_case()
        run = full_run([dated_event(), undated_event()], [dated_event()])
        case_before = case.model_dump()
        report_before = run.report.model_dump()
        extractions_before = {key: value.model_dump() for key, value in run.extractions.items()}

        run_assembly(case, run)

        self.assertEqual(case.model_dump(), case_before)
        self.assertEqual(run.report.model_dump(), report_before)
        self.assertEqual({key: value.model_dump() for key, value in run.extractions.items()}, extractions_before)


if __name__ == "__main__":
    unittest.main()
