# Tests for checking dates on caller-linked accounts of one occurrence.

import itertools
import json
import unittest
from datetime import date

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    GroundingResult,
    GroundingStatus,
    OccurrenceLink,
    OccurrenceStatus,
    check_linked_dates,
)
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import DateBasis, DatePrecision, Evidence, ExtractedEvent

MARCH_3 = date(2026, 3, 3)
MARCH_5 = date(2026, 3, 5)


def make_candidate(artifact, event_date=MARCH_3, precision=DatePrecision.DAY, status=GroundingStatus.MATCHED,
                   event_index=0, date_text="March 3, 2026"):
    event = ExtractedEvent(
        summary="Vehicle inspected.", event_type="inspection", date_text=date_text, event_date=None,
        date_precision="unknown", date_basis="unknown", excerpt="Vehicle inspected.",
    )
    evidence = None
    match_count = 0
    if status == GroundingStatus.MATCHED:
        evidence = Evidence(artifact_id=artifact, excerpt="Vehicle inspected.", page=1, char_start=4, char_end=22)
        match_count = 1

    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=GroundingResult(status, match_count, evidence),
        resolved_date=ResolvedDate(event_index, event_date, precision, DateBasis.EXPLICIT, event_date is not None),
        artifact_date=None,
        flags=(),
    )


def undated(artifact):
    return make_candidate(artifact, event_date=None, precision=DatePrecision.UNKNOWN, date_text=None)


def check(candidates, pairs):
    return check_linked_dates(candidates, [OccurrenceLink(first, second) for first, second in pairs])


class DateConflictTests(unittest.TestCase):
    def setUp(self):
        self.first = make_candidate("art-a", MARCH_3)
        self.second = make_candidate("art-b", MARCH_5, date_text="March 5, 2026")
        self.result = check([self.first, self.second], [(0, 1)])[0]

    def test_different_dates_are_a_conflict(self):
        self.assertEqual(self.result.status, OccurrenceStatus.DATE_CONFLICT)
        self.assertEqual((self.result.first_index, self.result.second_index), (0, 1))

    def test_each_value_stays_with_its_candidate(self):
        accounts = self.result.accounts

        self.assertEqual([item.candidate_index for item in accounts], [0, 1])
        self.assertEqual([item.artifact_id for item in accounts], ["art-a", "art-b"])
        self.assertEqual([item.event_date for item in accounts], [MARCH_3, MARCH_5])
        self.assertEqual([item.date_text for item in accounts], ["March 3, 2026", "March 5, 2026"])

    def test_original_evidence_is_kept(self):
        self.assertEqual(self.result.accounts[0].evidence, self.first.grounding.evidence)
        self.assertEqual(self.result.accounts[1].evidence, self.second.grounding.evidence)

    def test_uses_the_existing_conflict_model(self):
        conflict = self.result.conflict

        self.assertEqual(conflict.attribute, "event_date")
        self.assertEqual(conflict.values, ["2026-03-03", "2026-03-05"])
        self.assertEqual(conflict.artifact_ids, ["art-a", "art-b"])

    def test_link_is_labelled_unverified(self):
        self.assertEqual(self.result.link_source, "caller_supplied_unverified")

    def test_no_winner_is_chosen(self):
        names = set(self.result.model_dump())
        self.assertFalse(names & {"winner", "chosen_date", "resolved_date", "preferred"})

    def test_result_can_be_saved_as_json(self):
        payload = json.loads(self.result.model_dump_json())

        self.assertEqual(payload["status"], "date_conflict")
        self.assertEqual(payload["conflict"]["values"], ["2026-03-03", "2026-03-05"])
        self.assertEqual(payload["accounts"][1]["event_date"], "2026-03-05")


class AgreementTests(unittest.TestCase):
    def test_equal_dates_are_not_a_conflict(self):
        result = check([make_candidate("art-a"), make_candidate("art-b")], [(0, 1)])[0]

        self.assertEqual(result.status, OccurrenceStatus.DATES_AGREE)
        self.assertIsNone(result.conflict)
        self.assertEqual(len(result.accounts), 2)


