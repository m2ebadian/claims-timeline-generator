# Tests for proposing date anchors from relative.anchor text. Nothing gets resolved here.

import itertools
import json
import unittest
from datetime import date

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    CandidateLink,
    DiscoveryStatus,
    GroundingResult,
    GroundingStatus,
    LinkStatus,
    discover_anchors,
    resolve_linked_dates,
)
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import DateBasis, DatePrecision, Evidence, ExtractedEvent

ANCHOR_DATE = date(2026, 3, 3)


def make_grounding(artifact, status):
    if status == GroundingStatus.MATCHED:
        evidence = Evidence(artifact_id=artifact, excerpt="Text.", page=1, char_start=0, char_end=5)
        return GroundingResult(status, 1, evidence)
    return GroundingResult(status)


def make_event_candidate(artifact, event_type="inspection", event_date=ANCHOR_DATE,
                         precision=DatePrecision.DAY, status=GroundingStatus.MATCHED, excerpt="Text."):
    event = ExtractedEvent(
        summary="Something happened.",
        event_type=event_type,
        date_text=None,
        event_date=None,
        date_precision="unknown",
        date_basis="unknown",
        excerpt=excerpt,
    )
    resolved = event_date is not None
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=make_grounding(artifact, status),
        resolved_date=ResolvedDate(0, event_date, precision, DateBasis.EXPLICIT, resolved),
        artifact_date=None,
        flags=(),
    )


def make_dependent(artifact="art-dep", anchor="the inspection", event_type="repair", offset=7):
    event = ExtractedEvent(
        summary="Repairs began.",
        event_type=event_type,
        date_text="seven days after the inspection",
        event_date=None,
        date_precision="day",
        date_basis="relative",
        relative={"offset_days": offset, "anchor": anchor},
        excerpt="Text.",
    )
    unresolved = ResolvedDate(0, None, DatePrecision.UNKNOWN, DateBasis.RELATIVE, False, "needs an anchor")
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=make_grounding(artifact, GroundingStatus.MATCHED),
        resolved_date=unresolved,
        artifact_date=None,
        flags=(),
    )


def match_artifacts(discovery):
    return [match.artifact_id for match in discovery.matches]


class OneMatchTests(unittest.TestCase):
    def test_one_inspection_is_proposed(self):
        discovery = discover_anchors([make_event_candidate("art-a"), make_dependent()])[0]

        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH)
        self.assertEqual(discovery.dependent_index, 1)
        self.assertEqual(discovery.dependent_artifact_id, "art-dep")
        self.assertEqual(discovery.anchor_text, "the inspection")
        self.assertEqual(discovery.matches[0].anchor_index, 0)
        self.assertEqual(discovery.matches[0].artifact_id, "art-a")
        self.assertEqual(discovery.matches[0].event_date, ANCHOR_DATE)
        self.assertIn("inspection", discovery.matches[0].reason)
        self.assertEqual(discovery.excluded, [])

    def test_each_phrase_finds_its_event_type(self):
        cases = [
            ("the payment", "payment"),
            ("the estimate", "estimate"),
            ("the loss", "loss"),
            ("the accident", "loss"),
            ("the collision", "loss"),
            ("inspection", "inspection"),
            ("the storm", "loss"),
            ("the hail storm", "loss"),
            ("the fire", "loss"),
            ("the theft", "loss"),
            ("the break-in", "loss"),
            ("the crash", "loss"),
        ]
        for anchor, event_type in cases:
            with self.subTest(anchor=anchor):
                candidates = [make_event_candidate("art-a", event_type), make_dependent(anchor=anchor)]
                self.assertEqual(discover_anchors(candidates)[0].status, DiscoveryStatus.SINGLE_MATCH)

    def test_vehicle_inspection_stays_unsupported(self):
        # a planned inspection can be moved (L1test-MINT-03), so this stays a reviewer's call
        candidates = [make_event_candidate("art-a"), make_dependent(anchor="the vehicle inspection")]
        self.assertEqual(discover_anchors(candidates)[0].status, DiscoveryStatus.UNSUPPORTED_ANCHOR)

    def test_loss_words_do_not_decide_the_type_next_to_a_reference_id(self):
        from timeline_pipeline.assembly.anchor_discovery import anchor_named_type
        self.assertIsNone(anchor_named_type({"fire", "department", "report"}))
        self.assertEqual(anchor_named_type({"after", "inspection"}).value, "inspection")

    def test_case_and_spacing_do_not_matter(self):
        candidates = [make_event_candidate("art-a"), make_dependent(anchor="  The   INSPECTION. ")]
        self.assertEqual(discover_anchors(candidates)[0].status, DiscoveryStatus.SINGLE_MATCH)

    def test_other_event_types_are_ignored(self):
        candidates = [make_event_candidate("art-a"), make_event_candidate("art-b", "payment"), make_dependent()]
        self.assertEqual(match_artifacts(discover_anchors(candidates)[0]), ["art-a"])

    def test_proposal_works_with_the_existing_resolver(self):
        candidates = [make_event_candidate("art-a"), make_dependent()]
        discovery = discover_anchors(candidates)[0]
        link = CandidateLink(discovery.dependent_index, discovery.matches[0].anchor_index)

        result = resolve_linked_dates(candidates, [link])

        self.assertEqual(result.resolutions[0].status, LinkStatus.RESOLVED)
        self.assertEqual(result.candidates[1].resolved_date.event_date, date(2026, 3, 10))


