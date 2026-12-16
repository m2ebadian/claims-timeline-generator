# Tests for SG-4 date handling. The date arithmetic itself is tested in test_extraction.py.

import unittest
from datetime import date
from unittest import mock

from timeline_pipeline.assembly import resolve_event_dates
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.schema import (
    ArtifactExtraction,
    DateBasis,
    DatePrecision,
    ExtractedEvent,
    Flag,
)

ARTIFACT_DATE = date(2026, 3, 10)


def make_event(**fields):
    values = {
        "summary": "Something happened.",
        "event_type": "other",
        "date_text": None,
        "event_date": None,
        "date_precision": "unknown",
        "date_basis": "unknown",
        "excerpt": "Something happened.",
    }
    values.update(fields)
    return ExtractedEvent.model_validate(values)


def explicit_event(event_date="2026-03-03"):
    return make_event(date_basis="explicit", date_precision="day", event_date=event_date)


def relative_event(offset_days=-2, anchor="artifact_date", date_text="two days ago"):
    return make_event(
        date_basis="relative",
        date_precision="day",
        date_text=date_text,
        relative={"offset_days": offset_days, "anchor": anchor},
    )


def resolve_one(event, artifact_date=ARTIFACT_DATE):
    extraction = ArtifactExtraction(artifact_date=artifact_date, events=[event])
    return resolve_event_dates(extraction)[0]


class ExplicitDateTests(unittest.TestCase):
    def test_explicit_date_is_kept(self):
        dated = resolve_one(explicit_event())

        self.assertTrue(dated.resolved_date.resolved)
        self.assertEqual(dated.resolved_date.event_date, date(2026, 3, 3))
        self.assertEqual(dated.resolved_date.date_basis, DateBasis.EXPLICIT)
        self.assertEqual(dated.resolved_date.date_precision, DatePrecision.DAY)
        self.assertEqual(dated.artifact_date, ARTIFACT_DATE)
        self.assertEqual(dated.flags, ())

    def test_explicit_date_does_not_need_an_artifact_date(self):
        dated = resolve_one(explicit_event(), artifact_date=None)

        self.assertEqual(dated.resolved_date.event_date, date(2026, 3, 3))
        self.assertIsNone(dated.artifact_date)
        self.assertEqual(dated.flags, (Flag.MISSING_ARTIFACT_DATE,))

    def test_month_precision_is_kept(self):
        event = make_event(date_basis="explicit", date_precision="month", event_date="2026-03-01")
        dated = resolve_one(event)

        self.assertEqual(dated.resolved_date.date_precision, DatePrecision.MONTH)
        self.assertEqual(dated.flags, ())


class DocumentRelativeDateTests(unittest.TestCase):
    def test_offset_uses_the_artifact_date(self):
        dated = resolve_one(relative_event())

        self.assertTrue(dated.resolved_date.resolved)
        self.assertEqual(dated.resolved_date.event_date, date(2026, 3, 8))
        self.assertEqual(dated.resolved_date.date_basis, DateBasis.RELATIVE)
        self.assertEqual(dated.artifact_date, ARTIFACT_DATE)
        self.assertEqual(dated.flags, ())

    def test_original_event_is_not_changed(self):
        event = relative_event()
        dated = resolve_one(event)

        self.assertIs(dated.event, event)
        self.assertIsNone(dated.event.event_date)
        self.assertEqual(dated.event.date_text, "two days ago")


