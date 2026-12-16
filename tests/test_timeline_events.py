# Tests for building final TimelineEvents from an AssemblyRun. No model calls.

import unittest
import uuid
from dataclasses import replace
from datetime import date

from timeline_pipeline.assembly import GroundingStatus, build_timeline_events, make_event_id, run_assembly
from timeline_pipeline.assembly.timeline import choose_primary
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    DateBasis,
    DatePrecision,
    ExtractedEvent,
    Flag,
    ID_NAMESPACE,
    PageRange,
)

CASE_ID = "case-1"
TEXT = "Payment issued on March 3. Noted. Noted. Called the shop."
PAID = "Payment issued on March 3."
DATED_DOC = date(2026, 3, 5)


def make_artifact(artifact_id):
    pages = (PageRange(page_number=1, char_start=0, char_end=len(TEXT)),)
    return Artifact(artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=TEXT, pages=pages)


def explicit(excerpt=PAID, summary="Payment issued.", event_date="2026-03-03", precision="day"):
    return ExtractedEvent(
        summary=summary,
        event_type="payment",
        date_text="March 3",
        event_date=event_date,
        date_precision=precision,
        date_basis="explicit",
        excerpt=excerpt,
    )


def relative(excerpt=PAID, summary="Payment issued."):
    return ExtractedEvent(
        summary=summary,
        event_type="payment",
        date_text="two days ago",
        event_date=None,
        date_precision="day",
        date_basis="relative",
        relative={"offset_days": -2, "anchor": "artifact_date"},
        excerpt=excerpt,
    )


def undated(excerpt=PAID, summary="Payment issued."):
    return ExtractedEvent(
        summary=summary,
        event_type="other",
        date_text=None,
        event_date=None,
        date_precision="unknown",
        date_basis="unknown",
        excerpt=excerpt,
    )


def assemble(documents, case_id=CASE_ID):
    # documents is {artifact_id: (artifact_date, [events])}, in case order
    artifacts = []
    for artifact_id in documents:
        artifact = make_artifact(artifact_id)
        artifacts.append(artifact.model_copy(update={"case_id": case_id}))

    report = ExtractionReport(case_id=case_id, model="test/model", prompt_version="extract_v2")
    extractions = {}
    for artifact_id, (artifact_date, events) in documents.items():
        extractions[artifact_id] = ArtifactExtraction(artifact_date=artifact_date, events=events)
        report.add(ArtifactExtractionResult(
            artifact_id=artifact_id, filename=f"{artifact_id}.txt", status="extracted", events=len(events),
        ))

    case = Case(case_id=case_id, artifacts=tuple(artifacts))
    return run_assembly(case, ExtractionRun(report=report, extractions=extractions))


def build(documents, case_id=CASE_ID):
    return build_timeline_events(assemble(documents, case_id))


class SourceSelectionTests(unittest.TestCase):
    def test_explicit_date_beats_relative_date(self):
        event = build({"art-1": (DATED_DOC, [relative()]), "art-2": (DATED_DOC, [explicit()])})[0]

        self.assertEqual(event.source, "art-2")
        self.assertEqual(event.date_basis, DateBasis.EXPLICIT)
        self.assertEqual(event.date_text, "March 3")
        self.assertEqual(event.confidence, 0.65)  # still the group's lowest score

    def test_higher_individual_score_wins_when_both_explicit(self):
        event = build({"art-1": (None, [explicit()]), "art-2": (DATED_DOC, [explicit()])})[0]

        self.assertEqual(event.source, "art-2")
        self.assertEqual(event.artifact_date, DATED_DOC)
        self.assertEqual(event.confidence, 0.75)

    def test_artifact_id_breaks_a_tie_whatever_the_case_order(self):
        documents = {"art-2": (DATED_DOC, [explicit()]), "art-1": (DATED_DOC, [explicit()])}
        self.assertEqual(build(documents)[0].source, "art-1")

    def test_event_index_is_the_last_tie_breaker(self):
        run = assemble({"art-1": (DATED_DOC, [explicit()])})
        candidate = run.merge_result.candidates[0]
        later = replace(candidate, resolved_date=replace(candidate.resolved_date, index=5))

        self.assertIs(choose_primary([(later, 0.8), (candidate, 0.8)]), candidate)


