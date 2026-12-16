# Tests for SG-4 potential duplicate grouping. Nothing gets merged here.

import unittest
from datetime import date

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    DuplicateSignal,
    PotentialDuplicatePair,
    find_potential_duplicate_pairs,
    GroundingResult,
    GroundingStatus,
    group_potential_duplicates,
)
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import DateBasis, DatePrecision, ExtractedEvent

EVENT_DATE = date(2026, 3, 3)


def make_candidate(
    artifact_id,
    excerpt="Payment issued.",
    event_type="payment",
    event_date=EVENT_DATE,
    precision=DatePrecision.DAY,
    status=GroundingStatus.MATCHED,
    amounts=(),
    people=(),
    summary="Something happened.",
    locations=(),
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
    resolved = ResolvedDate(0, event_date, precision, DateBasis.EXPLICIT, event_date is not None)
    return AssemblyCandidate(
        artifact_id=artifact_id,
        event=event,
        grounding=GroundingResult(status),
        resolved_date=resolved,
        artifact_date=None,
        flags=(),
    )


def group_sizes(candidates):
    return [len(group.candidates) for group in group_potential_duplicates(candidates)]


class PotentialDuplicateTests(unittest.TestCase):
    def test_same_excerpt_in_two_documents(self):
        first = make_candidate("art-1")
        second = make_candidate("art-2")
        groups = group_potential_duplicates([first, second])

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].candidates, (first, second))
        self.assertEqual(groups[0].signals, (DuplicateSignal.SAME_EXCERPT,))

    def test_same_amounts_alone_do_not_group(self):
        first = make_candidate("art-1", excerpt="Paid $500.", amounts=["$500.00"])
        second = make_candidate("art-2", excerpt="Check for $500 sent.", amounts=["$500.00"])

        self.assertEqual(group_sizes([first, second]), [1, 1])
        self.assertEqual(find_potential_duplicate_pairs([first, second]), [])

    def test_both_signals_are_reported(self):
        first = make_candidate("art-1", amounts=["$500.00"])
        second = make_candidate("art-2", amounts=["$500.00"])
        groups = group_potential_duplicates([first, second])

        self.assertEqual(
            groups[0].signals,
            (DuplicateSignal.SAME_EXCERPT, DuplicateSignal.SAME_AMOUNTS),
        )

    def test_excerpt_comparison_ignores_case_and_spacing_but_keeps_originals(self):
        first = make_candidate("art-1", excerpt="Payment  issued.")
        second = make_candidate("art-2", excerpt="payment\r\nissued.")
        groups = group_potential_duplicates([first, second])

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].candidates[0].event.excerpt, "Payment  issued.")
        self.assertEqual(groups[0].candidates[1].event.excerpt, "payment\r\nissued.")

    def test_three_documents_form_one_group(self):
        candidates = [make_candidate("art-1"), make_candidate("art-2"), make_candidate("art-3")]
        self.assertEqual(group_sizes(candidates), [3])

    def test_ambiguous_candidates_can_group(self):
        candidates = [
            make_candidate("art-1", status=GroundingStatus.AMBIGUOUS),
            make_candidate("art-2", status=GroundingStatus.MATCHED),
        ]
        self.assertEqual(group_sizes(candidates), [2])

    def test_shared_person_is_not_a_conflict(self):
        candidates = [
            make_candidate("art-1", people=["Dana Whitfield", "Maria Lopez"]),
            make_candidate("art-2", people=["dana  whitfield"]),
        ]
        self.assertEqual(group_sizes(candidates), [2])


