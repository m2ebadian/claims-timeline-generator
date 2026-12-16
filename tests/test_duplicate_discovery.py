# Tests for wider potential-duplicate discovery. The fixture holds developer-reviewed
# examples, it is not AO ground truth. Merging must stay exactly as strict as before.

import json
import unittest
from datetime import date
from pathlib import Path

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    DuplicateSignal,
    GroundingResult,
    GroundingStatus,
    MergeBlocker,
    decide_merges,
    find_potential_duplicate_pairs,
    group_potential_duplicates,
)
from timeline_pipeline.assembly.duplicates import discovery_signals, person_names
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import DateBasis, DatePrecision, Evidence, ExtractedEvent

FIXTURE = Path(__file__).parent / "fixtures" / "auto_claim_1_duplicate_review.json"
LONG_TEXT = "Technician replaced the damaged bumper cover and rear panel."
REWORDED = "The shop replaced a damaged bumper cover plus the rear panel."


def make_candidate(artifact, summary, excerpt, event_type="repair", event_date=date(2026, 5, 1),
                   amounts=(), people=(), locations=()):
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
    evidence = Evidence(artifact_id=artifact, excerpt=excerpt, page=1, char_start=0, char_end=len(excerpt))
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=GroundingResult(GroundingStatus.MATCHED, 1, evidence),
        resolved_date=ResolvedDate(0, event_date, DatePrecision.DAY, DateBasis.EXPLICIT, True),
        artifact_date=None,
        flags=(),
    )


def load_fixture():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    candidates = {}
    for key, item in data["candidates"].items():
        candidates[key] = make_candidate(
            item["artifact"],
            item["summary"],
            item["excerpt"],
            event_type=item["event_type"],
            event_date=date.fromisoformat(item["event_date"]),
            amounts=item["amounts"],
            people=item["people"],
            locations=item["locations"],
        )
    return data, candidates


class ReviewedFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.candidates = load_fixture()

    def signals(self, entry):
        return discovery_signals(self.candidates[entry["first"]], self.candidates[entry["second"]])

    def test_fixture_says_it_is_not_ground_truth(self):
        self.assertIn("NOT official AO ground truth", self.data["note"])

    def test_representative_reworded_duplicates_are_found(self):
        for entry in self.data["duplicates"]:
            if entry["must_find"]:
                with self.subTest(topic=entry["topic"]):
                    self.assertIn(DuplicateSignal.SIMILAR_TEXT, self.signals(entry))

    def test_hard_negatives_are_not_proposed_by_text(self):
        for entry in self.data["not_duplicates"]:
            with self.subTest(topic=entry["topic"]):
                self.assertNotIn(DuplicateSignal.SIMILAR_TEXT, self.signals(entry))

    def test_live_negatives_are_not_paired_at_all(self):
        for entry in self.data["not_duplicates"]:
            if entry["first"].startswith("live_"):
                with self.subTest(topic=entry["topic"]):
                    self.assertEqual(self.signals(entry), [])

    def test_equal_value_payments_are_not_proposed(self):
        entry = [item for item in self.data["not_duplicates"] if item["first"] == "payment_shop"][0]
        first = self.candidates[entry["first"]]
        second = self.candidates[entry["second"]]

        self.assertEqual(self.signals(entry), [])
        self.assertEqual(decide_merges([first, second]).possible_duplicates, ())

    def test_nothing_in_the_fixture_gets_merged(self):
        result = decide_merges(list(self.candidates.values()))

        self.assertEqual(result.merged, ())
        self.assertEqual(len(result.separate_indexes), len(self.candidates))