class MergedEventTests(unittest.TestCase):
    def setUp(self):
        self.documents = {"art-2": (None, [explicit()]), "art-1": (DATED_DOC, [explicit()])}
        self.events = build(self.documents)

    def test_one_event_for_the_group(self):
        self.assertEqual(len(self.events), 1)

    def test_every_member_keeps_its_exact_evidence_primary_first(self):
        event = self.events[0]

        self.assertEqual([item.artifact_id for item in event.evidence], ["art-1", "art-2"])
        self.assertEqual(event.source_excerpt, event.evidence[0].excerpt)
        for item in event.evidence:
            self.assertEqual(item.char_start, 0)
            self.assertEqual(item.char_end, len(PAID))
            self.assertEqual(item.page, 1)

    def test_flags_are_combined_without_duplicates(self):
        documents = {"art-1": (None, [explicit()]), "art-2": (None, [explicit()])}
        flags = build(documents)[0].flags

        self.assertEqual(flags, [Flag.UNVERIFIED, Flag.MISSING_ARTIFACT_DATE, Flag.MERGED_DUPLICATE])

    def test_flag_from_any_member_is_kept(self):
        self.assertIn(Flag.MISSING_ARTIFACT_DATE, self.events[0].flags)
        self.assertIn(Flag.MERGED_DUPLICATE, self.events[0].flags)

    def test_no_conflicts_are_invented(self):
        self.assertEqual(self.events[0].conflicts, [])


class SeparateEventTests(unittest.TestCase):
    def test_unique_grounding_keeps_exact_evidence(self):
        event = build({"art-1": (DATED_DOC, [explicit()])})[0]

        self.assertEqual(event.evidence[0].char_start, 0)
        self.assertEqual(event.evidence[0].char_end, len(PAID))
        self.assertEqual(event.evidence[0].page, 1)
        self.assertEqual(event.flags, [Flag.UNVERIFIED])
        self.assertEqual(event.confidence, 0.80)

    def test_possible_duplicates_stay_separate_and_are_not_marked_merged(self):
        events = build({
            "art-1": (DATED_DOC, [explicit(summary="Paid the insured.")]),
            "art-2": (DATED_DOC, [explicit(summary="Paid the shop.")]),
        })

        self.assertEqual(len(events), 2)
        for event in events:
            self.assertNotIn(Flag.MERGED_DUPLICATE, event.flags)
            self.assertEqual(event.conflicts, [])

    def test_ambiguous_grounding_has_no_offsets_and_stays_in_the_report(self):
        run = assemble({"art-1": (DATED_DOC, [explicit("Noted.")])})
        event = build_timeline_events(run)[0]
        evidence = event.evidence[0]

        self.assertEqual(evidence.artifact_id, "art-1")
        self.assertEqual(evidence.excerpt, "Noted.")
        self.assertIsNone(evidence.page)
        self.assertIsNone(evidence.char_start)
        self.assertIsNone(evidence.char_end)
        self.assertIn(Flag.UNVERIFIED, event.flags)
        self.assertNotIn(Flag.UNGROUNDED, event.flags)
        self.assertEqual(run.report.grounding_problems[0].status, GroundingStatus.AMBIGUOUS)
        self.assertEqual(run.report.grounding_problems[0].match_count, 2)

    def test_unmatched_and_invalid_are_unverified_source_claims(self):
        for excerpt in ("Not in the document.", "   "):
            with self.subTest(excerpt=excerpt):
                event = build({"art-1": (DATED_DOC, [explicit(excerpt)])})[0]
                evidence = event.evidence[0]

                self.assertEqual(evidence.excerpt, excerpt)
                self.assertIsNone(evidence.page)
                self.assertIsNone(evidence.char_start)
                self.assertIsNone(evidence.char_end)
                self.assertIn(Flag.UNGROUNDED, event.flags)
                self.assertIn(Flag.UNVERIFIED, event.flags)

    def test_every_event_is_unverified(self):
        events = build({
            "art-1": (DATED_DOC, [explicit(), undated(), explicit("Missing.", event_date="2026-04-01")]),
            "art-2": (DATED_DOC, [explicit()]),
        })
        for event in events:
            self.assertIn(Flag.UNVERIFIED, event.flags)

    def test_event_and_artifact_dates_stay_separate(self):
        event = build({"art-1": (DATED_DOC, [explicit()])})[0]

        self.assertEqual(event.event_date, date(2026, 3, 3))
        self.assertEqual(event.artifact_date, DATED_DOC)

    def test_undated_event_keeps_undated_flag_and_no_date(self):
        event = build({"art-1": (DATED_DOC, [undated()])})[0]

        self.assertIsNone(event.event_date)
        self.assertEqual(event.date_precision, DatePrecision.UNKNOWN)
        self.assertIn(Flag.UNDATED, event.flags)
        self.assertEqual(event.confidence, 0.40)