class KeptSeparateTests(unittest.TestCase):
    def assert_separate(self, first, second):
        groups = group_potential_duplicates([first, second])

        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0].signals, ())
        self.assertEqual(groups[1].signals, ())

    def test_same_date_and_type_alone(self):
        self.assert_separate(
            make_candidate("art-1", excerpt="Called the insured."),
            make_candidate("art-2", excerpt="Called the shop."),
        )

    def test_same_excerpt_with_different_amounts(self):
        self.assert_separate(
            make_candidate("art-1", amounts=["$500.00"]),
            make_candidate("art-2", amounts=["$700.00"]),
        )

    def test_same_amount_with_different_people(self):
        self.assert_separate(
            make_candidate("art-1", excerpt="Paid A.", amounts=["$500.00"], people=["Maria Lopez"]),
            make_candidate("art-2", excerpt="Paid B.", amounts=["$500.00"], people=["Dana Whitfield"]),
        )

    def test_same_document(self):
        self.assert_separate(make_candidate("art-1"), make_candidate("art-1"))

    def test_different_dates(self):
        self.assert_separate(
            make_candidate("art-1"),
            make_candidate("art-2", event_date=date(2026, 3, 4)),
        )

    def test_different_event_types(self):
        self.assert_separate(
            make_candidate("art-1"),
            make_candidate("art-2", event_type="contact"),
        )

    def test_undated_candidates(self):
        self.assert_separate(
            make_candidate("art-1", event_date=None, precision=DatePrecision.UNKNOWN),
            make_candidate("art-2", event_date=None, precision=DatePrecision.UNKNOWN),
        )

    def test_month_precision_dates(self):
        self.assert_separate(
            make_candidate("art-1", precision=DatePrecision.MONTH),
            make_candidate("art-2", precision=DatePrecision.MONTH),
        )

    def test_unmatched_and_invalid_candidates(self):
        for status in (GroundingStatus.UNMATCHED, GroundingStatus.INVALID):
            with self.subTest(status=status):
                self.assert_separate(
                    make_candidate("art-1", status=status),
                    make_candidate("art-2", status=status),
                )

    def test_empty_amounts_are_not_a_signal(self):
        self.assert_separate(
            make_candidate("art-1", excerpt="Paid A."),
            make_candidate("art-2", excerpt="Paid B."),
        )


class GroupingRulesTests(unittest.TestCase):
    def test_every_member_has_to_pair_up(self):
        # all three share an excerpt, but first and third have different amounts
        first = make_candidate("art-1", amounts=["$500.00"])
        second = make_candidate("art-2")
        third = make_candidate("art-3", amounts=["$700.00"])
        groups = group_potential_duplicates([first, second, third])

        self.assertEqual(groups[0].candidates, (first, second))
        self.assertEqual(groups[1].candidates, (third,))

    def test_group_holds_one_candidate_per_document(self):
        first = make_candidate("art-1")
        second = make_candidate("art-2")
        third = make_candidate("art-1")
        groups = group_potential_duplicates([first, second, third])

        self.assertEqual(groups[0].candidates, (first, second))
        self.assertEqual(groups[1].candidates, (third,))

    def test_every_candidate_is_kept_once_in_order(self):
        candidates = [
            make_candidate("art-1"),
            make_candidate("art-1", excerpt="Other."),
            make_candidate("art-2"),
            make_candidate("art-3", event_date=None, precision=DatePrecision.UNKNOWN),
            make_candidate("art-2", status=GroundingStatus.UNMATCHED),
        ]
        groups = group_potential_duplicates(candidates)
        kept = [candidate for group in groups for candidate in group.candidates]

        self.assertEqual(len(kept), len(candidates))
        for candidate in candidates:
            self.assertEqual(sum(1 for item in kept if item is candidate), 1)
        self.assertIs(groups[0].candidates[1], candidates[2])
        self.assertIs(groups[1].candidates[0], candidates[1])

    def test_input_list_is_not_changed(self):
        candidates = [make_candidate("art-1"), make_candidate("art-2")]
        before = list(candidates)

        group_potential_duplicates(candidates)

        self.assertEqual(candidates, before)

    def test_no_candidates(self):
        self.assertEqual(group_potential_duplicates([]), [])


# These show known limits of the grouping. A group here is NOT a confirmed duplicate,
# so a merge step can't treat these results as correct.
class KnownLimitationTests(unittest.TestCase):
    def test_separate_payments_with_similar_wording_can_still_pair_by_text(self):
        first = make_candidate(
            "art-1",
            excerpt="First installment of $500.00 issued by adjuster Dana Whitfield.",
            amounts=["$500.00"],
            people=["Dana Whitfield"],
            summary="First installment paid.",
        )
        second = make_candidate(
            "art-2",
            excerpt="Second installment of $500.00 issued by adjuster Dana Whitfield.",
            amounts=["$500.00"],
            people=["Dana Whitfield"],
            summary="Second installment paid.",
        )
        pairs = find_potential_duplicate_pairs([first, second])

        self.assertEqual(group_sizes([first, second]), [1, 1])
        self.assertEqual(len(pairs), 1)
        self.assertIn(DuplicateSignal.SIMILAR_TEXT, pairs[0].signals)
        self.assertIn(DuplicateSignal.SAME_AMOUNTS, pairs[0].signals)

    def test_different_events_with_the_same_excerpt_can_group(self):
        excerpt = "Adjuster called the insured in Lansing and the shop in Detroit."
        first = make_candidate(
            "art-1",
            excerpt=excerpt,
            event_type="contact",
            summary="Adjuster called the insured.",
            locations=["Lansing"],
        )
        second = make_candidate(
            "art-2",
            excerpt=excerpt,
            event_type="contact",
            summary="Adjuster called the shop.",
            locations=["Detroit"],
        )
        groups = group_potential_duplicates([first, second])

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].candidates, (first, second))
        self.assertEqual(groups[0].signals, (DuplicateSignal.SAME_EXCERPT,))

    def make_bridge_candidates(self):
        # all share an excerpt, but left and right have different amounts so they can't pair
        left = make_candidate("art-1", amounts=["$500.00"])
        right = make_candidate("art-2", amounts=["$700.00"])
        bridge = make_candidate("art-3")
        return left, right, bridge

    def test_candidate_matching_two_groups_only_joins_the_first(self):
        left, right, bridge = self.make_bridge_candidates()

        groups = group_potential_duplicates([left, right, bridge])
        self.assertEqual([group.candidates for group in groups], [(left, bridge), (right,)])

        groups = group_potential_duplicates([right, left, bridge])
        self.assertEqual([group.candidates for group in groups], [(right, bridge), (left,)])

    def test_reversing_input_order_can_change_the_grouping(self):
        left, right, bridge = self.make_bridge_candidates()

        forward = group_potential_duplicates([left, right, bridge])
        backward = group_potential_duplicates([bridge, right, left])

        self.assertEqual([group.candidates for group in forward], [(left, bridge), (right,)])
        self.assertEqual([group.candidates for group in backward], [(bridge, right), (left,)])


