# End-to-end scripted tests for caller-supplied occurrence links. No model calls.

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from timeline_pipeline.assembly import CandidateLink, OccurrenceLink, OccurrenceStatus, assemble_timeline
from timeline_pipeline.assembly.report import AssemblyReport
from timeline_pipeline.extraction import LLMResponse, extract_case
from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.schema import DateBasis, DatePrecision, Flag, Timeline

STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
DOC_DATE = "2026-03-20"


def explicit(summary, excerpt, event_date="2026-03-03", precision="day", event_type="inspection"):
    return {"summary": summary, "event_type": event_type, "date_text": excerpt, "event_date": event_date,
            "date_precision": precision, "date_basis": "explicit", "excerpt": excerpt}


def undated(summary, excerpt):
    return {"summary": summary, "event_type": "inspection", "date_text": None, "event_date": None,
            "date_precision": "unknown", "date_basis": "unknown", "excerpt": excerpt}


def relative(summary, excerpt, offset):
    return {"summary": summary, "event_type": "repair", "date_text": excerpt, "event_date": None,
            "date_precision": "day", "date_basis": "relative",
            "relative": {"offset_days": offset, "anchor": "the inspection"}, "excerpt": excerpt}


class ScriptedClient:
    model = "scripted/test"
    temperature = 0.0
    max_tokens = 1000

    def __init__(self, documents):
        self.documents = documents

    def complete(self, messages, response_schema, schema_name):
        filename = messages[1]["content"].split("\n")[0][len("DOCUMENT: "):]
        _, event = self.documents[filename]
        return LLMResponse(content=json.dumps({"artifact_date": DOC_DATE, "events": [event]}), model=self.model)


def build_input(documents):
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        for filename, (text, _) in documents.items():
            (folder / filename).write_text(text, encoding="utf-8")
        case, _ = ingest_case(folder, batch_key="conflict_test", case_key="claim_1")

    return case, extract_case(case, ScriptedClient(documents))


FIRST = "First account"
SECOND = "Second account"
THIRD = "Third account"

DOCUMENTS = {
    "a.txt": ("Inspection completed on March 3, 2026.", explicit(FIRST, "Inspection completed on March 3, 2026.")),
    "b.txt": ("Inspection done on March 5, 2026.", explicit(SECOND, "Inspection done on March 5, 2026.", "2026-03-05")),
    "c.txt": ("The inspection happened March 3, 2026.", explicit(THIRD, "The inspection happened March 3, 2026.")),
    "d.txt": ("An inspection took place.", undated("Undated account", "An inspection took place.")),
    "e.txt": ("Inspection occurred in March 2026.", explicit("Month account", "Inspection occurred in March 2026.", "2026-03-01", "month")),
    "f.txt": ("Nothing useful here.", explicit("Ungrounded account", "Not in this document.", "2026-03-09")),
    "g.txt": ("Inspected on March 7, 2026. Inspected on March 7, 2026.", explicit("Repeated account", "Inspected on March 7, 2026.", "2026-03-07")),
}
A, B, C, UNDATED, MONTH, UNGROUNDED, REPEATED = 0, 1, 2, 3, 4, 5, 6


def pairs_to_links(pairs):
    return [OccurrenceLink(first, second) for first, second in pairs]


class AssemblyTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case, cls.run_input = build_input(DOCUMENTS)
        cls.without = assemble_timeline(cls.case, cls.run_input, STAMP)

    def assemble(self, pairs):
        return assemble_timeline(self.case, self.run_input, STAMP, occurrence_links=pairs_to_links(pairs))

    def event_named(self, assembled, summary):
        return [event for event in assembled.timeline.events if event.summary == summary][0]


