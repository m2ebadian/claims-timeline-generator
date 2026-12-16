# Tests for the provisional SG-4 confidence rules. Scores are not probabilities.

import itertools
import json
import unittest
from datetime import date

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    GroundingResult,
    GroundingStatus,
    MergedCandidates,
    MergeBlocker,
    ReasonCode,
    run_assembly,
    score_candidate,
    score_merged,
)
from timeline_pipeline.assembly.confidence import NOT_CHECKED
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    DateBasis,
    DatePrecision,
    ExtractedEvent,
    Flag,
    PageRange,
)

ARTIFACT_DATE = date(2026, 3, 10)
EVENT_DATE = date(2026, 3, 3)


def make_event(summary="Payment issued.", excerpt="Payment issued on March 3."):
    return ExtractedEvent(
        summary=summary,
        event_type="payment",
        date_text="March 3",
        event_date="2026-03-03",
        date_precision="day",
        date_basis="explicit",
        excerpt=excerpt,
    )


def make_candidate(
    artifact_id="art-1",
    status=GroundingStatus.MATCHED,
    basis=DateBasis.EXPLICIT,
    precision=DatePrecision.DAY,
    event_date=EVENT_DATE,
    artifact_date=ARTIFACT_DATE,
    flags=(),
):
    resolved = ResolvedDate(0, event_date, precision, basis, event_date is not None)
    return AssemblyCandidate(
        artifact_id=artifact_id,
        event=make_event(),
        grounding=GroundingResult(status),
        resolved_date=resolved,
        artifact_date=artifact_date,
        flags=flags,
    )


def unresolved_candidate(**fields):
    return make_candidate(event_date=None, precision=DatePrecision.UNKNOWN, **fields)


def codes(candidate_score):
    return [reason.code for reason in candidate_score.reasons]


def make_group(candidates):
    return MergedCandidates(tuple(range(len(candidates))), tuple(candidates))


class GroundingRuleTests(unittest.TestCase):
    def test_each_status_has_its_cap(self):
        expected = [
            (GroundingStatus.MATCHED, 0.80, ReasonCode.GROUNDING_UNIQUE),
            (GroundingStatus.AMBIGUOUS, 0.55, ReasonCode.GROUNDING_AMBIGUOUS),
            (GroundingStatus.UNMATCHED, 0.20, ReasonCode.GROUNDING_UNMATCHED),
            (GroundingStatus.INVALID, 0.10, ReasonCode.GROUNDING_INVALID),
        ]
        for status, score, code in expected:
            with self.subTest(status=status):
                result = score_candidate(make_candidate(status=status))
                self.assertEqual(result.score, score)
                self.assertEqual(result.reasons[0].code, code)
                self.assertEqual(result.reasons[0].effect, "cap")
                self.assertEqual(result.reasons[0].value, score)


class DateRuleTests(unittest.TestCase):
    def test_each_resolved_basis_has_its_cap(self):
        expected = [
            (DateBasis.EXPLICIT, 0.80, ReasonCode.DATE_EXPLICIT),
            (DateBasis.RELATIVE, 0.65, ReasonCode.DATE_RELATIVE),
            (DateBasis.REFERENCED, 0.60, ReasonCode.DATE_REFERENCED),
            (DateBasis.CROSS_ARTIFACT, 0.50, ReasonCode.DATE_CROSS_ARTIFACT),
            (DateBasis.INFERRED, 0.40, ReasonCode.DATE_INFERRED),
            (DateBasis.UNKNOWN, 0.40, ReasonCode.DATE_UNKNOWN_BASIS),
        ]
        for basis, score, code in expected:
            with self.subTest(basis=basis):
                result = score_candidate(make_candidate(basis=basis))
                self.assertEqual(result.score, score)
                self.assertIn(code, codes(result))

    def test_unresolved_date(self):
        result = score_candidate(unresolved_candidate())

        self.assertEqual(result.score, 0.40)
        self.assertEqual(codes(result), [ReasonCode.GROUNDING_UNIQUE, ReasonCode.DATE_UNRESOLVED])

    def test_each_precision_has_its_cap(self):
        expected = [
            (DatePrecision.DAY, 0.80, ReasonCode.PRECISION_DAY),
            (DatePrecision.MONTH, 0.65, ReasonCode.PRECISION_MONTH),
            (DatePrecision.YEAR, 0.55, ReasonCode.PRECISION_YEAR),
            (DatePrecision.UNKNOWN, 0.40, ReasonCode.PRECISION_UNKNOWN),
        ]
        for precision, score, code in expected:
            with self.subTest(precision=precision):
                result = score_candidate(make_candidate(precision=precision))
                self.assertEqual(result.score, score)
                self.assertIn(code, codes(result))


