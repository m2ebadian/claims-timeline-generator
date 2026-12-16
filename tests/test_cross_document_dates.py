# Tests for resolving relative dates from explicit candidate-to-anchor links.

import itertools
import json
import unittest
from datetime import date

from timeline_pipeline.assembly import (
    AssemblyCandidate,
    CandidateLink,
    GroundingResult,
    GroundingStatus,
    LinkStatus,
    resolve_linked_dates,
)
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import DateBasis, DatePrecision, Evidence, ExtractedEvent, Flag

ANCHOR_DATE = date(2026, 3, 3)
DOC_DATE = date(2026, 3, 20)


def make_grounding(artifact, status):
    if status == GroundingStatus.MATCHED:
        evidence = Evidence(artifact_id=artifact, excerpt="Text.", page=1, char_start=0, char_end=5)
        return GroundingResult(status, 1, evidence)
    return GroundingResult(status)


def make_anchor(artifact="art-anchor", event_date=ANCHOR_DATE, precision=DatePrecision.DAY,
                status=GroundingStatus.MATCHED, resolved=True):
    event = ExtractedEvent(
        summary="Vehicle inspected.",
        event_type="inspection",
        date_text="March 3, 2026",
        event_date=None,
        date_precision="unknown",
        date_basis="unknown",
        excerpt="Text.",
    )
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=make_grounding(artifact, status),
        resolved_date=ResolvedDate(0, event_date, precision, DateBasis.EXPLICIT, resolved),
        artifact_date=DOC_DATE,
        flags=(),
    )


def make_dependent(artifact="art-dep", offset=7, anchor_text="the inspection", date_text="one week after the inspection",
                   precision="day", artifact_date=DOC_DATE, flags=(Flag.UNDATED,),
                   status=GroundingStatus.MATCHED):
    event = ExtractedEvent(
        summary="Repairs began.",
        event_type="repair",
        date_text=date_text,
        event_date=None,
        date_precision=precision,
        date_basis="relative",
        relative={"offset_days": offset, "anchor": anchor_text},
        excerpt="Text.",
    )
    unresolved = ResolvedDate(4, None, DatePrecision.UNKNOWN, DateBasis.RELATIVE, False, "anchor is another event")
    return AssemblyCandidate(
        artifact_id=artifact,
        event=event,
        grounding=make_grounding(artifact, status),
        resolved_date=unresolved,
        artifact_date=artifact_date,
        flags=flags,
    )


def resolve(candidates, pairs):
    links = [CandidateLink(dependent, anchor) for dependent, anchor in pairs]
    return resolve_linked_dates(candidates, links)