class UnresolvedDateTests(unittest.TestCase):
    def assert_unresolved(self, dated, reason_text, flags):
        self.assertFalse(dated.resolved_date.resolved)
        self.assertIsNone(dated.resolved_date.event_date)
        self.assertEqual(dated.resolved_date.date_precision, DatePrecision.UNKNOWN)
        self.assertIn(reason_text, dated.resolved_date.reason)
        self.assertEqual(dated.flags, flags)

    def test_event_with_no_date(self):
        self.assert_unresolved(resolve_one(make_event()), "no calendar date", (Flag.UNDATED,))

    def test_relative_date_without_artifact_date(self):
        dated = resolve_one(relative_event(), artifact_date=None)
        self.assert_unresolved(dated, "no artifact_date", (Flag.UNDATED, Flag.MISSING_ARTIFACT_DATE))

    def test_relative_to_another_event(self):
        dated = resolve_one(relative_event(offset_days=7, anchor="the inspection"))

        self.assert_unresolved(dated, "cross-artifact", (Flag.UNDATED,))
        self.assertEqual(dated.artifact_date, ARTIFACT_DATE)

    def test_offset_out_of_range(self):
        dated = resolve_one(relative_event(offset_days=5000))
        self.assert_unresolved(dated, "out of range", (Flag.UNDATED,))

    def test_vague_relative_phrase(self):
        dated = resolve_one(relative_event(offset_days=-7, date_text="last week"))

        self.assert_unresolved(dated, "not an exact day", (Flag.UNDATED,))
        self.assertEqual(dated.event.date_text, "last week")

    def test_overflow_at_both_ends_of_the_date_range(self):
        for artifact_date, offset in [(date.min, -1), (date.max, 1)]:
            with self.subTest(artifact_date=artifact_date):
                dated = resolve_one(relative_event(offset_days=offset), artifact_date=artifact_date)
                self.assert_unresolved(dated, "supported date range", (Flag.UNDATED,))


class ResolveEventDatesTests(unittest.TestCase):
    def test_events_stay_in_order(self):
        events = [explicit_event(), make_event(), relative_event()]
        extraction = ArtifactExtraction(artifact_date=ARTIFACT_DATE, events=events)
        dated_events = resolve_event_dates(extraction)

        self.assertEqual([dated.event for dated in dated_events], events)
        self.assertEqual([dated.resolved_date.index for dated in dated_events], [0, 1, 2])

    def test_no_events(self):
        extraction = ArtifactExtraction(artifact_date=ARTIFACT_DATE, events=[])
        self.assertEqual(resolve_event_dates(extraction), [])

    def test_dates_come_from_the_extraction_resolver(self):
        extraction = ArtifactExtraction(artifact_date=ARTIFACT_DATE, events=[relative_event()])
        marker = ResolvedDate(0, date(2000, 1, 1), DatePrecision.DAY, DateBasis.RELATIVE, True)

        with mock.patch(
            "timeline_pipeline.assembly.dates.resolve_extraction", return_value=(marker,)
        ) as resolver:
            dated = resolve_event_dates(extraction)[0]

        resolver.assert_called_once_with(extraction)
        self.assertIs(dated.resolved_date, marker)


if __name__ == "__main__":
    unittest.main()


