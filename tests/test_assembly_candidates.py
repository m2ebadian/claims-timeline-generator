# Tests for SG-4 per-event assembly candidates.

import unittest
from datetime import date

from timeline_pipeline.assembly import GroundingStatus, build_candidates
from timeline_pipeline.schema import Artifact, ArtifactExtraction, ExtractedEvent, Flag, PageRange

ARTIFACT_DATE = date(2026, 3, 10)
TEXT = "Paid on March 3, 2026.\n\nCalled two days ago. Noted. Noted."


def make_artifact():
    pages = (
        PageRange(page_number=1, char_start=0, char_end=22),
        PageRange(page_number=2, char_start=24, char_end=len(TEXT)),
    )
    return Artifact(artifact_id="art-1", case_id="case-1", filename="a.txt", text=TEXT, pages=pages)


def make_event(excerpt, **fields):
    values = {
        "summary": "Something happened.",
        "event_type": "other",
        "date_text": None,
        "event_date": None,
        "date_precision": "unknown",
        "date_basis": "unknown",
        "excerpt": excerpt,
    }
    values.update(fields)
    return ExtractedEvent.model_validate(values)


def explicit_event(excerpt="Paid on March 3, 2026."):
    return make_event(excerpt, date_basis="explicit", date_precision="day", event_date="2026-03-03")


def relative_event(excerpt="Called two days ago."):
    return make_event(
        excerpt,
        date_basis="relative",
        date_precision="day",
        date_text="two days ago",
        relative={"offset_days": -2, "anchor": "artifact_date"},
    )


def build(events, artifact_date=ARTIFACT_DATE):
    extraction = ArtifactExtraction(artifact_date=artifact_date, events=events)
    return build_candidates(make_artifact(), extraction)


class GroundedCandidateTests(unittest.TestCase):
    def test_explicit_event_keeps_everything(self):
        event = explicit_event()
        candidate = build([event])[0]

        self.assertEqual(candidate.artifact_id, "art-1")
        self.assertIs(candidate.event, event)
        self.assertEqual(candidate.grounding.status, GroundingStatus.MATCHED)
        self.assertEqual(candidate.grounding.evidence.char_start, 0)
        self.assertEqual(candidate.grounding.evidence.char_end, 22)
        self.assertEqual(candidate.grounding.evidence.page, 1)
        self.assertEqual(candidate.resolved_date.event_date, date(2026, 3, 3))
        self.assertEqual(candidate.artifact_date, ARTIFACT_DATE)
        self.assertEqual(candidate.flags, ())

    def test_relative_event_gets_resolved_date(self):
        candidate = build([relative_event()])[0]

        self.assertEqual(candidate.grounding.evidence.page, 2)
        self.assertEqual(candidate.resolved_date.event_date, date(2026, 3, 8))
        self.assertIsNone(candidate.event.event_date)
        self.assertEqual(candidate.flags, ())


class KeptCandidateTests(unittest.TestCase):
    def test_unmatched_event_is_ungrounded_but_keeps_its_date(self):
        candidate = build([explicit_event("Not in the document.")])[0]

        self.assertEqual(candidate.grounding.status, GroundingStatus.UNMATCHED)
        self.assertIsNone(candidate.grounding.evidence)
        self.assertEqual(candidate.resolved_date.event_date, date(2026, 3, 3))
        self.assertEqual(candidate.flags, (Flag.UNGROUNDED,))

    def test_ambiguous_event_is_not_ungrounded(self):
        candidate = build([explicit_event("Noted.")])[0]

        self.assertEqual(candidate.grounding.status, GroundingStatus.AMBIGUOUS)
        self.assertEqual(candidate.grounding.match_count, 2)
        self.assertIsNone(candidate.grounding.evidence)
        self.assertEqual(candidate.flags, ())

    def test_invalid_excerpt_is_ungrounded(self):
        candidate = build([explicit_event("   ")])[0]

        self.assertEqual(candidate.grounding.status, GroundingStatus.INVALID)
        self.assertEqual(candidate.flags, (Flag.UNGROUNDED,))

    def test_undated_event_keeps_its_evidence(self):
        candidate = build([make_event("Called two days ago.")])[0]

        self.assertEqual(candidate.grounding.status, GroundingStatus.MATCHED)
        self.assertIsNone(candidate.resolved_date.event_date)
        self.assertEqual(candidate.flags, (Flag.UNDATED,))

    def test_unmatched_and_undated_flags_combine(self):
        candidate = build([relative_event("Not in the document.")], artifact_date=None)[0]

        self.assertEqual(
            candidate.flags,
            (Flag.UNDATED, Flag.MISSING_ARTIFACT_DATE, Flag.UNGROUNDED),
        )
        self.assertIsNone(candidate.artifact_date)

    def test_ambiguous_and_undated_only_flags_undated(self):
        candidate = build([make_event("Noted.")])[0]

        self.assertEqual(candidate.grounding.status, GroundingStatus.AMBIGUOUS)
        self.assertEqual(candidate.flags, (Flag.UNDATED,))


class BuildCandidatesTests(unittest.TestCase):
    def test_every_event_is_kept_in_order(self):
        events = [
            explicit_event(),
            explicit_event("Not in the document."),
            make_event("Noted."),
            make_event("   "),
            relative_event(),
        ]
        candidates = build(events)

        self.assertEqual([candidate.event for candidate in candidates], events)
        self.assertEqual([candidate.resolved_date.index for candidate in candidates], [0, 1, 2, 3, 4])
        self.assertEqual(
            [candidate.grounding.status for candidate in candidates],
            [
                GroundingStatus.MATCHED,
                GroundingStatus.UNMATCHED,
                GroundingStatus.AMBIGUOUS,
                GroundingStatus.INVALID,
                GroundingStatus.MATCHED,
            ],
        )

    def test_same_excerpt_on_two_events_stays_two_candidates(self):
        candidates = build([explicit_event(), relative_event("Paid on March 3, 2026.")])

        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0].grounding.evidence, candidates[1].grounding.evidence)

    def test_no_events(self):
        self.assertEqual(build([]), [])


if __name__ == "__main__":
    unittest.main()
