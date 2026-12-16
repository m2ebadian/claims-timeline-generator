# Tests for the SG-4 merge policy. A merge here keeps every original candidate.

import unittest
from datetime import date

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    GroundingResult,
    GroundingStatus,
    MergeBlocker,
    build_case_candidates,
    decide_merges,
)
from timeline_pipeline.assembly.merging import merge_blockers
from timeline_pipeline.extraction import ExtractionReport, ExtractionRun
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    DateBasis,
    DatePrecision,
    Evidence,
    ExtractedEvent,
    PageRange,
)

EVENT_DATE = date(2026, 3, 3)
EXCERPT = "Payment issued."


def make_candidate(
    artifact_id,
    excerpt=EXCERPT,
    summary="Payment was issued.",
    event_type="payment",
    event_date=EVENT_DATE,
    precision=DatePrecision.DAY,
    status=GroundingStatus.MATCHED,
    amounts=("$500.00",),
    people=("Dana Whitfield",),
    locations=("Lansing",),
):
    event = ExtractedEvent(
        summary=summary,
        event_type=event_type,
        date_text=None,
        event_date=None,
        date_precision="unknown",
        date_basis="unknown",
        excerpt=excerpt,
        amounts=list(amounts),
        people=list(people),
        locations=list(locations),
    )

    evidence = None
    match_count = 0
    if status == GroundingStatus.MATCHED:
        evidence = Evidence(artifact_id=artifact_id, excerpt=excerpt, page=1, char_start=0, char_end=len(excerpt))
        match_count = 1
    elif status == GroundingStatus.AMBIGUOUS:
        match_count = 2

    return AssemblyCandidate(
        artifact_id=artifact_id,
        event=event,
        grounding=GroundingResult(status, match_count, evidence),
        resolved_date=ResolvedDate(0, event_date, precision, DateBasis.EXPLICIT, event_date is not None),
        artifact_date=None,
        flags=(),
    )


def merged_indexes(result):
    return [group.candidate_indexes for group in result.merged]


def possible_pairs(result):
    return [(item.pair.first_index, item.pair.second_index) for item in result.possible_duplicates]


class MergeTests(unittest.TestCase):
    def test_matching_candidates_merge_and_keep_originals(self):
        first = make_candidate("art-1")
        second = make_candidate("art-2")
        result = decide_merges([first, second])

        self.assertEqual(merged_indexes(result), [(0, 1)])
        self.assertIs(result.merged[0].candidates[0], first)
        self.assertIs(result.merged[0].candidates[1], second)
        self.assertEqual(result.merged[0].candidates[0].grounding.evidence.artifact_id, "art-1")
        self.assertEqual(result.merged[0].candidates[1].grounding.evidence.artifact_id, "art-2")
        self.assertEqual(result.possible_duplicates, ())
        self.assertEqual(result.separate_indexes, ())

    def test_case_and_spacing_are_ignored_but_originals_are_kept(self):
        first = make_candidate("art-1")
        second = make_candidate(
            "art-2",
            excerpt="payment\r\nISSUED.",
            summary="PAYMENT  was issued.",
            people=["dana  whitfield"],
            locations=["LANSING"],
        )
        result = decide_merges([first, second])

        self.assertEqual(merged_indexes(result), [(0, 1)])
        self.assertEqual(result.merged[0].candidates[1].event.excerpt, "payment\r\nISSUED.")
        self.assertEqual(result.merged[0].candidates[1].event.summary, "PAYMENT  was issued.")

    def test_list_order_of_people_does_not_matter(self):
        result = decide_merges([
            make_candidate("art-1", people=["Dana Whitfield", "Maria Lopez"]),
            make_candidate("art-2", people=["Maria Lopez", "Dana Whitfield"]),
        ])
        self.assertEqual(merged_indexes(result), [(0, 1)])

    def test_empty_fields_agree_with_empty_fields(self):
        result = decide_merges([
            make_candidate("art-1", amounts=[], people=[], locations=[]),
            make_candidate("art-2", amounts=[], people=[], locations=[]),
        ])
        self.assertEqual(merged_indexes(result), [(0, 1)])

    def test_three_documents_can_merge(self):
        candidates = [make_candidate("art-1"), make_candidate("art-2"), make_candidate("art-3")]
        result = decide_merges(candidates)

        self.assertEqual(merged_indexes(result), [(0, 1, 2)])
        self.assertEqual(result.possible_duplicates, ())

    def test_separate_clusters_are_decided_on_their_own(self):
        candidates = [
            make_candidate("art-1"),
            make_candidate("art-1", excerpt="Called.", summary="Called.", event_type="contact"),
            make_candidate("art-2"),
            make_candidate("art-2", excerpt="Called.", summary="Called.", event_type="contact"),
        ]
        result = decide_merges(candidates)

        self.assertEqual(merged_indexes(result), [(0, 2), (1, 3)])