class MissingYearTests(unittest.TestCase):
    """A day and month with no year get the document's year (prompt rule); it must not land in the future."""

    def yearless(self, event_date, date_text="On December 28 the car was towed."):
        return make_event(date_basis="explicit", date_precision="day", event_date=event_date,
                          date_text=date_text, excerpt=date_text)

    def test_moves_back_a_year_when_far_after_the_document(self):
        # a January letter about "December 28": the model gave it the letter's year
        dated = resolve_one(self.yearless("2026-12-28"), artifact_date=date(2026, 1, 9))

        self.assertTrue(dated.resolved_date.resolved)
        self.assertEqual(dated.resolved_date.event_date, date(2025, 12, 28))
        self.assertTrue(dated.resolved_date.year_guessed)
        self.assertIn("year before", dated.resolved_date.reason)

    def test_written_year_is_kept(self):
        for text in ("On December 28, 2026 the car was towed.", "12/28/26", "Dec 28 '26"):
            with self.subTest(text=text):
                dated = resolve_one(self.yearless("2026-12-28", text), artifact_date=date(2026, 1, 9))
                self.assertEqual(dated.resolved_date.event_date, date(2026, 12, 28))
                self.assertFalse(dated.resolved_date.year_guessed)

    def test_empty_date_text_falls_back_to_the_excerpt(self):
        event = make_event(date_basis="explicit", date_precision="day", event_date="2026-12-28",
                           date_text="", excerpt="On December 28, 2026 the car was towed.")
        dated = resolve_one(event, artifact_date=date(2026, 1, 9))
        self.assertEqual(dated.resolved_date.event_date, date(2026, 12, 28))
        self.assertFalse(dated.resolved_date.year_guessed)

    def test_month_and_day_without_year_is_not_a_written_year(self):
        dated = resolve_one(self.yearless("2026-12-28", "12/28"), artifact_date=date(2026, 1, 9))
        self.assertEqual(dated.resolved_date.event_date, date(2025, 12, 28))

    def test_near_future_is_kept(self):
        # "repairs are scheduled for March 20" in a March letter is a real future date
        dated = resolve_one(self.yearless("2026-03-20", "scheduled for March 20"))
        self.assertEqual(dated.resolved_date.event_date, date(2026, 3, 20))
        self.assertFalse(dated.resolved_date.year_guessed)

    def test_no_artifact_date_is_left_alone(self):
        dated = resolve_one(self.yearless("2026-12-28"), artifact_date=None)
        self.assertEqual(dated.resolved_date.event_date, date(2026, 12, 28))

    def test_29_february_is_left_undated(self):
        dated = resolve_one(self.yearless("2028-02-29", "on February 29"), artifact_date=date(2027, 8, 1))
        self.assertFalse(dated.resolved_date.resolved)
        self.assertIsNone(dated.resolved_date.event_date)
        self.assertIn(Flag.UNDATED, dated.flags)

    def test_guessed_year_lowers_the_confidence(self):
        from timeline_pipeline.assembly.confidence import GUESSED_YEAR_CAP, ReasonCode, score_candidate
        from timeline_pipeline.assembly.candidates import AssemblyCandidate
        from timeline_pipeline.assembly.grounding import GroundingResult, GroundingStatus

        dated = resolve_one(self.yearless("2026-12-28"), artifact_date=date(2026, 1, 9))
        grounding = mock.Mock(spec=GroundingResult, status=GroundingStatus.MATCHED)
        candidate = AssemblyCandidate("art-1", dated.event, grounding, dated.resolved_date,
                                      dated.artifact_date, dated.flags)
        scored = score_candidate(candidate)

        self.assertEqual(scored.score, GUESSED_YEAR_CAP)
        self.assertIn(ReasonCode.DATE_YEAR_GUESSED, [reason.code for reason in scored.reasons])


class BusinessDayTests(unittest.TestCase):
    # ARTIFACT_DATE, 2026-03-10, is a Tuesday
    def test_business_days_skip_weekends(self):
        from timeline_pipeline.extraction.dates import add_business_days
        friday = date(2026, 3, 13)
        self.assertEqual(add_business_days(friday, 1), date(2026, 3, 16))   # Monday
        self.assertEqual(add_business_days(friday, 3), date(2026, 3, 18))
        self.assertEqual(add_business_days(date(2026, 3, 16), -1), friday)  # Monday back to Friday
        self.assertEqual(add_business_days(friday, 0), friday)

    def test_business_days_in_the_text_count_weekdays(self):
        for words in ("4 business days ago", "four working days ago", "4 work-days ago"):
            with self.subTest(words=words):
                dated = resolve_one(relative_event(offset_days=-4, date_text=words))
                self.assertEqual(dated.resolved_date.event_date, date(2026, 3, 4))  # Wed, past the weekend

    def test_plain_days_still_count_calendar_days(self):
        dated = resolve_one(relative_event(offset_days=-4, date_text="four days ago"))
        self.assertEqual(dated.resolved_date.event_date, date(2026, 3, 6))

    def test_cross_document_offsets_count_business_days_too(self):
        from timeline_pipeline.extraction.dates import resolve_event
        event = relative_event(offset_days=3, date_text="3 business days after the inspection")
        result = resolve_event(0, event, date(2026, 3, 13))  # as cross_document.py calls it, from a Friday anchor
        self.assertEqual(result.event_date, date(2026, 3, 18))