class AmbiguousTests(unittest.TestCase):
    def test_multiple_inspections_are_all_returned(self):
        candidates = [
            make_event_candidate("art-a"),
            make_event_candidate("art-b", event_date=date(2026, 3, 9)),
            make_dependent(),
        ]
        discovery = discover_anchors(candidates)[0]

        self.assertEqual(discovery.status, DiscoveryStatus.AMBIGUOUS)
        self.assertEqual(match_artifacts(discovery), ["art-a", "art-b"])

    def test_matches_with_the_same_date_are_still_ambiguous(self):
        candidates = [make_event_candidate("art-a"), make_event_candidate("art-b"), make_dependent()]
        self.assertEqual(discover_anchors(candidates)[0].status, DiscoveryStatus.AMBIGUOUS)

    def test_identical_text_does_not_settle_it(self):
        candidates = [
            make_event_candidate("art-a", excerpt="Same inspection text."),
            make_event_candidate("art-b", excerpt="Same inspection text."),
            make_dependent(),
        ]
        discovery = discover_anchors(candidates)[0]

        self.assertEqual(discovery.status, DiscoveryStatus.AMBIGUOUS)
        self.assertEqual(len(discovery.matches), 2)


class UnsupportedTests(unittest.TestCase):
    def test_unknown_descriptions(self):
        for anchor in ("the meeting", "the review", "the repairs", "the call", "that thing"):
            with self.subTest(anchor=anchor):
                candidates = [make_event_candidate("art-a"), make_dependent(anchor=anchor)]
                discovery = discover_anchors(candidates)[0]

                self.assertEqual(discovery.status, DiscoveryStatus.UNSUPPORTED_ANCHOR)
                self.assertEqual(discovery.matches, [])

    def test_qualified_descriptions(self):
        qualified = (
            "the second inspection",
            "the final payment",
            "the initial estimate",
            "the supplemental estimate",
            "the inspection on May 1",
            "the vehicle inspection",
        )
        event_types = {"inspection": "inspection", "payment": "payment", "estimate": "estimate"}
        for anchor in qualified:
            with self.subTest(anchor=anchor):
                event_type = [value for key, value in event_types.items() if key in anchor][0]
                candidates = [make_event_candidate("art-a", event_type), make_dependent(anchor=anchor)]
                discovery = discover_anchors(candidates)[0]

                self.assertEqual(discovery.status, DiscoveryStatus.UNSUPPORTED_ANCHOR)
                self.assertEqual(discovery.matches, [])


class ExclusionTests(unittest.TestCase):
    def test_same_document_event_is_excluded_with_a_reason(self):
        candidates = [make_event_candidate("art-dep"), make_dependent("art-dep")]
        discovery = discover_anchors(candidates)[0]

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertEqual(discovery.matches, [])
        self.assertEqual(discovery.excluded[0].anchor_index, 0)
        self.assertIn("same document", discovery.excluded[0].reason)

    def test_unusable_anchors_are_excluded(self):
        cases = [
            (make_event_candidate("art-a", event_date=None, precision=DatePrecision.UNKNOWN), "no resolved date"),
            (make_event_candidate("art-a", precision=DatePrecision.MONTH), "exact to the day"),
            (make_event_candidate("art-a", precision=DatePrecision.YEAR), "exact to the day"),
            (make_event_candidate("art-a", status=GroundingStatus.AMBIGUOUS), "one exact match"),
            (make_event_candidate("art-a", status=GroundingStatus.UNMATCHED), "one exact match"),
        ]
        for anchor, reason in cases:
            with self.subTest(reason=reason):
                discovery = discover_anchors([anchor, make_dependent()])[0]

                self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
                self.assertIn(reason, discovery.excluded[0].reason)

    def test_single_match_with_an_excluded_rival_is_flagged(self):
        candidates = [
            make_event_candidate("art-a"),
            make_event_candidate("art-b", precision=DatePrecision.MONTH),
            make_dependent(),
        ]
        discovery = discover_anchors(candidates)[0]

        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)
        self.assertEqual(match_artifacts(discovery), ["art-a"])
        self.assertEqual(discovery.excluded[0].artifact_id, "art-b")

    def test_inspection_in_the_same_document_flags_the_other_match(self):
        candidates = [make_event_candidate("art-a"), make_event_candidate("art-dep"), make_dependent("art-dep")]
        self.assertEqual(discover_anchors(candidates)[0].status, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)

    def test_no_event_of_that_type(self):
        discovery = discover_anchors([make_event_candidate("art-a", "payment"), make_dependent()])[0]

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertEqual(discovery.excluded, [])

    def test_unresolved_relative_event_of_that_type_is_not_a_match(self):
        other = make_dependent("art-b", anchor="the loss", event_type="inspection")
        discovery = discover_anchors([other, make_dependent()])[1]

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertEqual(discovery.excluded[0].artifact_id, "art-b")