class BlockedMergeTests(unittest.TestCase):
    def assert_blocked(self, second, blocker):
        result = decide_merges([make_candidate("art-1"), second])

        self.assertEqual(result.merged, ())
        self.assertEqual(possible_pairs(result), [(0, 1)])
        self.assertEqual(result.possible_duplicates[0].blockers, (blocker,))
        self.assertEqual(result.separate_indexes, (0, 1))

    def test_ambiguous_grounding(self):
        self.assert_blocked(
            make_candidate("art-2", status=GroundingStatus.AMBIGUOUS),
            MergeBlocker.NOT_UNIQUE_GROUNDING,
        )

    def test_different_summary(self):
        self.assert_blocked(make_candidate("art-2", summary="Other."), MergeBlocker.SUMMARY_DISAGREES)

    def test_different_excerpt(self):
        # matching amounts alone no longer make a pair, so this checks the policy directly
        blockers = merge_blockers(make_candidate("art-1"), make_candidate("art-2", excerpt="Check sent."))
        self.assertEqual(blockers, [MergeBlocker.EXCERPT_DISAGREES])

    def test_amount_on_only_one_side(self):
        self.assert_blocked(make_candidate("art-2", amounts=[]), MergeBlocker.AMOUNTS_DISAGREE)

    def test_person_on_only_one_side(self):
        self.assert_blocked(make_candidate("art-2", people=[]), MergeBlocker.PEOPLE_DISAGREE)

    def test_different_locations(self):
        self.assert_blocked(make_candidate("art-2", locations=["Detroit"]), MergeBlocker.LOCATIONS_DISAGREE)

    def test_differently_written_amounts_are_never_paired(self):
        # amounts are literal, so this one isn't even reported as a possible duplicate
        result = decide_merges([make_candidate("art-1"), make_candidate("art-2", amounts=["$500"])])

        self.assertEqual(result.merged, ())
        self.assertEqual(result.possible_duplicates, ())
        self.assertEqual(result.separate_indexes, (0, 1))

    def test_same_amount_installments_stay_separate(self):
        result = decide_merges([
            make_candidate("art-1", excerpt="First $500.00 installment.", summary="First installment."),
            make_candidate("art-2", excerpt="Second $500.00 installment.", summary="Second installment."),
        ])

        self.assertEqual(result.merged, ())
        self.assertEqual(result.possible_duplicates, ())

    def test_one_excerpt_for_different_events_stays_separate(self):
        result = decide_merges([
            make_candidate("art-1", summary="Paid the insured."),
            make_candidate("art-2", summary="Paid the shop."),
        ])

        self.assertEqual(result.merged, ())
        self.assertEqual(possible_pairs(result), [(0, 1)])


class MergeBlockerTests(unittest.TestCase):
    # these can't get past the pair finder today, so they're checked on the policy itself
    def test_different_days(self):
        blockers = merge_blockers(make_candidate("art-1"), make_candidate("art-2", event_date=date(2026, 3, 4)))
        self.assertEqual(blockers, [MergeBlocker.DATE_DISAGREES])

    def test_different_types(self):
        blockers = merge_blockers(make_candidate("art-1"), make_candidate("art-2", event_type="contact"))
        self.assertEqual(blockers, [MergeBlocker.TYPE_DISAGREES])

    def test_same_month_is_not_an_agreed_day(self):
        blockers = merge_blockers(
            make_candidate("art-1", precision=DatePrecision.MONTH),
            make_candidate("art-2", precision=DatePrecision.MONTH),
        )
        self.assertEqual(blockers, [MergeBlocker.DATE_DISAGREES])

    def test_undated_candidates_do_not_agree(self):
        blockers = merge_blockers(
            make_candidate("art-1", event_date=None, precision=DatePrecision.UNKNOWN),
            make_candidate("art-2", event_date=None, precision=DatePrecision.UNKNOWN),
        )
        self.assertEqual(blockers, [MergeBlocker.DATE_DISAGREES])