class PairFinderTests(unittest.TestCase):
    def make_bridge_candidates(self):
        # all share an excerpt, but a and c have different amounts so they can't pair
        a = make_candidate("art-1", amounts=["$500.00"])
        b = make_candidate("art-2")
        c = make_candidate("art-3", amounts=["$700.00"])
        return a, b, c

    def relationships(self, candidates):
        found = []
        for pair in find_potential_duplicate_pairs(candidates):
            first = candidates[pair.first_index].artifact_id
            second = candidates[pair.second_index].artifact_id
            found.append((frozenset([first, second]), pair.signals))
        return found

    def test_bridge_keeps_both_relationships(self):
        self.assertEqual(find_potential_duplicate_pairs(list(self.make_bridge_candidates())), [
            PotentialDuplicatePair(0, 1, (DuplicateSignal.SAME_EXCERPT,)),
            PotentialDuplicatePair(1, 2, (DuplicateSignal.SAME_EXCERPT,)),
        ])

    def test_reversed_input_keeps_the_same_relationships(self):
        a, b, c = self.make_bridge_candidates()
        forward = self.relationships([a, b, c])
        backward = self.relationships([c, b, a])

        self.assertEqual(len(forward), 2)
        self.assertCountEqual(forward, backward)

    def test_every_input_order_keeps_the_bridge(self):
        a, b, c = self.make_bridge_candidates()
        expected = self.relationships([a, b, c])

        for candidates in ([a, c, b], [b, a, c], [b, c, a], [c, a, b]):
            with self.subTest(order=[item.artifact_id for item in candidates]):
                self.assertCountEqual(self.relationships(candidates), expected)

    def test_all_matching_candidates_give_each_pair_once(self):
        candidates = [make_candidate("art-1"), make_candidate("art-2"), make_candidate("art-3")]
        pairs = find_potential_duplicate_pairs(candidates)

        self.assertEqual(
            [(pair.first_index, pair.second_index) for pair in pairs],
            [(0, 1), (0, 2), (1, 2)],
        )

    def test_no_matches(self):
        candidates = [
            make_candidate("art-1", excerpt="Called the insured."),
            make_candidate("art-2", excerpt="Called the shop."),
        ]
        self.assertEqual(find_potential_duplicate_pairs(candidates), [])

    def test_one_candidate_is_never_paired_with_itself(self):
        self.assertEqual(find_potential_duplicate_pairs([make_candidate("art-1")]), [])

    def test_same_object_twice_is_not_a_pair(self):
        candidate = make_candidate("art-1")
        self.assertEqual(find_potential_duplicate_pairs([candidate, candidate]), [])

    def test_empty_input(self):
        self.assertEqual(find_potential_duplicate_pairs([]), [])

    def test_inputs_are_not_changed(self):
        candidates = list(self.make_bridge_candidates())
        order_before = list(candidates)
        events_before = [candidate.event.model_dump() for candidate in candidates]

        find_potential_duplicate_pairs(candidates)

        self.assertEqual(len(candidates), len(order_before))
        for candidate, before in zip(candidates, order_before):
            self.assertIs(candidate, before)
        self.assertEqual([candidate.event.model_dump() for candidate in candidates], events_before)


if __name__ == "__main__":
    unittest.main()
