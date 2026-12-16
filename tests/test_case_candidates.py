# Tests for SG-4 case-level candidate collection.

import unittest
from datetime import date

from timeline_pipeline.assembly import GroundingStatus, build_case_candidates
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.schema import Artifact, ArtifactExtraction, Case, ExtractedEvent, Flag, PageRange

CASE_ID = "case-1"


def make_artifact(artifact_id, text):
    pages = (PageRange(page_number=1, char_start=0, char_end=len(text)),)
    return Artifact(
        artifact_id=artifact_id,
        case_id=CASE_ID,
        filename=f"{artifact_id}.txt",
        text=text,
        pages=pages,
    )


def make_case():
    return Case(case_id=CASE_ID, artifacts=(
        make_artifact("art-1", "First. Second."),
        make_artifact("art-2", "Third."),
        make_artifact("art-3", "Fourth."),
    ))


def make_event(excerpt):
    return ExtractedEvent(
        summary=excerpt,
        event_type="other",
        date_text=None,
        event_date=None,
        date_precision="unknown",
        date_basis="unknown",
        excerpt=excerpt,
    )


def make_extraction(*excerpts):
    events = [make_event(excerpt) for excerpt in excerpts]
    return ArtifactExtraction(artifact_date=date(2026, 3, 10), events=events)


def make_run(extractions, results=(), case_id=CASE_ID):
    report = ExtractionReport(case_id=case_id, model="test/model", prompt_version="extract_v2")
    for result in results:
        report.add(result)
    return ExtractionRun(report=report, extractions=extractions)


def excerpts_of(candidates):
    return [(candidate.artifact_id, candidate.event.excerpt) for candidate in candidates]


class CollectionTests(unittest.TestCase):
    def test_multiple_artifacts_keep_every_event_in_order(self):
        run = make_run({
            "art-1": make_extraction("First.", "Second."),
            "art-2": make_extraction("Third."),
            "art-3": make_extraction("Fourth."),
        })

        self.assertEqual(excerpts_of(build_case_candidates(make_case(), run)), [
            ("art-1", "First."),
            ("art-1", "Second."),
            ("art-2", "Third."),
            ("art-3", "Fourth."),
        ])

    def test_reversed_dictionary_order_uses_case_order(self):
        run = make_run({
            "art-3": make_extraction("Fourth."),
            "art-2": make_extraction("Third."),
            "art-1": make_extraction("Second.", "First."),
        })

        self.assertEqual(excerpts_of(build_case_candidates(make_case(), run)), [
            ("art-1", "Second."),
            ("art-1", "First."),
            ("art-2", "Third."),
            ("art-3", "Fourth."),
        ])

    def test_each_excerpt_is_grounded_in_its_own_artifact(self):
        # art-2 doesn't contain this text even though art-1 does
        run = make_run({"art-1": make_extraction("First."), "art-2": make_extraction("First.")})
        candidates = build_case_candidates(make_case(), run)

        self.assertEqual(candidates[0].grounding.status, GroundingStatus.MATCHED)
        self.assertEqual(candidates[1].grounding.status, GroundingStatus.UNMATCHED)
        self.assertIn(Flag.UNGROUNDED, candidates[1].flags)

    def test_empty_extraction_gives_no_candidates(self):
        run = make_run({"art-1": make_extraction(), "art-2": make_extraction("Third.")})
        self.assertEqual(excerpts_of(build_case_candidates(make_case(), run)), [("art-2", "Third.")])

    def test_no_extractions_gives_no_candidates(self):
        self.assertEqual(build_case_candidates(make_case(), make_run({})), [])


class MissingExtractionTests(unittest.TestCase):
    def setUp(self):
        self.results = [
            ArtifactExtractionResult(artifact_id="art-1", filename="art-1.txt", status="skipped", error="needs OCR"),
            ArtifactExtractionResult(artifact_id="art-2", filename="art-2.txt", status="extracted", events=1),
            ArtifactExtractionResult(artifact_id="art-3", filename="art-3.txt", status="failed", error="bad output"),
        ]
        self.run_with_gaps = make_run({"art-2": make_extraction("Third.")}, self.results)

    def test_skipped_and_failed_artifacts_give_no_candidates(self):
        candidates = build_case_candidates(make_case(), self.run_with_gaps)
        self.assertEqual(excerpts_of(candidates), [("art-2", "Third.")])

    def test_report_entries_stay_the_same(self):
        report = self.run_with_gaps.report
        before = report.model_dump()

        build_case_candidates(make_case(), self.run_with_gaps)

        self.assertEqual(report.model_dump(), before)
        self.assertEqual([result.status for result in report.of_status("skipped")], ["skipped"])
        self.assertEqual([result.status for result in report.of_status("failed")], ["failed"])


class BadRunTests(unittest.TestCase):
    def test_wrong_case_id_is_rejected(self):
        run = make_run({"art-1": make_extraction("First.")}, case_id="case-other")

        with self.assertRaises(ValueError) as raised:
            build_case_candidates(make_case(), run)
        self.assertIn("case-other", str(raised.exception))

    def test_unknown_artifact_id_is_rejected(self):
        run = make_run({"art-1": make_extraction("First."), "art-other": make_extraction("Other.")})

        with self.assertRaises(ValueError) as raised:
            build_case_candidates(make_case(), run)
        self.assertIn("art-other", str(raised.exception))

    def test_unknown_artifact_id_is_rejected_when_nothing_else_matches(self):
        run = make_run({"art-other": make_extraction()})

        with self.assertRaises(ValueError):
            build_case_candidates(make_case(), run)


class NoMutationTests(unittest.TestCase):
    def test_inputs_are_not_changed(self):
        case = make_case()
        run = make_run({"art-2": make_extraction("Third."), "art-1": make_extraction("First.")})
        case_before = case.model_dump()
        report_before = run.report.model_dump()
        extractions_before = {key: value.model_dump() for key, value in run.extractions.items()}
        order_before = list(run.extractions)

        build_case_candidates(case, run)

        self.assertEqual(case.model_dump(), case_before)
        self.assertEqual(run.report.model_dump(), report_before)
        self.assertEqual({key: value.model_dump() for key, value in run.extractions.items()}, extractions_before)
        self.assertEqual(list(run.extractions), order_before)


if __name__ == "__main__":
    unittest.main()