class SuccessTests(unittest.TestCase):
    def setUp(self):
        self.anchor = make_anchor()
        self.dependent = make_dependent()
        self.result = resolve([self.anchor, self.dependent], [(1, 0)])
        self.new = self.result.candidates[1]

    def test_date_comes_from_the_anchor_and_offset(self):
        self.assertTrue(self.new.resolved_date.resolved)
        self.assertEqual(self.new.resolved_date.event_date, date(2026, 3, 10))
        self.assertEqual(self.new.resolved_date.date_precision, DatePrecision.DAY)
        self.assertIsNone(self.new.resolved_date.reason)

    def test_basis_is_cross_artifact(self):
        self.assertEqual(self.new.resolved_date.date_basis, DateBasis.CROSS_ARTIFACT)

    def test_undated_flag_is_removed(self):
        self.assertEqual(self.new.flags, ())

    def test_event_text_and_evidence_are_kept(self):
        self.assertIs(self.new.event, self.dependent.event)
        self.assertEqual(self.new.event.date_text, "one week after the inspection")
        self.assertEqual(self.new.event.relative.anchor, "the inspection")
        self.assertIs(self.new.grounding, self.dependent.grounding)
        self.assertEqual(self.new.artifact_date, DOC_DATE)
        self.assertEqual(self.new.resolved_date.index, 4)

    def test_report_has_both_indexes_anchor_and_offset(self):
        resolution = self.result.resolutions[0]

        self.assertEqual(resolution.status, LinkStatus.RESOLVED)
        self.assertEqual(resolution.dependent_index, 1)
        self.assertEqual(resolution.anchor_indexes, [0])
        self.assertEqual(resolution.anchor_artifact_id, "art-anchor")
        self.assertEqual(resolution.anchor_date, ANCHOR_DATE)
        self.assertEqual(resolution.offset_days, 7)
        self.assertEqual(resolution.resolved_date, date(2026, 3, 10))

    def test_report_can_be_saved_as_json(self):
        payload = json.loads(self.result.resolutions[0].model_dump_json())

        self.assertEqual(payload["status"], "resolved")
        self.assertEqual(payload["anchor_date"], "2026-03-03")

    def test_anchor_is_left_alone(self):
        self.assertIs(self.result.candidates[0], self.anchor)

    def test_negative_offset(self):
        result = resolve([make_anchor(), make_dependent(offset=-2, date_text="two days before")], [(1, 0)])
        self.assertEqual(result.candidates[1].resolved_date.event_date, date(2026, 3, 1))

    def test_other_flags_are_kept(self):
        dependent = make_dependent(
            artifact_date=None,
            flags=(Flag.UNDATED, Flag.MISSING_ARTIFACT_DATE, Flag.UNGROUNDED),
            status=GroundingStatus.UNMATCHED,
        )
        new = resolve([make_anchor(), dependent], [(1, 0)]).candidates[1]

        self.assertEqual(new.flags, (Flag.MISSING_ARTIFACT_DATE, Flag.UNGROUNDED))
        self.assertIsNone(new.artifact_date)

    def test_repeating_the_same_link_is_not_ambiguous(self):
        result = resolve([make_anchor(), make_dependent()], [(1, 0), (1, 0)])

        self.assertEqual(result.resolutions[0].status, LinkStatus.RESOLVED)
        self.assertEqual(len(result.resolutions), 1)


class LeftUnresolvedTestCase(unittest.TestCase):
    def assert_left_alone(self, candidates, pairs, status, reason_text=None, dependent_index=1):
        result = resolve(candidates, pairs)
        resolution = result.resolutions[0]

        self.assertIs(result.candidates[dependent_index], candidates[dependent_index])
        self.assertEqual(result.candidates[dependent_index].flags, candidates[dependent_index].flags)
        self.assertEqual(resolution.status, status)
        self.assertIsNone(resolution.resolved_date)
        if reason_text is not None:
            self.assertIn(reason_text, resolution.reason)


class AmbiguousAnchorTests(LeftUnresolvedTestCase):
    def test_two_anchors_do_not_pick_the_first(self):
        candidates = [make_anchor("art-a"), make_dependent(), make_anchor("art-b", date(2026, 3, 9))]

        self.assert_left_alone(candidates, [(1, 0), (1, 2)], LinkStatus.AMBIGUOUS_ANCHORS, "2 different anchors")

    def test_two_anchors_with_the_same_date_are_still_ambiguous(self):
        candidates = [make_anchor("art-a"), make_dependent(), make_anchor("art-b")]

        self.assert_left_alone(candidates, [(1, 0), (1, 2)], LinkStatus.AMBIGUOUS_ANCHORS)

    def test_report_lists_every_anchor_in_order(self):
        candidates = [make_anchor("art-a"), make_dependent(), make_anchor("art-b")]
        self.assertEqual(resolve(candidates, [(1, 2), (1, 0)]).resolutions[0].anchor_indexes, [0, 2])