class SimilarTextRuleTests(unittest.TestCase):
    def test_reworded_descriptions_are_proposed_with_reasons(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT, locations=["Main Shop"])
        second = make_candidate("art-2", REWORDED, REWORDED, locations=["main  shop"])

        self.assertEqual(
            discovery_signals(first, second),
            [DuplicateSignal.SIMILAR_TEXT, DuplicateSignal.SHARED_LOCATION],
        )

    def test_same_date_and_type_alone_is_not_enough(self):
        first = make_candidate("art-1", "Called the insured.", "Called the insured.")
        second = make_candidate("art-2", "Emailed the shop.", "Emailed the shop.")

        self.assertEqual(discovery_signals(first, second), [])

    def test_identical_template_summary_does_not_count_as_similar_text(self):
        first = make_candidate("art-1", "Something happened today.", "Called the insured.")
        second = make_candidate("art-2", "Something happened today.", "Called the shop.")

        self.assertEqual(discovery_signals(first, second), [])

    def test_one_shared_person_alone_is_not_enough(self):
        first = make_candidate("art-1", "Dana Whitfield called.", "Dana Whitfield called.", people=["Dana Whitfield"])
        second = make_candidate("art-2", "Dana Whitfield emailed.", "Dana Whitfield emailed.", people=["Dana Whitfield"])

        self.assertEqual(discovery_signals(first, second), [])

    def test_shared_amount_alone_is_not_enough(self):
        first = make_candidate("art-1", "Fee charged.", "Fee charged.", amounts=["$5.00", "$1.00"])
        second = make_candidate("art-2", "Refund sent.", "Refund sent.", amounts=["$5.00", "$2.00"])

        self.assertEqual(discovery_signals(first, second), [])

    def test_amount_lists_with_a_common_value_can_match(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT, amounts=["$10.00", "$2.00"])
        second = make_candidate("art-2", REWORDED, REWORDED, amounts=["$10.00", "$12.00"])

        signals = discovery_signals(first, second)

        self.assertIn(DuplicateSignal.SIMILAR_TEXT, signals)
        self.assertIn(DuplicateSignal.SHARED_AMOUNT, signals)

    def test_amounts_with_nothing_in_common_block_the_text_match(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT, amounts=["$10.00"])
        second = make_candidate("art-2", REWORDED, REWORDED, amounts=["$20.00"])

        self.assertEqual(discovery_signals(first, second), [])

    def test_role_words_do_not_make_different_people(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT, people=["insured Jordan Ellis"])
        second = make_candidate("art-2", REWORDED, REWORDED, people=["driver Jordan Ellis"])

        self.assertEqual(person_names(first), {"jordan ellis"})
        self.assertIn(DuplicateSignal.SHARED_PERSON, discovery_signals(first, second))

    def test_different_participants_do_not_block_the_text_match(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT, people=["A. Rivera"])
        second = make_candidate("art-2", REWORDED, REWORDED, people=["Jordan Ellis"])

        self.assertEqual(discovery_signals(first, second), [DuplicateSignal.SIMILAR_TEXT])

    def test_existing_signals_are_kept(self):
        first = make_candidate("art-1", "One.", "Same words.")
        second = make_candidate("art-2", "Two.", "Same words.")

        self.assertEqual(discovery_signals(first, second), [DuplicateSignal.SAME_EXCERPT])

    def test_same_document_is_never_paired(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT)
        second = make_candidate("art-1", REWORDED, REWORDED)

        self.assertEqual(discovery_signals(first, second), [])

    def test_different_dates_are_not_paired(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT)
        second = make_candidate("art-2", REWORDED, REWORDED, event_date=date(2026, 5, 2))

        self.assertEqual(discovery_signals(first, second), [])

    def test_different_types_are_not_paired(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT)
        second = make_candidate("art-2", REWORDED, REWORDED, event_type="other")

        self.assertEqual(discovery_signals(first, second), [])


class SameAmountsAreSupportOnlyTests(unittest.TestCase):
    def test_kept_as_support_for_a_same_excerpt_pair(self):
        first = make_candidate("art-1", "One.", "Same words.", amounts=["$5.00"])
        second = make_candidate("art-2", "Two.", "Same words.", amounts=["$5.00"])

        self.assertEqual(
            discovery_signals(first, second),
            [DuplicateSignal.SAME_EXCERPT, DuplicateSignal.SAME_AMOUNTS],
        )

    def test_kept_as_support_for_a_similar_text_pair(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT, amounts=["$5.00"])
        second = make_candidate("art-2", REWORDED, REWORDED, amounts=["$5.00"])

        self.assertEqual(
            discovery_signals(first, second),
            [DuplicateSignal.SIMILAR_TEXT, DuplicateSignal.SAME_AMOUNTS],
        )

    def test_separate_equal_value_payments_are_not_a_pair(self):
        first = make_candidate("art-1", "Paid the tow yard.", "Paid the tow yard.", "payment", amounts=["$5.00"])
        second = make_candidate("art-2", "Refunded the renter.", "Refunded the renter.", "payment", amounts=["$5.00"])

        self.assertEqual(discovery_signals(first, second), [])