class ConflictingDatesTests(AssemblyTestCase):
    def setUp(self):
        self.assembled = self.assemble([(A, B)])
        self.first = self.event_named(self.assembled, FIRST)
        self.second = self.event_named(self.assembled, SECOND)

    def test_both_accounts_stay_as_separate_events(self):
        self.assertEqual(self.first.event_date, date(2026, 3, 3))
        self.assertEqual(self.second.event_date, date(2026, 3, 5))
        self.assertEqual(len(self.assembled.timeline.events), len(self.without.timeline.events))

    def test_each_event_keeps_its_own_evidence(self):
        self.assertEqual(self.first.evidence[0].excerpt, "Inspection completed on March 3, 2026.")
        self.assertEqual(self.second.evidence[0].excerpt, "Inspection done on March 5, 2026.")
        self.assertEqual(len(self.first.evidence), 1)
        self.assertEqual(len(self.second.evidence), 1)

    def test_both_events_carry_the_conflict(self):
        for event in (self.first, self.second):
            self.assertEqual(len(event.conflicts), 1)
            self.assertEqual(event.conflicts[0].attribute, "event_date")
            self.assertEqual(event.conflicts[0].values, ["2026-03-03", "2026-03-05"])
        self.assertEqual(self.first.conflicts, self.second.conflicts)

    def test_contradiction_is_added_and_unverified_stays(self):
        for event in (self.first, self.second):
            self.assertIn(Flag.CONTRADICTION, event.flags)
            self.assertIn(Flag.UNVERIFIED, event.flags)

    def test_only_the_linked_events_are_affected(self):
        for event in self.assembled.timeline.events:
            if event.summary not in (FIRST, SECOND):
                self.assertEqual(event.conflicts, [])
                self.assertNotIn(Flag.CONTRADICTION, event.flags)

    def test_event_ids_are_preserved(self):
        before = {event.summary: event.event_id for event in self.without.timeline.events}
        after = {event.summary: event.event_id for event in self.assembled.timeline.events}

        self.assertEqual(after, before)

    def test_confidence_is_unchanged(self):
        before = {event.summary: event.confidence for event in self.without.timeline.events}
        after = {event.summary: event.confidence for event in self.assembled.timeline.events}

        self.assertEqual(after, before)
        self.assertEqual(self.assembled.report.candidate_scores, self.without.report.candidate_scores)

    def test_report_says_confidence_ignores_conflicts(self):
        self.assertIn("do not yet account for date conflicts", self.assembled.report.confidence_conflict_note)

    def test_report_keeps_the_unverified_label(self):
        check = self.assembled.report.occurrence_checks[0]

        self.assertEqual(check.status, OccurrenceStatus.DATE_CONFLICT)
        self.assertEqual(check.link_source, "caller_supplied_unverified")
        self.assertIn("not verified event identity", self.assembled.report.occurrence_links_note)
        self.assertIn("does not choose a correct date", self.assembled.report.occurrence_links_note)
        self.assertIn("caller-supplied occurrence links, not verified: 1", self.assembled.report.summary())

    def test_conflicting_accounts_are_not_merged(self):
        self.assertEqual(self.assembled.report.merges, [])
        self.assertNotIn(Flag.MERGED_DUPLICATE, self.first.flags)

    def test_report_indexes_lead_to_the_right_events(self):
        check = self.assembled.report.occurrence_checks[0]
        links = self.assembled.report.event_links
        events = {event.event_id: event for event in self.assembled.timeline.events}

        for account in check.accounts:
            link = [item for item in links if account.candidate_index in item.candidate_indexes][0]
            self.assertEqual(events[link.event_id].source, account.artifact_id)
            self.assertEqual(events[link.event_id].event_date, account.event_date)
            self.assertIn(check.conflict, events[link.event_id].conflicts)
            self.assertEqual(
                self.assembled.report.candidate_scores[account.candidate_index].artifact_id,
                account.artifact_id,
            )


class OtherOutcomeTests(AssemblyTestCase):
    def assert_no_contradiction(self, pairs, status):
        assembled = self.assemble(pairs)

        self.assertEqual(assembled.report.occurrence_checks[0].status, status)
        self.assertEqual(assembled.timeline.events, self.without.timeline.events)

    def test_agreement_changes_nothing_in_the_timeline(self):
        self.assert_no_contradiction([(A, C)], OccurrenceStatus.DATES_AGREE)

    def test_undated_account(self):
        self.assert_no_contradiction([(A, UNDATED)], OccurrenceStatus.NOT_COMPARABLE)

    def test_month_precision_account(self):
        self.assert_no_contradiction([(A, MONTH)], OccurrenceStatus.NOT_COMPARABLE)

    def test_ungrounded_account(self):
        self.assert_no_contradiction([(A, UNGROUNDED)], OccurrenceStatus.INSUFFICIENT_GROUNDING)

    def test_ambiguous_account(self):
        self.assert_no_contradiction([(A, REPEATED)], OccurrenceStatus.INSUFFICIENT_GROUNDING)

    def test_invalid_link_is_saved_not_raised(self):
        self.assert_no_contradiction([(A, 99)], OccurrenceStatus.INVALID_LINK)

    def test_self_link_is_saved(self):
        self.assert_no_contradiction([(A, A)], OccurrenceStatus.INVALID_LINK)

    def test_agreement_does_not_authorize_a_merge(self):
        assembled = self.assemble([(A, C)])

        self.assertEqual(assembled.report.merges, [])
        for event in assembled.timeline.events:
            self.assertNotIn(Flag.MERGED_DUPLICATE, event.flags)

    def test_agreement_does_not_clear_unverified(self):
        assembled = self.assemble([(A, C)])

        for event in assembled.timeline.events:
            self.assertIn(Flag.UNVERIFIED, event.flags)

    def test_every_outcome_is_saved(self):
        assembled = self.assemble([(A, B), (A, C), (A, UNDATED), (A, UNGROUNDED), (A, 99)])

        self.assertEqual(
            sorted(check.status.value for check in assembled.report.occurrence_checks),
            ["date_conflict", "dates_agree", "insufficient_grounding", "invalid_link", "not_comparable"],
        )