class CombinedCapTests(unittest.TestCase):
    def test_lowest_cap_wins(self):
        cases = [
            (make_candidate(status=GroundingStatus.AMBIGUOUS, precision=DatePrecision.MONTH), 0.55),
            (make_candidate(status=GroundingStatus.AMBIGUOUS, basis=DateBasis.CROSS_ARTIFACT), 0.50),
            (make_candidate(status=GroundingStatus.UNMATCHED, basis=DateBasis.RELATIVE), 0.20),
            (make_candidate(basis=DateBasis.RELATIVE, precision=DatePrecision.YEAR), 0.55),
            (make_candidate(basis=DateBasis.REFERENCED, precision=DatePrecision.MONTH), 0.60),
            (make_candidate(basis=DateBasis.INFERRED, precision=DatePrecision.YEAR), 0.40),
            (unresolved_candidate(status=GroundingStatus.AMBIGUOUS), 0.40),
            (unresolved_candidate(status=GroundingStatus.INVALID), 0.10),
        ]
        for candidate, score in cases:
            with self.subTest(score=score):
                self.assertEqual(score_candidate(candidate).score, score)

    def test_every_applied_rule_is_in_the_reasons(self):
        result = score_candidate(make_candidate(status=GroundingStatus.AMBIGUOUS, precision=DatePrecision.MONTH))

        self.assertEqual(
            codes(result),
            [ReasonCode.GROUNDING_AMBIGUOUS, ReasonCode.DATE_EXPLICIT, ReasonCode.PRECISION_MONTH],
        )

    def test_scores_stay_between_zero_and_one(self):
        combos = itertools.product(GroundingStatus, DateBasis, DatePrecision, [ARTIFACT_DATE, None], [EVENT_DATE, None])
        for status, basis, precision, artifact_date, event_date in combos:
            candidate = make_candidate(
                status=status, basis=basis, precision=precision,
                artifact_date=artifact_date, event_date=event_date,
            )
            score = score_candidate(candidate).score
            self.assertGreaterEqual(score, 0.0)
            self.assertLessEqual(score, 0.80)


class MissingArtifactDateTests(unittest.TestCase):
    def test_resolved_date_loses_the_penalty(self):
        result = score_candidate(make_candidate(artifact_date=None))

        self.assertEqual(result.score, 0.75)
        self.assertEqual(result.reasons[-1].code, ReasonCode.MISSING_ARTIFACT_DATE)
        self.assertEqual(result.reasons[-1].effect, "penalty")
        self.assertEqual(result.reasons[-1].value, 0.05)

    def test_penalty_comes_off_the_lowest_cap(self):
        candidate = make_candidate(status=GroundingStatus.INVALID, artifact_date=None)
        self.assertEqual(score_candidate(candidate).score, 0.05)

    def test_unresolved_date_gets_no_extra_penalty(self):
        result = score_candidate(unresolved_candidate(artifact_date=None))

        self.assertEqual(result.score, 0.40)
        self.assertNotIn(ReasonCode.MISSING_ARTIFACT_DATE, codes(result))


class WhatScoringIgnoresTests(unittest.TestCase):
    def test_exact_grounding_never_passes_the_cap(self):
        self.assertLess(score_candidate(make_candidate()).score, 1.0)

    def test_no_reason_claims_a_check_we_do_not_have(self):
        names = {code.value for code in ReasonCode}
        for word in ("semantic", "verified", "supports", "contradiction", "independent"):
            for name in names:
                self.assertNotIn(word, name)

    def test_flags_do_not_change_the_score(self):
        plain = score_candidate(make_candidate())
        flagged = score_candidate(make_candidate(flags=(Flag.CONTRADICTION, Flag.GAP)))
        self.assertEqual(plain, flagged)

    def test_candidate_is_not_changed(self):
        candidate = make_candidate()
        before = candidate.event.model_dump()

        score_candidate(candidate)

        self.assertEqual(candidate.event.model_dump(), before)