class AnchorRuleTests(LeftUnresolvedTestCase):
    def test_unresolved_anchor(self):
        anchor = make_anchor(event_date=None, precision=DatePrecision.UNKNOWN, resolved=False)
        self.assert_left_alone([anchor, make_dependent()], [(1, 0)], LinkStatus.ANCHOR_NOT_USABLE, "no resolved date")

    def test_month_and_year_anchors(self):
        for precision in (DatePrecision.MONTH, DatePrecision.YEAR):
            with self.subTest(precision=precision):
                anchor = make_anchor(precision=precision)
                self.assert_left_alone([anchor, make_dependent()], [(1, 0)], LinkStatus.ANCHOR_NOT_USABLE, "exact to the day")

    def test_anchor_without_one_exact_match(self):
        for status in (GroundingStatus.AMBIGUOUS, GroundingStatus.UNMATCHED, GroundingStatus.INVALID):
            with self.subTest(status=status):
                anchor = make_anchor(status=status)
                self.assert_left_alone([anchor, make_dependent()], [(1, 0)], LinkStatus.ANCHOR_NOT_USABLE, "one exact match")

    def test_no_chained_resolution(self):
        first = make_anchor("art-a")
        middle = make_dependent("art-b")
        last = make_dependent("art-c", offset=1)
        result = resolve([first, middle, last], [(1, 0), (2, 1)])

        self.assertEqual(result.candidates[1].resolved_date.event_date, date(2026, 3, 10))
        self.assertIs(result.candidates[2], last)
        self.assertEqual(result.resolutions[1].status, LinkStatus.ANCHOR_NOT_USABLE)


class DependentRuleTests(LeftUnresolvedTestCase):
    def test_already_resolved_date_is_unchanged(self):
        resolved = make_anchor("art-b", event_date=date(2026, 6, 1))
        result = resolve([make_anchor(), resolved], [(1, 0)])

        self.assertIs(result.candidates[1], resolved)
        self.assertEqual(result.resolutions[0].status, LinkStatus.ALREADY_RESOLVED)
        self.assertEqual(result.resolutions[0].resolved_date, date(2026, 6, 1))

    def test_already_resolved_wins_over_ambiguous(self):
        resolved = make_anchor("art-b", event_date=date(2026, 6, 1))
        result = resolve([make_anchor("art-a"), resolved, make_anchor("art-c")], [(1, 0), (1, 2)])

        self.assertEqual(result.resolutions[0].status, LinkStatus.ALREADY_RESOLVED)

    def test_vague_phrase_is_not_resolved(self):
        dependent = make_dependent(date_text="about a week after the inspection")
        self.assert_left_alone([make_anchor(), dependent], [(1, 0)], LinkStatus.DEPENDENT_NOT_USABLE, "not an exact day")

    def test_coarse_relative_precision_is_not_resolved(self):
        dependent = make_dependent(precision="month", date_text="some time after")
        self.assert_left_alone([make_anchor(), dependent], [(1, 0)], LinkStatus.DEPENDENT_NOT_USABLE, "not an exact day")

    def test_offset_over_the_limit(self):
        dependent = make_dependent(offset=5000)
        self.assert_left_alone([make_anchor(), dependent], [(1, 0)], LinkStatus.DEPENDENT_NOT_USABLE, "out of range")

    def test_overflow_at_both_ends_of_the_date_range(self):
        for anchor_date, offset in [(date.min, -1), (date.max, 1)]:
            with self.subTest(anchor_date=anchor_date):
                candidates = [make_anchor(event_date=anchor_date), make_dependent(offset=offset, date_text="next day")]
                self.assert_left_alone(candidates, [(1, 0)], LinkStatus.DEPENDENT_NOT_USABLE, "supported date range")

    def test_event_without_a_relative_date(self):
        undated = make_anchor("art-b", event_date=None, precision=DatePrecision.UNKNOWN, resolved=False)
        self.assert_left_alone([make_anchor(), undated], [(1, 0)], LinkStatus.DEPENDENT_NOT_USABLE, "relative date")

    def test_event_relative_to_its_own_document_date(self):
        dependent = make_dependent(anchor_text="artifact_date", date_text="two days ago", artifact_date=None)
        self.assert_left_alone([make_anchor(), dependent], [(1, 0)], LinkStatus.DEPENDENT_NOT_USABLE, "own document date")