class MultipleAccountTests(AssemblyTestCase):
    def test_conflicts_land_on_each_account(self):
        assembled = self.assemble([(A, B), (B, C), (A, C)])

        self.assertEqual(len(self.event_named(assembled, FIRST).conflicts), 1)
        self.assertEqual(len(self.event_named(assembled, SECOND).conflicts), 2)
        self.assertEqual(len(self.event_named(assembled, THIRD).conflicts), 1)

    def test_agreeing_pair_inside_a_group_gets_no_extra_conflict(self):
        assembled = self.assemble([(A, C)])
        self.assertEqual(self.event_named(assembled, THIRD).conflicts, [])

    def test_conflict_order_does_not_depend_on_link_order(self):
        forward = self.assemble([(A, B), (B, C)])
        backward = self.assemble([(C, B), (B, A)])

        self.assertEqual(
            self.event_named(forward, SECOND).conflicts,
            self.event_named(backward, SECOND).conflicts,
        )


class MergedAndLinkedDateTests(unittest.TestCase):
    def test_conflict_reaches_a_merged_event_but_the_rival_is_not_merged(self):
        same = "Vehicle was inspected on March 3, 2026."
        documents = {
            "a.txt": (same, explicit("Inspected.", same)),
            "b.txt": (same, explicit("Inspected.", same)),
            "c.txt": ("Vehicle looked at on March 5, 2026.", explicit("Looked at.", "Vehicle looked at on March 5, 2026.", "2026-03-05")),
        }
        case, run_input = build_input(documents)
        assembled = assemble_timeline(case, run_input, STAMP, occurrence_links=pairs_to_links([(0, 2)]))
        merged = [event for event in assembled.timeline.events if event.summary == "Inspected."][0]
        rival = [event for event in assembled.timeline.events if event.summary == "Looked at."][0]

        self.assertEqual(len(assembled.timeline.events), 2)
        self.assertIn(Flag.MERGED_DUPLICATE, merged.flags)
        self.assertIn(Flag.CONTRADICTION, merged.flags)
        self.assertEqual(merged.conflicts, rival.conflicts)
        self.assertNotIn(Flag.MERGED_DUPLICATE, rival.flags)

    def test_checker_sees_dates_from_explicit_date_links(self):
        documents = {
            "a.txt": ("Vehicle inspected on March 3, 2026.", explicit("Inspected.", "Vehicle inspected on March 3, 2026.")),
            "b.txt": ("Repairs began seven days after the inspection.", relative("Repairs began.", "Repairs began seven days after the inspection.", 7)),
            "c.txt": ("Repairs started March 12, 2026.", explicit("Repairs started.", "Repairs started March 12, 2026.", "2026-03-12", event_type="repair")),
        }
        case, run_input = build_input(documents)
        assembled = assemble_timeline(
            case, run_input, STAMP, [CandidateLink(1, 0)], pairs_to_links([(1, 2)]),
        )
        linked = [event for event in assembled.timeline.events if event.summary == "Repairs began."][0]

        self.assertEqual(linked.event_date, date(2026, 3, 10))
        self.assertEqual(linked.date_basis, DateBasis.CROSS_ARTIFACT)
        self.assertCountEqual(linked.conflicts[0].values, ["2026-03-10", "2026-03-12"])
        self.assertIn(Flag.CONTRADICTION, linked.flags)


