# Tests for finding date anchors through reference ids. The fixture holds developer-reviewed
# candidates from one live run, it is not AO ground truth. Discovery never resolves a date.

import itertools
import json
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    CandidateLink,
    DiscoveryStatus,
    GroundingResult,
    GroundingStatus,
    discover_anchors,
    resolve_linked_dates,
)
from timeline_pipeline.assembly.anchor_discovery import reference_ids
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import DateBasis, DatePrecision, Evidence, ExtractedEvent

FIXTURE = Path(__file__).parent / "fixtures" / "level_4_packet_1_anchor_review.json"
START = "Work order WO-001-B started on January 18, 2026."
WANT_START = "start date recorded on work order WO-001-B"
MENTION = "Work for WO-001-B was completed 3 calendar days after the start date."


def make_grounding(artifact, excerpt, status):
    if status == GroundingStatus.MATCHED:
        evidence = Evidence(artifact_id=artifact, excerpt=excerpt, page=1, char_start=0, char_end=len(excerpt))
        return GroundingResult(status, 1, evidence)
    return GroundingResult(status)


def make_anchor(artifact, excerpt=START, event_type="repair", event_date=date(2026, 1, 18),
                precision=DatePrecision.DAY, status=GroundingStatus.MATCHED):
    event = ExtractedEvent(
        summary="Something happened.", event_type=event_type, date_text=None, event_date=None,
        date_precision="unknown", date_basis="unknown", excerpt=excerpt,
    )
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=make_grounding(artifact, excerpt, status),
        resolved_date=ResolvedDate(0, event_date, precision, DateBasis.EXPLICIT, event_date is not None),
        artifact_date=None,
        flags=(),
    )


def make_dependent(anchor=WANT_START, excerpt=MENTION, artifact="art-dep", status=GroundingStatus.MATCHED):
    event = ExtractedEvent(
        summary=f"Work finished, see {anchor}.", event_type="repair", date_text="3 calendar days after",
        event_date=None, date_precision="day", date_basis="relative",
        relative={"offset_days": 3, "anchor": anchor}, excerpt=excerpt,
    )
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=make_grounding(artifact, excerpt, status),
        resolved_date=ResolvedDate(0, None, DatePrecision.UNKNOWN, DateBasis.RELATIVE, False, "needs an anchor"),
        artifact_date=None,
        flags=(),
    )


def from_fixture(item):
    event = ExtractedEvent(
        summary=item["summary"], event_type=item["event_type"], date_text=item["date_text"],
        event_date=item["resolved_date"] if item["date_basis"] == "explicit" else None,
        date_precision=item["date_precision"], date_basis=item["date_basis"],
        relative=item["relative"], excerpt=item["excerpt"],
    )
    resolved_day = date.fromisoformat(item["resolved_date"]) if item["resolved_date"] else None
    precision = DatePrecision.DAY if resolved_day else DatePrecision.UNKNOWN
    return AssemblyCandidate(
        artifact_id=item["artifact"],
        event=event,
        grounding=make_grounding(item["artifact"], item["excerpt"], GroundingStatus.MATCHED),
        resolved_date=ResolvedDate(item["index"], resolved_day, precision, DateBasis(item["date_basis"]), resolved_day is not None),
        artifact_date=None,
        flags=(),
    )


def match_method(discovery):
    return discovery.matches[0].match_method if discovery.matches else "no match"


def discover_one(candidates):
    return [item for item in discover_anchors(candidates) if item.dependent_artifact_id == "art-dep"][0]


class ReferenceIdPatternTests(unittest.TestCase):
    def test_whole_ids_are_found(self):
        self.assertEqual(reference_ids("see INSP-001-A and WO-001-B."), {"INSP-001-A", "WO-001-B"})

    def test_other_shapes_of_id(self):
        self.assertEqual(reference_ids("Ref PAY-0001, LCC-260910-117."), {"PAY-0001", "LCC-260910-117"})

    def test_partial_and_longer_tokens_are_not_ids(self):
        for text in ("WO-001-Bx", "XWO-001-B-", "aWO-001-B", "wo-001-b", "SYN-L4-001", "2026-01-18"):
            with self.subTest(text=text):
                self.assertEqual(reference_ids(text), set())

    def test_longer_id_is_kept_whole(self):
        self.assertEqual(reference_ids("WO-001-B-2"), {"WO-001-B-2"})


class SavedRunFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.candidates = [from_fixture(item) for item in cls.data["candidates"]]
        cls.discoveries = {item.dependent_index: item for item in discover_anchors(cls.candidates)}

    def test_fixture_says_it_is_not_ground_truth(self):
        self.assertIn("NOT official AO ground truth", self.data["note"])

    def test_both_real_dependencies_find_the_reviewed_anchor(self):
        for expected in self.data["dependencies"]:
            with self.subTest(reference=expected["reference"]):
                discovery = self.discoveries[expected["dependent"]]

                self.assertEqual(discovery.status.value, expected["status"])
                self.assertEqual([match.anchor_index for match in discovery.matches], [expected["anchor"]])
                self.assertEqual(discovery.matches[0].matched_reference, expected["reference"])
                self.assertEqual([item.anchor_index for item in discovery.excluded], expected["excluded"])

    def test_how_each_was_matched_is_recorded(self):
        self.assertEqual(self.discoveries[5].matches[0].match_method, "reference_id_and_event_type")
        self.assertEqual(self.discoveries[8].matches[0].match_method, "reference_id_and_role_wording")

    def test_same_document_mention_stays_visible(self):
        self.assertIn("same document", self.discoveries[5].excluded[0].reason)

    def test_only_the_two_dependencies_are_considered(self):
        self.assertEqual(sorted(self.discoveries), [5, 8])

    def test_proposed_anchors_give_the_reviewed_dates_when_linked(self):
        links = [CandidateLink(item["dependent"], item["anchor"]) for item in self.data["dependencies"]]
        result = resolve_linked_dates(self.candidates, links)

        for expected in self.data["dependencies"]:
            resolved = result.candidates[expected["dependent"]].resolved_date.event_date
            self.assertEqual(resolved.isoformat(), expected["reviewed_date"])

    def test_discovery_alone_resolves_nothing(self):
        for index in (5, 8):
            self.assertFalse(self.candidates[index].resolved_date.resolved)


class CollisionTests(unittest.TestCase):
    def test_prefix_and_longer_ids_do_not_match(self):
        for excerpt in ("Work order WO-001 started on January 18.",
                        "Work order WO-001-B-2 started on January 18.",
                        "Work order WO-001-BX started on January 18.",
                        "Work order XWO-001-B started on January 18."):
            with self.subTest(excerpt=excerpt):
                discovery = discover_one([make_anchor("art-a", excerpt), make_dependent()])

                self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
                self.assertEqual(discovery.matches, [])
                self.assertEqual(discovery.excluded, [])

    def test_ids_are_case_sensitive(self):
        discovery = discover_one([make_anchor("art-a", "Work order wo-001-b started."), make_dependent()])
        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)