class NegationTests(unittest.TestCase):
    ISSUED = "Payment of the repair invoice was issued to the shop."
    NOT_ISSUED = "Payment of the repair invoice was not issued to the shop."

    def test_affirmative_and_negative_are_not_similar(self):
        first = make_candidate("art-1", self.ISSUED, self.ISSUED, "payment")
        second = make_candidate("art-2", self.NOT_ISSUED, self.NOT_ISSUED, "payment")

        self.assertEqual(discovery_signals(first, second), [])

    def test_contractions_count_as_negation(self):
        wasnt = "Payment of the repair invoice wasn't issued to the shop."
        first = make_candidate("art-1", self.ISSUED, self.ISSUED, "payment")
        second = make_candidate("art-2", wasnt, wasnt, "payment")

        self.assertEqual(discovery_signals(first, second), [])

    def test_words_between_the_negation_and_the_verb_are_skipped(self):
        later = "Payment of the repair invoice has not yet been issued to the shop."
        first = make_candidate("art-1", self.ISSUED, self.ISSUED, "payment")
        second = make_candidate("art-2", later, later, "payment")

        self.assertEqual(discovery_signals(first, second), [])

    def test_two_negative_descriptions_can_still_match(self):
        reworded = "The repair invoice payment was not issued to that shop."
        first = make_candidate("art-1", self.NOT_ISSUED, self.NOT_ISSUED, "payment")
        second = make_candidate("art-2", reworded, reworded, "payment")

        self.assertIn(DuplicateSignal.SIMILAR_TEXT, discovery_signals(first, second))

    def test_unrelated_negative_clause_does_not_block_a_reworded_duplicate(self):
        with_clause = REWORDED + " No injury was reported."
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT)
        second = make_candidate("art-2", with_clause, with_clause)

        self.assertIn(DuplicateSignal.SIMILAR_TEXT, discovery_signals(first, second))

    def test_no_as_short_for_number_is_not_negation(self):
        numbered = "Claim No. issued payment of the repair invoice to the shop."
        first = make_candidate("art-1", self.ISSUED, self.ISSUED, "payment")
        second = make_candidate("art-2", numbered, numbered, "payment")

        self.assertIn(DuplicateSignal.SIMILAR_TEXT, discovery_signals(first, second))

    def test_identical_excerpt_with_opposite_summaries_never_merges(self):
        first = make_candidate("art-1", self.ISSUED, "Check 12 on file.", "payment")
        second = make_candidate("art-2", self.NOT_ISSUED, "Check 12 on file.", "payment")
        result = decide_merges([first, second])

        self.assertEqual(result.merged, ())
        self.assertEqual(result.possible_duplicates[0].blockers, (MergeBlocker.SUMMARY_DISAGREES,))

    def test_original_text_is_not_changed(self):
        first = make_candidate("art-1", self.ISSUED, self.ISSUED, "payment")
        second = make_candidate("art-2", self.NOT_ISSUED, self.NOT_ISSUED, "payment")
        evidence = second.grounding.evidence

        discovery_signals(first, second)

        self.assertEqual(second.event.summary, self.NOT_ISSUED)
        self.assertEqual(second.event.excerpt, self.NOT_ISSUED)
        self.assertIs(second.grounding.evidence, evidence)


class MergingStaysStrictTests(unittest.TestCase):
    def test_similar_text_pair_is_reported_but_not_merged(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT)
        second = make_candidate("art-2", REWORDED, REWORDED)
        result = decide_merges([first, second])

        self.assertEqual(result.merged, ())
        self.assertEqual(len(result.possible_duplicates), 1)
        self.assertEqual(result.possible_duplicates[0].pair.signals, (DuplicateSignal.SIMILAR_TEXT,))
        self.assertEqual(
            result.possible_duplicates[0].blockers,
            (MergeBlocker.SUMMARY_DISAGREES, MergeBlocker.EXCERPT_DISAGREES),
        )

    def test_similar_third_candidate_blocks_an_exact_pair(self):
        first = make_candidate("art-1", LONG_TEXT, LONG_TEXT)
        second = make_candidate("art-2", LONG_TEXT, LONG_TEXT)
        third = make_candidate("art-3", REWORDED, REWORDED)
        result = decide_merges([first, second, third])

        self.assertEqual(result.merged, ())
        self.assertIn(MergeBlocker.COMPETING_MATCH, result.possible_duplicates[0].blockers)

    def test_exact_pair_still_merges(self):
        result = decide_merges([
            make_candidate("art-1", LONG_TEXT, LONG_TEXT),
            make_candidate("art-2", LONG_TEXT, LONG_TEXT),
        ])

        self.assertEqual([group.candidate_indexes for group in result.merged], [(0, 1)])

    def test_greedy_grouping_does_not_use_text_similarity(self):
        groups = group_potential_duplicates([
            make_candidate("art-1", LONG_TEXT, LONG_TEXT),
            make_candidate("art-2", REWORDED, REWORDED),
        ])

        self.assertEqual(len(groups), 2)

    def test_candidates_and_their_text_are_not_changed(self):
        candidates = [
            make_candidate("art-1", LONG_TEXT, LONG_TEXT, people=["insured Jordan Ellis"]),
            make_candidate("art-2", REWORDED, REWORDED),
        ]
        before = [candidate.event.model_dump() for candidate in candidates]
        evidence_before = [candidate.grounding.evidence for candidate in candidates]
        originals = list(candidates)

        find_potential_duplicate_pairs(candidates)

        for candidate, original in zip(candidates, originals):
            self.assertIs(candidate, original)
        self.assertEqual([candidate.event.model_dump() for candidate in candidates], before)
        self.assertEqual([candidate.grounding.evidence for candidate in candidates], evidence_before)


if __name__ == "__main__":
    unittest.main()