class InvalidLinkTests(unittest.TestCase):
    def assert_invalid(self, pairs, reason_text):
        candidates = [make_anchor(), make_dependent()]
        result = resolve(candidates, pairs)

        self.assertEqual(result.resolutions[0].status, LinkStatus.INVALID_LINK)
        self.assertIn(reason_text, result.resolutions[0].reason)
        self.assertIs(result.candidates[0], candidates[0])
        self.assertIs(result.candidates[1], candidates[1])

    def test_dependent_index_too_large(self):
        self.assert_invalid([(2, 0)], "out of range")

    def test_anchor_index_too_large(self):
        self.assert_invalid([(1, 2)], "out of range")

    def test_negative_indexes(self):
        self.assert_invalid([(-1, 0)], "out of range")
        self.assert_invalid([(1, -2)], "out of range")

    def test_self_link(self):
        self.assert_invalid([(1, 1)], "own anchor")

    def test_anchor_in_the_same_document(self):
        candidates = [make_anchor("art-same"), make_dependent("art-same")]
        result = resolve(candidates, [(1, 0)])

        self.assertEqual(result.resolutions[0].status, LinkStatus.INVALID_LINK)
        self.assertIs(result.candidates[1], candidates[1])

    def test_invalid_link_does_not_stop_a_valid_one(self):
        result = resolve([make_anchor(), make_dependent()], [(1, 9), (1, 0)])

        self.assertEqual(
            sorted(item.status.value for item in result.resolutions),
            ["invalid_link", "resolved"],
        )
        self.assertTrue(result.candidates[1].resolved_date.resolved)


class GeneralTests(unittest.TestCase):
    def test_no_links_changes_nothing(self):
        candidates = [make_anchor(), make_dependent()]
        result = resolve(candidates, [])

        self.assertEqual(result.resolutions, ())
        self.assertIs(result.candidates[1], candidates[1])

    def test_empty_input(self):
        result = resolve([], [])

        self.assertEqual(result.candidates, ())
        self.assertEqual(result.resolutions, ())

    def test_every_order_gives_the_same_outcome_when_links_are_remapped(self):
        anchor = make_anchor("art-a")
        first = make_dependent("art-b", offset=7)
        other_anchor = make_anchor("art-c", date(2026, 4, 1))
        second = make_dependent("art-d", offset=-1, date_text="the day before")
        real_links = [(first, anchor), (second, other_anchor)]

        for order in itertools.permutations([anchor, first, other_anchor, second]):
            with self.subTest(order=[item.artifact_id for item in order]):
                position = {item.artifact_id: index for index, item in enumerate(order)}
                pairs = [(position[dep.artifact_id], position[anc.artifact_id]) for dep, anc in real_links]
                result = resolve(list(order), pairs)
                dates = {item.artifact_id: item.resolved_date.event_date for item in result.candidates}

                self.assertEqual(dates["art-b"], date(2026, 3, 10))
                self.assertEqual(dates["art-d"], date(2026, 3, 31))

                keys = sorted((r.anchor_artifact_id, r.offset_days, r.status.value) for r in result.resolutions)
                self.assertEqual(keys, [("art-a", 7, "resolved"), ("art-c", -1, "resolved")])

    def test_inputs_are_not_changed(self):
        anchor = make_anchor()
        dependent = make_dependent()
        candidates = [anchor, dependent]
        links = [CandidateLink(1, 0)]
        event_before = dependent.event.model_dump()
        resolved_before = dependent.resolved_date
        flags_before = dependent.flags

        resolve_linked_dates(candidates, links)

        self.assertEqual(len(candidates), 2)
        self.assertIs(candidates[0], anchor)
        self.assertIs(candidates[1], dependent)
        self.assertEqual(dependent.event.model_dump(), event_before)
        self.assertEqual(dependent.event.relative.anchor, "the inspection")
        self.assertIs(dependent.resolved_date, resolved_before)
        self.assertEqual(dependent.flags, flags_before)
        self.assertEqual(links, [CandidateLink(1, 0)])


if __name__ == "__main__":
    unittest.main()