class InventedIdTests(unittest.TestCase):
    def test_id_only_in_the_model_anchor_is_rejected(self):
        dependent = make_dependent(excerpt="Work was completed 3 calendar days after the start date.")
        discovery = discover_one([make_anchor("art-a"), dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.REFERENCE_NOT_IN_SOURCE)
        self.assertEqual(discovery.matches, [])
        self.assertIn("WO-001-B", discovery.reason)

    def test_id_only_in_the_summary_does_not_count(self):
        dependent = make_dependent(excerpt="Work was done three days later.")
        self.assertIn("WO-001-B", dependent.event.summary)
        self.assertEqual(discover_one([dependent]).status, DiscoveryStatus.REFERENCE_NOT_IN_SOURCE)

    def test_excerpt_that_was_not_located_does_not_count(self):
        dependent = make_dependent(status=GroundingStatus.UNMATCHED)
        self.assertEqual(discover_one([make_anchor("art-a"), dependent]).status, DiscoveryStatus.REFERENCE_NOT_IN_SOURCE)

    def test_candidate_summary_is_not_searched(self):
        anchor = make_anchor("art-a", "Work started on January 18.")
        anchor.event.summary = "Work order WO-001-B started."
        self.assertEqual(discover_one([anchor, make_dependent()]).matches, [])

    def test_no_fallback_to_event_type(self):
        # an inspection exists, but the id in the anchor can't be found so type matching must not step in
        inspection = make_anchor("art-a", "Vehicle inspected on January 16.", "inspection")
        dependent = make_dependent(anchor="inspection INSP-999-Z", excerpt="Done the same day as INSP-999-Z.")
        discovery = discover_one([inspection, dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertEqual(discovery.matches, [])

    def test_no_fallback_when_the_id_is_invented(self):
        inspection = make_anchor("art-a", "Vehicle inspected on January 16.", "inspection")
        dependent = make_dependent(anchor="the inspection INSP-999-Z", excerpt="Done the same day.")
        discovery = discover_one([inspection, dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.REFERENCE_NOT_IN_SOURCE)
        self.assertEqual(discovery.matches, [])

    def test_two_ids_in_one_anchor_are_not_guessed(self):
        dependent = make_dependent(anchor="WO-001-B or WO-002-C", excerpt="After WO-001-B or WO-002-C.")
        discovery = discover_one([make_anchor("art-a"), dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.UNSUPPORTED_ANCHOR)
        self.assertIn("more than one", discovery.reason)


class MultipleMentionTests(unittest.TestCase):
    def test_every_matching_mention_is_kept(self):
        candidates = [
            make_anchor("art-a"),
            make_anchor("art-b", "WO-001-B started on January 19, 2026.", event_date=date(2026, 1, 19)),
            make_dependent(),
        ]
        discovery = discover_one(candidates)

        self.assertEqual(discovery.status, DiscoveryStatus.AMBIGUOUS)
        self.assertEqual([match.artifact_id for match in discovery.matches], ["art-a", "art-b"])

    def test_matching_dates_are_still_ambiguous(self):
        candidates = [make_anchor("art-a"), make_anchor("art-b"), make_dependent()]
        self.assertEqual(discover_one(candidates).status, DiscoveryStatus.AMBIGUOUS)

    def test_unusable_mentions_are_excluded_with_reasons(self):
        cases = [
            (make_anchor("art-b", event_date=None, precision=DatePrecision.UNKNOWN), "no resolved date"),
            (make_anchor("art-b", precision=DatePrecision.MONTH), "exact to the day"),
            (make_anchor("art-b", status=GroundingStatus.AMBIGUOUS), "one exact match"),
        ]
        for other, reason in cases:
            with self.subTest(reason=reason):
                discovery = discover_one([make_anchor("art-a"), other, make_dependent()])

                self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)
                self.assertIn(reason, discovery.excluded[0].reason)

    def test_same_document_mention_is_excluded(self):
        same = make_anchor("art-dep")
        discovery = discover_one([same, make_dependent()])

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertIn("same document", discovery.excluded[0].reason)

    def test_same_document_mention_flags_a_real_match(self):
        discovery = discover_one([make_anchor("art-a"), make_anchor("art-dep"), make_dependent()])
        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)


class EventRoleTests(unittest.TestCase):
    def test_completion_mention_is_not_a_start_anchor(self):
        completion = make_anchor("art-a", "WO-001-B was completed on January 21, 2026.", event_date=date(2026, 1, 21))
        discovery = discover_one([completion, make_dependent()])

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertEqual(discovery.matches, [])
        self.assertIn("doesn't describe the start", discovery.excluded[0].reason)

    def test_start_is_chosen_only_by_role_and_completion_stays_visible(self):
        completion = make_anchor("art-b", "WO-001-B was completed on January 21, 2026.", event_date=date(2026, 1, 21))
        discovery = discover_one([make_anchor("art-a"), completion, make_dependent()])

        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)
        self.assertEqual([match.artifact_id for match in discovery.matches], ["art-a"])
        self.assertEqual(discovery.excluded[0].artifact_id, "art-b")

    def test_wrong_event_type_is_excluded(self):
        payment = make_anchor("art-a", "Payment issued for INSP-001-A on January 20.", "payment")
        dependent = make_dependent(anchor="inspection INSP-001-A", excerpt="Done the same day as INSP-001-A.")
        discovery = discover_one([payment, dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.NO_MATCH)
        self.assertIn("payment event", discovery.excluded[0].reason)

    def test_anchor_without_a_role_is_flagged_as_unconfirmed(self):
        dependent = make_dependent(anchor="WO-001-B")
        discovery = discover_one([make_anchor("art-a"), dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.REFERENCE_ROLE_UNCONFIRMED)
        self.assertEqual(discovery.matches[0].match_method, "reference_id_only")
        self.assertIn("which event", discovery.reason)

    def test_anchor_without_a_role_and_two_mentions_is_ambiguous(self):
        dependent = make_dependent(anchor="WO-001-B")
        self.assertEqual(
            discover_one([make_anchor("art-a"), make_anchor("art-b"), dependent]).status,
            DiscoveryStatus.AMBIGUOUS,
        )


class ExistingBehaviourTests(unittest.TestCase):
    def test_plain_phrases_still_use_event_type(self):
        inspection = make_anchor("art-a", "Vehicle inspected on January 16.", "inspection")
        dependent = make_dependent(anchor="the inspection")
        discovery = discover_one([inspection, dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH)
        self.assertEqual(discovery.matches[0].match_method, "event_type")
        self.assertIsNone(discovery.matches[0].matched_reference)


class GeneralTests(unittest.TestCase):
    def test_every_order_gives_the_same_answer(self):
        items = [
            make_anchor("art-a"),
            make_anchor("art-b", "WO-001-B was completed on January 21.", event_date=date(2026, 1, 21)),
            make_dependent(),
        ]
        for order in itertools.permutations(items):
            discovery = discover_one(list(order))

            self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)
            self.assertEqual([match.artifact_id for match in discovery.matches], ["art-a"])
            self.assertEqual([item.artifact_id for item in discovery.excluded], ["art-b"])

    def test_candidates_are_not_changed(self):
        anchor = make_anchor("art-a")
        dependent = make_dependent()
        before = [anchor.event.model_dump(), dependent.event.model_dump()]
        resolved_before = dependent.resolved_date

        discover_anchors([anchor, dependent])

        self.assertEqual([anchor.event.model_dump(), dependent.event.model_dump()], before)
        self.assertIs(dependent.resolved_date, resolved_before)

    def test_result_can_be_saved_as_json(self):
        discovery = discover_one([make_anchor("art-a"), make_dependent()])
        payload = json.loads(discovery.model_dump_json())

        self.assertEqual(payload["matches"][0]["matched_reference"], "WO-001-B")
        self.assertEqual(payload["matches"][0]["match_method"], "reference_id_and_role_wording")


class IdFromExcerptTests(unittest.TestCase):
    # prompt v4 writes the anchor without the id; the dependent's excerpt still names it
    NO_ID = "start date recorded on the work order"
    COMPLETED = "Work for WO-001-B was completed 3 calendar days after the start date recorded on the work order."

    def test_the_excerpt_id_finds_the_start(self):
        discovery = discover_one([make_anchor("art-a"), make_dependent(anchor=self.NO_ID, excerpt=self.COMPLETED)])

        self.assertEqual(discovery.status, DiscoveryStatus.SINGLE_MATCH)
        self.assertEqual(discovery.matches[0].matched_reference, "WO-001-B")
        self.assertEqual(discovery.matches[0].match_method, "reference_id_from_excerpt_and_role_wording")
        self.assertEqual(discovery.matches[0].event_date, date(2026, 1, 18))

    def test_the_role_still_has_to_match(self):
        # the only event with the id is the completion, not the start the anchor asks for
        finished = make_anchor("art-a", "WO-001-B completed on January 21, 2026.")
        discovery = discover_one([finished, make_dependent(anchor=self.NO_ID, excerpt=self.COMPLETED)])
        self.assertEqual(discovery.matches, [])

    def test_no_role_word_no_fallback(self):
        dependent = make_dependent(anchor="the work order", excerpt=self.COMPLETED)
        discovery = discover_one([make_anchor("art-a"), dependent])

        self.assertEqual(discovery.status, DiscoveryStatus.UNSUPPORTED_ANCHOR)
        self.assertEqual(discovery.matches, [])

    def test_two_ids_in_the_excerpt_are_not_guessed(self):
        dependent = make_dependent(anchor=self.NO_ID,
                                   excerpt="Work for WO-001-B and WO-002-C was completed after the start date.")
        discovery = discover_one([make_anchor("art-a"), dependent])
        self.assertEqual(discovery.status, DiscoveryStatus.UNSUPPORTED_ANCHOR)

    def test_a_named_type_keeps_the_type_path(self):
        # "the inspection" is a supported description: the excerpt id must not replace it
        inspection = make_anchor("art-a", "Vehicle inspected on January 16.", "inspection")
        dependent = make_dependent(anchor="the inspection", excerpt="Started 2 days after the inspection for WO-001-B.")
        discovery = discover_one([inspection, dependent])

        self.assertEqual(match_method(discovery), "event_type")


if __name__ == "__main__":
    unittest.main()