class CompetingMatchTests(unittest.TestCase):
    def test_exact_pair_with_a_rival_in_the_first_document(self):
        # b could be the same event as a or c, and a and c are in one document
        a = make_candidate("art-1")
        b = make_candidate("art-2")
        c = make_candidate("art-1", summary="A different payment.")
        result = decide_merges([a, b, c])

        self.assertEqual(result.merged, ())
        self.assertEqual(possible_pairs(result), [(0, 1), (1, 2)])
        self.assertEqual(result.possible_duplicates[0].blockers, (MergeBlocker.COMPETING_MATCH,))
        self.assertEqual(
            result.possible_duplicates[1].blockers,
            (MergeBlocker.SUMMARY_DISAGREES, MergeBlocker.COMPETING_MATCH),
        )
        self.assertEqual(result.separate_indexes, (0, 1, 2))

    def test_identical_copies_in_one_document_block_the_merge(self):
        a = make_candidate("art-1")
        b = make_candidate("art-2")
        c = make_candidate("art-1")
        result = decide_merges([a, b, c])

        self.assertEqual(result.merged, ())
        self.assertEqual(possible_pairs(result), [(0, 1), (1, 2)])

    def test_exact_pair_with_a_weaker_third_match(self):
        a = make_candidate("art-1")
        b = make_candidate("art-2")
        c = make_candidate("art-3", summary="A different payment.")
        result = decide_merges([a, b, c])

        self.assertEqual(result.merged, ())
        self.assertEqual(possible_pairs(result), [(0, 1), (0, 2), (1, 2)])
        self.assertIn(MergeBlocker.COMPETING_MATCH, result.possible_duplicates[0].blockers)

    def test_decision_does_not_depend_on_input_order(self):
        a = make_candidate("art-1")
        b = make_candidate("art-2")
        c = make_candidate("art-1", summary="A different payment.")
        orders = ([a, b, c], [a, c, b], [b, a, c], [b, c, a], [c, a, b], [c, b, a])

        for candidates in orders:
            with self.subTest(order=[item.event.summary for item in candidates]):
                result = decide_merges(candidates)
                self.assertEqual(result.merged, ())
                self.assertEqual(len(result.possible_duplicates), 2)

    def test_clean_merge_does_not_depend_on_input_order(self):
        a = make_candidate("art-1")
        b = make_candidate("art-2")
        other = make_candidate("art-3", excerpt="Called.", summary="Called.", event_type="contact")

        for candidates in ([a, b, other], [other, b, a], [b, other, a]):
            with self.subTest():
                result = decide_merges(candidates)
                merged = [item.artifact_id for item in result.merged[0].candidates]
                self.assertCountEqual(merged, ["art-1", "art-2"])


class ResultTests(unittest.TestCase):
    def test_unrelated_candidates_stay_separate_and_unreported(self):
        result = decide_merges([
            make_candidate("art-1", excerpt="A.", amounts=[]),
            make_candidate("art-2", excerpt="B.", amounts=[]),
        ])

        self.assertEqual(result.merged, ())
        self.assertEqual(result.possible_duplicates, ())
        self.assertEqual(result.separate_indexes, (0, 1))

    def test_every_candidate_is_merged_or_separate_exactly_once(self):
        candidates = [
            make_candidate("art-1"),
            make_candidate("art-3", event_date=None, precision=DatePrecision.UNKNOWN),
            make_candidate("art-2"),
            make_candidate("art-4", status=GroundingStatus.UNMATCHED),
        ]
        result = decide_merges(candidates)

        all_indexes = list(result.separate_indexes)
        for group in result.merged:
            all_indexes.extend(group.candidate_indexes)

        self.assertCountEqual(all_indexes, [0, 1, 2, 3])
        self.assertEqual(len(result.candidates), 4)
        for candidate, kept in zip(candidates, result.candidates):
            self.assertIs(candidate, kept)

    def test_inputs_are_not_changed(self):
        candidates = [make_candidate("art-1"), make_candidate("art-2")]
        order_before = list(candidates)
        events_before = [candidate.event.model_dump() for candidate in candidates]

        decide_merges(candidates)

        self.assertEqual(len(candidates), 2)
        for candidate, before in zip(candidates, order_before):
            self.assertIs(candidate, before)
        self.assertEqual([candidate.event.model_dump() for candidate in candidates], events_before)

    def test_empty_input(self):
        result = decide_merges([])

        self.assertEqual(result.candidates, ())
        self.assertEqual(result.merged, ())
        self.assertEqual(result.possible_duplicates, ())
        self.assertEqual(result.separate_indexes, ())

    def test_works_from_case_candidates(self):
        text = "Payment issued on March 3, 2026."

        def make_artifact(artifact_id):
            pages = (PageRange(page_number=1, char_start=0, char_end=len(text)),)
            return Artifact(artifact_id=artifact_id, case_id="case-1", filename="a.txt", text=text, pages=pages)

        event = ExtractedEvent(
            summary="Payment issued.",
            event_type="payment",
            date_text="March 3, 2026",
            event_date="2026-03-03",
            date_precision="day",
            date_basis="explicit",
            excerpt=text,
        )
        extraction = ArtifactExtraction(artifact_date=None, events=[event])
        case = Case(case_id="case-1", artifacts=(make_artifact("art-1"), make_artifact("art-2")))
        report = ExtractionReport(case_id="case-1", model="test/model", prompt_version="extract_v2")
        run = ExtractionRun(report=report, extractions={"art-1": extraction, "art-2": extraction})

        result = decide_merges(build_case_candidates(case, run))

        self.assertEqual(merged_indexes(result), [(0, 1)])


if __name__ == "__main__":
    unittest.main()