class NotComparableTests(unittest.TestCase):
    def assert_not_comparable(self, second):
        result = check([make_candidate("art-a"), second], [(0, 1)])[0]

        self.assertEqual(result.status, OccurrenceStatus.NOT_COMPARABLE)
        self.assertIsNone(result.conflict)
        self.assertIn("candidate 1", result.reason)

    def test_undated_account(self):
        self.assert_not_comparable(undated("art-b"))

    def test_month_precision(self):
        self.assert_not_comparable(make_candidate("art-b", MARCH_5, DatePrecision.MONTH))

    def test_year_precision(self):
        self.assert_not_comparable(make_candidate("art-b", MARCH_5, DatePrecision.YEAR))

    def test_two_undated_accounts(self):
        result = check([undated("art-a"), undated("art-b")], [(0, 1)])[0]
        self.assertEqual(result.status, OccurrenceStatus.NOT_COMPARABLE)

    def test_a_different_month_still_is_not_a_contradiction(self):
        coarse = make_candidate("art-b", date(2026, 7, 1), DatePrecision.MONTH)
        self.assertEqual(check([make_candidate("art-a"), coarse], [(0, 1)])[0].status, OccurrenceStatus.NOT_COMPARABLE)


class GroundingTests(unittest.TestCase):
    def test_each_status_without_a_unique_match(self):
        for status in (GroundingStatus.AMBIGUOUS, GroundingStatus.UNMATCHED, GroundingStatus.INVALID):
            with self.subTest(status=status):
                result = check([make_candidate("art-a"), make_candidate("art-b", MARCH_5, status=status)], [(0, 1)])[0]

                self.assertEqual(result.status, OccurrenceStatus.INSUFFICIENT_GROUNDING)
                self.assertIsNone(result.conflict)
                self.assertIn("candidate 1", result.reason)
                self.assertIsNone(result.accounts[1].evidence)

    def test_grounding_is_checked_before_dates(self):
        ungrounded = make_candidate("art-b", None, DatePrecision.UNKNOWN, GroundingStatus.UNMATCHED)
        self.assertEqual(
            check([make_candidate("art-a"), ungrounded], [(0, 1)])[0].status,
            OccurrenceStatus.INSUFFICIENT_GROUNDING,
        )


class InvalidLinkTests(unittest.TestCase):
    def assert_invalid(self, pair, reason):
        result = check([make_candidate("art-a"), make_candidate("art-b", MARCH_5)], [pair])[0]

        self.assertEqual(result.status, OccurrenceStatus.INVALID_LINK)
        self.assertIn(reason, result.reason)
        self.assertEqual(result.accounts, [])
        self.assertIsNone(result.conflict)

    def test_index_too_large(self):
        self.assert_invalid((0, 2), "out of range")

    def test_negative_index(self):
        self.assert_invalid((-1, 0), "out of range")

    def test_self_pair(self):
        self.assert_invalid((1, 1), "itself")

    def test_bad_pair_does_not_stop_a_good_one(self):
        results = check([make_candidate("art-a"), make_candidate("art-b", MARCH_5)], [(0, 9), (0, 1)])

        self.assertEqual(
            [item.status for item in results],
            [OccurrenceStatus.DATE_CONFLICT, OccurrenceStatus.INVALID_LINK],
        )


class CanonicalPairTests(unittest.TestCase):
    def setUp(self):
        self.candidates = [make_candidate("art-a"), make_candidate("art-b", MARCH_5)]

    def test_reversed_pair_is_stored_smaller_index_first(self):
        result = check(self.candidates, [(1, 0)])[0]
        self.assertEqual((result.first_index, result.second_index), (0, 1))

    def test_duplicate_and_reversed_pairs_are_checked_once(self):
        self.assertEqual(len(check(self.candidates, [(0, 1), (1, 0), (0, 1)])), 1)

    def test_reversed_pair_gives_the_same_result(self):
        self.assertEqual(check(self.candidates, [(1, 0)]), check(self.candidates, [(0, 1)]))