class EventIdTests(unittest.TestCase):
    def test_id_uses_the_documented_encoding(self):
        canonical = '["timeline_event","case-1",[["art-1",0],["art-2",0]]]'
        expected = "evt-" + uuid.uuid5(ID_NAMESPACE, canonical).hex

        event = build({"art-1": (DATED_DOC, [explicit()]), "art-2": (DATED_DOC, [explicit()])})[0]

        self.assertEqual(event.event_id, expected)

    def test_id_does_not_depend_on_member_or_case_order(self):
        forward = build({"art-1": (DATED_DOC, [explicit()]), "art-2": (DATED_DOC, [explicit()])})
        backward = build({"art-2": (DATED_DOC, [explicit()]), "art-1": (DATED_DOC, [explicit()])})

        self.assertEqual(forward[0].event_id, backward[0].event_id)

    def test_id_is_repeatable(self):
        documents = {"art-1": (DATED_DOC, [explicit(), undated()])}
        self.assertEqual(
            [event.event_id for event in build(documents)],
            [event.event_id for event in build(documents)],
        )

    def test_id_does_not_depend_on_position_in_the_timeline(self):
        alone = build({"art-1": (DATED_DOC, [explicit()])})[0]
        with_earlier_events = build({
            "art-1": (DATED_DOC, [explicit()]),
            "art-2": (DATED_DOC, [explicit("Called the shop.", summary="Called.", event_date="2026-01-01")]),
        })

        self.assertEqual(with_earlier_events[1].event_id, alone.event_id)

    def test_different_case_gives_a_different_id(self):
        documents = {"art-1": (DATED_DOC, [explicit()])}
        self.assertNotEqual(build(documents)[0].event_id, build(documents, case_id="case-2")[0].event_id)

    def test_changing_extraction_order_can_change_ids(self):
        first = explicit()
        second = explicit("Called the shop.", summary="Called.")

        ids = {event.summary: event.event_id for event in build({"art-1": (DATED_DOC, [first, second])})}
        swapped = {event.summary: event.event_id for event in build({"art-1": (DATED_DOC, [second, first])})}

        self.assertNotEqual(ids["Called."], swapped["Called."])

    def test_ids_are_unique(self):
        events = build({
            "art-1": (DATED_DOC, [explicit(), undated(), undated("Called the shop.")]),
            "art-2": (DATED_DOC, [undated()]),
        })
        ids = [event.event_id for event in events]
        self.assertEqual(len(ids), len(set(ids)))

    def test_make_event_id_sorts_members(self):
        run = assemble({"art-1": (DATED_DOC, [explicit()]), "art-2": (DATED_DOC, [explicit()])})
        candidates = list(run.merge_result.candidates)

        self.assertEqual(make_event_id(CASE_ID, candidates), make_event_id(CASE_ID, candidates[::-1]))