class WhoGetsConsideredTests(unittest.TestCase):
    def test_resolved_events_are_not_considered(self):
        self.assertEqual(discover_anchors([make_event_candidate("art-a")]), [])

    def test_event_relative_to_its_own_document_date_is_not_considered(self):
        candidates = [make_event_candidate("art-a"), make_dependent(anchor="artifact_date")]
        self.assertEqual(discover_anchors(candidates), [])

    def test_undated_non_relative_event_is_not_considered(self):
        undated = make_event_candidate("art-a", event_date=None, precision=DatePrecision.UNKNOWN)
        self.assertEqual(discover_anchors([undated]), [])

    def test_empty_input(self):
        self.assertEqual(discover_anchors([]), [])

    def test_no_chaining_through_another_dependent(self):
        anchor = make_event_candidate("art-a", "payment")
        middle = make_dependent("art-b", anchor="the payment", event_type="inspection")
        last = make_dependent("art-c", anchor="the inspection")
        discoveries = discover_anchors([anchor, middle, last])

        self.assertEqual(discoveries[0].status, DiscoveryStatus.SINGLE_MATCH)
        self.assertEqual(discoveries[1].status, DiscoveryStatus.NO_MATCH)


class KnownLimitationTests(unittest.TestCase):
    def test_single_match_can_be_the_wrong_occurrence(self):
        # the document means a re-inspection on March 9 that nobody extracted. the only inspection
        # we have is the March 3 one, so it gets proposed. a single match is not proof
        first_inspection = make_event_candidate("art-a", event_date=date(2026, 3, 3))
        dependent = make_dependent(anchor="the inspection")
        discovery = discover_anchors([first_inspection, dependent])[0]

        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH)
        self.assertEqual(discovery.matches[0].event_date, date(2026, 3, 3))
        self.assertNotEqual(discovery.matches[0].event_date, date(2026, 3, 9))


class GeneralTests(unittest.TestCase):
    def test_every_order_gives_the_same_answer(self):
        items = [
            make_event_candidate("art-a"),
            make_event_candidate("art-b", event_date=date(2026, 3, 9)),
            make_dependent("art-c"),
            make_event_candidate("art-d", "payment"),
            make_dependent("art-e", anchor="the payment"),
        ]
        expected = {"art-c": (DiscoveryStatus.AMBIGUOUS, ["art-a", "art-b"]),
                    "art-e": (DiscoveryStatus.SINGLE_MATCH, ["art-d"])}

        for order in itertools.permutations(items):
            discoveries = discover_anchors(list(order))
            found = {item.dependent_artifact_id: (item.status, sorted(match_artifacts(item))) for item in discoveries}

            self.assertEqual(found, expected)

    def test_candidates_are_not_changed(self):
        anchor = make_event_candidate("art-a")
        dependent = make_dependent()
        candidates = [anchor, dependent]
        before = [item.event.model_dump() for item in candidates]
        resolved_before = dependent.resolved_date

        discover_anchors(candidates)

        self.assertIs(candidates[0], anchor)
        self.assertIs(candidates[1], dependent)
        self.assertEqual([item.event.model_dump() for item in candidates], before)
        self.assertIs(dependent.resolved_date, resolved_before)

    def test_result_can_be_saved_as_json(self):
        discovery = discover_anchors([make_event_candidate("art-a"), make_dependent()])[0]
        payload = json.loads(discovery.model_dump_json())

        self.assertEqual(payload["status"], "single_match")
        self.assertEqual(payload["matches"][0]["event_date"], "2026-03-03")


if __name__ == "__main__":
    unittest.main()