class MultipleAccountTests(unittest.TestCase):
    def test_every_linked_pair_is_checked_on_its_own(self):
        candidates = [make_candidate("art-a"), make_candidate("art-b"), make_candidate("art-c", MARCH_5)]
        results = check(candidates, [(0, 1), (0, 2), (1, 2)])

        self.assertEqual(
            [(item.first_index, item.second_index, item.status) for item in results],
            [
                (0, 1, OccurrenceStatus.DATES_AGREE),
                (0, 2, OccurrenceStatus.DATE_CONFLICT),
                (1, 2, OccurrenceStatus.DATE_CONFLICT),
            ],
        )

    def test_pairs_are_not_inferred_from_other_pairs(self):
        candidates = [make_candidate("art-a"), make_candidate("art-b"), make_candidate("art-c", MARCH_5)]
        results = check(candidates, [(0, 1), (1, 2)])

        self.assertEqual([(item.first_index, item.second_index) for item in results], [(0, 1), (1, 2)])

    def test_two_accounts_in_one_document_can_be_checked(self):
        candidates = [make_candidate("art-a"), make_candidate("art-a", MARCH_5, event_index=1)]
        self.assertEqual(check(candidates, [(0, 1)])[0].status, OccurrenceStatus.DATE_CONFLICT)


class SeparateEventTests(unittest.TestCase):
    def test_different_dates_without_a_link_are_not_conflicts(self):
        candidates = [make_candidate("art-a", MARCH_3), make_candidate("art-b", MARCH_5)]
        self.assertEqual(check(candidates, []), [])

    def test_a_link_between_separate_events_is_still_only_an_unverified_proposal(self):
        # a first and a second inspection really are separate. if a caller wrongly links
        # them we report a conflict, but the label says nobody verified they are one event
        first_inspection = make_candidate("art-a", MARCH_3)
        second_inspection = make_candidate("art-b", MARCH_5)
        result = check([first_inspection, second_inspection], [(0, 1)])[0]

        self.assertEqual(result.status, OccurrenceStatus.DATE_CONFLICT)
        self.assertEqual(result.link_source, "caller_supplied_unverified")


class GeneralTests(unittest.TestCase):
    def test_every_order_gives_the_same_outcome_when_links_are_remapped(self):
        items = [
            make_candidate("art-a", MARCH_3),
            make_candidate("art-b", MARCH_5),
            make_candidate("art-c", MARCH_3),
            make_candidate("art-d", MARCH_5, DatePrecision.MONTH),
        ]
        real_pairs = [("art-a", "art-b"), ("art-a", "art-c"), ("art-c", "art-d")]
        expected = {
            ("art-a", "art-b"): (OccurrenceStatus.DATE_CONFLICT, ["2026-03-03", "2026-03-05"], ["art-a", "art-b"]),
            ("art-a", "art-c"): (OccurrenceStatus.DATES_AGREE, None, None),
            ("art-c", "art-d"): (OccurrenceStatus.NOT_COMPARABLE, None, None),
        }

        for order in itertools.permutations(items):
            position = {item.artifact_id: index for index, item in enumerate(order)}
            pairs = [(position[first], position[second]) for first, second in real_pairs]
            found = {}

            for result in check(list(order), pairs):
                key = tuple(item.artifact_id for item in result.accounts)
                values = result.conflict.values if result.conflict else None
                artifact_ids = result.conflict.artifact_ids if result.conflict else None
                found[key] = (result.status, values, artifact_ids)

            self.assertEqual(found, expected)

    def test_inputs_are_not_changed(self):
        first = make_candidate("art-a")
        second = make_candidate("art-b", MARCH_5)
        candidates = [first, second]
        links = [OccurrenceLink(1, 0)]
        events_before = [first.event.model_dump(), second.event.model_dump()]
        dates_before = [first.resolved_date, second.resolved_date]
        flags_before = [first.flags, second.flags]

        check_linked_dates(candidates, links)

        self.assertIs(candidates[0], first)
        self.assertIs(candidates[1], second)
        self.assertEqual([first.event.model_dump(), second.event.model_dump()], events_before)
        self.assertEqual([first.resolved_date, second.resolved_date], dates_before)
        self.assertEqual([first.flags, second.flags], flags_before)
        self.assertEqual(links, [OccurrenceLink(1, 0)])

    def test_no_links_and_no_candidates(self):
        self.assertEqual(check_linked_dates([], []), [])


if __name__ == "__main__":
    unittest.main()