class MergedScoreTests(unittest.TestCase):
    def test_uses_the_lowest_member(self):
        group = make_group([make_candidate("art-1"), make_candidate("art-2", basis=DateBasis.RELATIVE)])
        result = score_merged(group)

        self.assertEqual(result.score, 0.65)
        self.assertEqual(result.determining_candidate_indexes, [1])

    def test_no_bonus_for_more_copies(self):
        one = score_merged(make_group([make_candidate("art-1")]))
        three = score_merged(make_group([
            make_candidate("art-1"), make_candidate("art-2"), make_candidate("art-3"),
        ]))

        self.assertEqual(one.score, 0.80)
        self.assertEqual(three.score, 0.80)

    def test_keeps_each_members_reasons(self):
        first = make_candidate("art-1")
        second = make_candidate("art-2", artifact_date=None)
        result = score_merged(make_group([first, second]))

        self.assertEqual([member.artifact_id for member in result.members], ["art-1", "art-2"])
        self.assertEqual(result.members[0].reasons, score_candidate(first).reasons)
        self.assertEqual(result.members[1].reasons, score_candidate(second).reasons)
        self.assertEqual(result.score, 0.75)

    def test_all_tied_members_are_identified(self):
        group = make_group([
            make_candidate("art-1", basis=DateBasis.RELATIVE),
            make_candidate("art-2"),
            make_candidate("art-3", basis=DateBasis.RELATIVE),
        ])
        self.assertEqual(score_merged(group).determining_candidate_indexes, [0, 2])

    def test_input_order_does_not_change_the_result(self):
        candidates = [
            make_candidate("art-1"),
            make_candidate("art-2", basis=DateBasis.RELATIVE),
            make_candidate("art-3", basis=DateBasis.RELATIVE),
        ]

        for order in itertools.permutations(candidates):
            with self.subTest(order=[item.artifact_id for item in order]):
                result = score_merged(make_group(list(order)))
                artifact_at = {member.candidate_index: member.artifact_id for member in result.members}
                determining = {artifact_at[index] for index in result.determining_candidate_indexes}

                self.assertEqual(result.score, 0.65)
                self.assertEqual(determining, {"art-2", "art-3"})


TEXT = "Payment issued on March 3."


def make_artifact(artifact_id):
    pages = (PageRange(page_number=1, char_start=0, char_end=len(TEXT)),)
    return Artifact(artifact_id=artifact_id, case_id="case-1", filename="a.txt", text=TEXT, pages=pages)


def run_case(first, second):
    case = Case(case_id="case-1", artifacts=(make_artifact("art-1"), make_artifact("art-2")))
    report = ExtractionReport(case_id="case-1", model="test/model", prompt_version="extract_v2")
    extractions = {"art-1": first, "art-2": second}
    for artifact_id, extraction in extractions.items():
        report.add(ArtifactExtractionResult(
            artifact_id=artifact_id, filename="a.txt", status="extracted", events=len(extraction.events),
        ))
    return run_assembly(case, ExtractionRun(report=report, extractions=extractions)).report


def extraction_of(artifact_date, summary="Payment issued.", excerpt=TEXT):
    return ArtifactExtraction(artifact_date=artifact_date, events=[make_event(summary, excerpt)])


class ReportTests(unittest.TestCase):
    def test_every_candidate_is_scored(self):
        report = run_case(
            extraction_of(ARTIFACT_DATE, excerpt="Not in the document."),
            extraction_of(ARTIFACT_DATE),
        )

        self.assertEqual([item.candidate_index for item in report.candidate_scores], [0, 1])
        self.assertEqual([item.score for item in report.candidate_scores], [0.20, 0.80])

    def test_merge_entry_has_group_score_and_determining_member(self):
        report = run_case(extraction_of(ARTIFACT_DATE), extraction_of(None))
        confidence = report.merges[0].confidence

        self.assertEqual(confidence.score, 0.75)
        self.assertEqual(confidence.determining_candidate_indexes, [1])
        self.assertEqual(len(confidence.members), 2)

    def test_merge_blockers_do_not_lower_the_score(self):
        report = run_case(
            extraction_of(ARTIFACT_DATE, summary="Paid the insured."),
            extraction_of(ARTIFACT_DATE, summary="Paid the shop."),
        )

        self.assertEqual(report.possible_duplicates[0].blockers, [MergeBlocker.SUMMARY_DISAGREES])
        self.assertEqual([item.score for item in report.candidate_scores], [0.80, 0.80])

    def test_report_lists_what_was_not_checked(self):
        report = run_case(extraction_of(ARTIFACT_DATE), extraction_of(ARTIFACT_DATE))
        self.assertEqual(report.confidence_not_checked, list(NOT_CHECKED))

    def test_scores_are_saved_in_json(self):
        report = run_case(extraction_of(ARTIFACT_DATE), extraction_of(None))
        payload = json.loads(report.model_dump_json())

        self.assertEqual(payload["candidate_scores"][1]["score"], 0.75)
        self.assertEqual(payload["candidate_scores"][1]["reasons"][-1], {
            "code": "missing_artifact_date",
            "effect": "penalty",
            "value": 0.05,
        })
        self.assertEqual(payload["merges"][0]["confidence"]["score"], 0.75)


if __name__ == "__main__":
    unittest.main()