class OrderingTests(unittest.TestCase):
    def test_chronological_with_undated_last(self):
        events = build({"art-1": (DATED_DOC, [
            undated(),
            explicit("Called the shop.", summary="Later.", event_date="2026-03-09"),
            explicit(summary="Earlier.", event_date="2026-03-01"),
        ])})

        self.assertEqual([event.summary for event in events], ["Earlier.", "Later.", "Payment issued."])
        self.assertIsNone(events[-1].event_date)

    def test_same_day_events_sort_by_id(self):
        events = build({"art-1": (DATED_DOC, [
            explicit(summary="A."), explicit("Called the shop.", summary="B."), explicit("Noted.", summary="C."),
        ])})
        ids = [event.event_id for event in events]

        self.assertEqual(ids, sorted(ids))

    def test_undated_events_sort_by_id(self):
        events = build({"art-1": (DATED_DOC, [undated(), undated("Called the shop."), undated("Noted.")])})
        ids = [event.event_id for event in events]

        self.assertEqual(ids, sorted(ids))

    def test_month_precision_is_kept(self):
        event = build({"art-1": (DATED_DOC, [explicit(event_date="2026-03-01", precision="month")])})[0]

        self.assertEqual(event.date_precision, DatePrecision.MONTH)
        self.assertEqual(event.confidence, 0.65)

    def test_year_precision_is_kept(self):
        event = build({"art-1": (DATED_DOC, [explicit(event_date="2026-01-01", precision="year")])})[0]
        self.assertEqual(event.date_precision, DatePrecision.YEAR)


class NoCandidateLossTests(unittest.TestCase):
    def test_every_candidate_is_represented_once(self):
        run = assemble({
            "art-1": (DATED_DOC, [
                explicit(),
                undated("Noted."),
                explicit("Missing.", event_date="2026-04-01"),
                explicit("   ", event_date="2026-04-02"),
            ]),
            "art-2": (DATED_DOC, [explicit(), explicit(summary="Other.", event_date="2026-05-01")]),
        })
        events = build_timeline_events(run)

        self.assertEqual(len(run.merge_result.candidates), 6)
        self.assertEqual(len(events), 5)
        self.assertEqual(sum(len(event.evidence) for event in events), 6)

    def test_scores_come_from_the_report(self):
        run = assemble({"art-1": (DATED_DOC, [explicit("Missing."), undated()])})
        events = build_timeline_events(run)
        reported = sorted(item.score for item in run.report.candidate_scores)

        self.assertEqual(sorted(event.confidence for event in events), reported)

    def test_no_candidates_gives_no_events(self):
        self.assertEqual(build({"art-1": (DATED_DOC, [])}), [])

    def test_assembly_run_is_not_changed(self):
        run = assemble({"art-1": (DATED_DOC, [explicit()]), "art-2": (DATED_DOC, [explicit()])})
        report_before = run.report.model_dump()
        events_before = [candidate.event.model_dump() for candidate in run.merge_result.candidates]
        flags_before = [candidate.flags for candidate in run.merge_result.candidates]

        build_timeline_events(run)

        self.assertEqual(run.report.model_dump(), report_before)
        self.assertEqual([candidate.event.model_dump() for candidate in run.merge_result.candidates], events_before)
        self.assertEqual([candidate.flags for candidate in run.merge_result.candidates], flags_before)


if __name__ == "__main__":
    unittest.main()


class SortOrderTests(unittest.TestCase):
    # SG-4: date, then precision (day before month), then the earlier-written document, then event_id
    def make(self, event_id, event_date, precision="day", artifact_date=None):
        from timeline_pipeline.schema import Evidence, TimelineEvent
        return TimelineEvent(
            event_id=event_id, event_date=event_date, date_precision=precision, date_basis="explicit",
            date_text=None, event_type="other", summary="x", source="art-1", artifact_date=artifact_date,
            source_excerpt="x", evidence=[Evidence(artifact_id="art-1", excerpt="x")], confidence=0.5,
        )

    def test_order(self):
        from datetime import date
        from timeline_pipeline.assembly.timeline import event_sort_key
        events = [
            self.make("evt-undated", None, "unknown"),
            self.make("evt-month", date(2026, 3, 1), "month"),
            self.make("evt-day-late-doc", date(2026, 3, 1), "day", date(2026, 3, 9)),
            self.make("evt-day-early-doc", date(2026, 3, 1), "day", date(2026, 3, 2)),
            self.make("evt-day-no-doc-date", date(2026, 3, 1), "day", None),
            self.make("evt-earlier", date(2026, 2, 27), "day"),
        ]
        ordered = [e.event_id for e in sorted(events, key=event_sort_key)]
        self.assertEqual(ordered, ["evt-earlier", "evt-day-early-doc", "evt-day-late-doc", "evt-day-no-doc-date",
                                   "evt-month", "evt-undated"])