class IdenticalAccountsTests(unittest.TestCase):
    def setUp(self):
        # both excerpts match their documents exactly, but that only shows where the text is.
        # it says nothing about which of the two extracted dates is right
        text = "Vehicle inspected at the shop."
        documents = {
            "a.txt": (text, explicit("Vehicle inspected.", text, "2026-03-03")),
            "b.txt": (text, explicit("Vehicle inspected.", text, "2026-03-05")),
        }
        self.case, run_input = build_input(documents)
        self.assembled = assemble_timeline(self.case, run_input, STAMP, occurrence_links=pairs_to_links([(0, 1)]))
        self.by_source = {event.source: event for event in self.assembled.timeline.events}
        self.first_id = self.case.artifacts[0].artifact_id
        self.second_id = self.case.artifacts[1].artifact_id

    def test_accounts_stay_separate(self):
        self.assertEqual(len(self.assembled.timeline.events), 2)
        self.assertEqual(self.assembled.report.merges, [])
        for event in self.assembled.timeline.events:
            self.assertNotIn(Flag.MERGED_DUPLICATE, event.flags)

    def test_each_keeps_its_own_date(self):
        self.assertEqual(self.by_source[self.first_id].event_date, date(2026, 3, 3))
        self.assertEqual(self.by_source[self.second_id].event_date, date(2026, 3, 5))

    def test_both_carry_the_conflict(self):
        for event in self.assembled.timeline.events:
            self.assertEqual(len(event.conflicts), 1)
            self.assertIn(Flag.CONTRADICTION, event.flags)
            self.assertIn(Flag.UNVERIFIED, event.flags)

    def test_each_value_stays_paired_with_its_artifact(self):
        conflict = self.by_source[self.first_id].conflicts[0]
        paired = dict(zip(conflict.artifact_ids, conflict.values))

        self.assertEqual(paired, {self.first_id: "2026-03-03", self.second_id: "2026-03-05"})

    def test_report_accounts_match_the_conflict(self):
        check = self.assembled.report.occurrence_checks[0]

        self.assertEqual(check.status, OccurrenceStatus.DATE_CONFLICT)
        self.assertEqual(
            {account.artifact_id: account.event_date.isoformat() for account in check.accounts},
            {self.first_id: "2026-03-03", self.second_id: "2026-03-05"},
        )

    def test_matching_excerpts_do_not_validate_the_dates(self):
        check = self.assembled.report.occurrence_checks[0]

        self.assertEqual(check.accounts[0].evidence.excerpt, check.accounts[1].evidence.excerpt)
        self.assertEqual(check.status, OccurrenceStatus.DATE_CONFLICT)
        self.assertEqual(self.by_source[self.first_id].confidence, 0.80)
        self.assertEqual(self.by_source[self.second_id].confidence, 0.80)


class JsonTests(AssemblyTestCase):
    def test_saved_files_round_trip(self):
        assembled = self.assemble([(A, B), (A, C), (A, UNDATED)])
        timeline_text = assembled.timeline.model_dump_json()
        report_text = assembled.report.model_dump_json()

        self.assertEqual(Timeline.model_validate_json(timeline_text), assembled.timeline)
        self.assertEqual(AssemblyReport.model_validate_json(report_text), assembled.report)

    def test_saved_json_shows_conflict_and_outcomes(self):
        assembled = self.assemble([(A, B), (A, C)])
        timeline = json.loads(assembled.timeline.model_dump_json())
        report = json.loads(assembled.report.model_dump_json())
        first = [event for event in timeline["events"] if event["summary"] == FIRST][0]

        self.assertEqual(first["conflicts"][0]["values"], ["2026-03-03", "2026-03-05"])
        self.assertIn("contradiction", first["flags"])
        self.assertEqual(report["occurrence_checks"][0]["status"], "date_conflict")
        self.assertEqual(report["occurrence_checks"][0]["link_source"], "caller_supplied_unverified")
        self.assertEqual(report["occurrence_checks"][1]["status"], "dates_agree")
        self.assertIn("confidence_conflict_note", report)


class NoOccurrenceLinksTests(AssemblyTestCase):
    def test_none_and_empty_match_the_default(self):
        self.assertEqual(
            assemble_timeline(self.case, self.run_input, STAMP, occurrence_links=None), self.without,
        )
        self.assertEqual(
            assemble_timeline(self.case, self.run_input, STAMP, occurrence_links=[]), self.without,
        )

    def test_no_conflicts_or_contradiction_flags(self):
        self.assertEqual(self.without.report.occurrence_checks, [])
        for event in self.without.timeline.events:
            self.assertEqual(event.conflicts, [])
            self.assertNotIn(Flag.CONTRADICTION, event.flags)

    def test_different_dates_alone_are_not_flagged(self):
        first = [event for event in self.without.timeline.events if event.summary == FIRST][0]
        second = [event for event in self.without.timeline.events if event.summary == SECOND][0]

        self.assertNotEqual(first.event_date, second.event_date)
        self.assertEqual(first.conflicts, [])

    def test_summary_does_not_mention_occurrence_links(self):
        self.assertNotIn("occurrence links", self.without.report.summary())

    def test_month_event_keeps_its_precision(self):
        month = [event for event in self.without.timeline.events if event.summary == "Month account"][0]
        self.assertEqual(month.date_precision, DatePrecision.MONTH)


if __name__ == "__main__":
    unittest.main()
