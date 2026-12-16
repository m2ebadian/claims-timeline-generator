# Pipeline-only assembly steps: applying single-anchor discoveries, and folding undated
# restatements into the one dated event they describe. Both are off unless asked for.

import unittest
from datetime import date, datetime, timezone

from timeline_pipeline.assembly import assemble_timeline
from timeline_pipeline.assembly.folding import overlap_ratio
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.schema import (
    Artifact,
    ArtifactExtraction,
    Case,
    DateBasis,
    ExtractedEvent,
    Flag,
    PageRange,
)

CASE_ID = "case-1"
STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
DOC_DATE = date(2026, 3, 20)


def explicit(excerpt, summary, event_type="inspection", event_date="2026-03-03"):
    return ExtractedEvent(summary=summary, event_type=event_type, date_text=excerpt, event_date=event_date,
                          date_precision="day", date_basis="explicit", excerpt=excerpt)


def relative(excerpt, summary, anchor, event_type="repair", offset=7):
    return ExtractedEvent(summary=summary, event_type=event_type, date_text=excerpt, event_date=None,
                          date_precision="day", date_basis="relative",
                          relative={"offset_days": offset, "anchor": anchor}, excerpt=excerpt)


def undated(excerpt, summary, event_type="loss"):
    return ExtractedEvent(summary=summary, event_type=event_type, date_text=None, event_date=None,
                          date_precision="unknown", date_basis="unknown", excerpt=excerpt)


def assemble(documents, **options):
    artifacts, extractions = [], {}
    report = ExtractionReport(case_id=CASE_ID, model="test/model", prompt_version="extract_v3")
    for artifact_id, (text, events) in documents.items():
        artifacts.append(Artifact(artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=text,
                                  pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),)))
        extractions[artifact_id] = ArtifactExtraction(artifact_date=DOC_DATE, events=events)
        report.add(ArtifactExtractionResult(artifact_id=artifact_id, filename=f"{artifact_id}.txt",
                                            status="extracted", events=len(events)))
    case = Case(case_id=CASE_ID, artifacts=tuple(artifacts))
    return assemble_timeline(case, ExtractionRun(report=report, extractions=extractions), STAMP, **options)


def named(assembled, summary):
    return [e for e in assembled.timeline.events if e.summary == summary][0]


INSPECTED = "Inspection INSP-001-A completed on March 3, 2026."
SAME_DAY = "Temporary measures were installed on the same day as inspection INSP-001-A."


class OverlapRatioTests(unittest.TestCase):
    def test_needs_two_shared_words_and_a_non_empty_own_set(self):
        self.assertEqual(overlap_ratio({"a"}, {"a", "b"}), 0.0)
        self.assertEqual(overlap_ratio(set(), set()), 0.0)
        self.assertEqual(overlap_ratio({"a", "b"}, {"a", "b", "c", "d"}), 0.5)


class AutoLinkTests(unittest.TestCase):
    def documents(self):
        return {
            "art-a": (INSPECTED, [explicit(INSPECTED, "Inspection completed.")]),
            "art-b": (SAME_DAY, [relative(SAME_DAY, "Temporary measures installed.", "inspection INSP-001-A",
                                          offset=0)]),
        }

    def test_off_by_default(self):
        event = named(assemble(self.documents()), "Temporary measures installed.")
        self.assertIsNone(event.event_date)

    def test_single_anchor_is_applied_and_labelled(self):
        assembled = assemble(self.documents(), auto_links=True)
        event = named(assembled, "Temporary measures installed.")
        self.assertEqual(event.event_date, date(2026, 3, 3))
        self.assertEqual(event.date_basis, DateBasis.CROSS_ARTIFACT)
        self.assertNotIn(Flag.UNDATED, event.flags)
        self.assertEqual([e.artifact_id for e in event.evidence], ["art-b", "art-a"])  # anchor kept as evidence
        report = assembled.report
        self.assertEqual(report.date_links_source, "auto_single_match")
        self.assertIn("automatically", report.date_links_note)
        self.assertEqual(report.date_link_resolutions[0].status.value, "resolved")

    def test_ambiguous_anchor_is_not_applied(self):
        documents = self.documents()
        second = "Inspection INSP-001-A also noted on March 9, 2026."
        documents["art-c"] = (second, [explicit(second, "Inspection noted.", event_date="2026-03-09")])
        event = named(assemble(documents, auto_links=True), "Temporary measures installed.")
        self.assertIsNone(event.event_date)

    def test_caller_links_win(self):
        assembled = assemble(self.documents(), auto_links=True, links=[])
        self.assertIsNone(named(assembled, "Temporary measures installed.").event_date)


LOSS = "Loss: rear-end collision on January 10, 2026."
LOSS_AGAIN = "The loss was a rear-end collision with a rental."
PAID = "Payment of $500 issued for towing on March 4, 2026."
PAID_AGAIN = "Towing payment of $500 was issued to the vendor."


class FoldingTests(unittest.TestCase):
    def test_off_by_default(self):
        assembled = assemble({"art-a": (LOSS, [explicit(LOSS, "Rear-end collision.", "loss", "2026-01-10")]),
                              "art-b": (LOSS_AGAIN, [undated(LOSS_AGAIN, "Loss was a rear-end collision.")])})
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_undated_loss_joins_the_only_dated_loss(self):
        assembled = assemble({"art-a": (LOSS, [explicit(LOSS, "Rear-end collision.", "loss", "2026-01-10")]),
                              "art-b": (LOSS_AGAIN, [undated(LOSS_AGAIN, "Loss was a rear-end collision.")])},
                             fold_undated_events=True)
        (event,) = assembled.timeline.events
        self.assertEqual(event.event_date, date(2026, 1, 10))
        self.assertEqual({e.artifact_id for e in event.evidence}, {"art-a", "art-b"})  # nothing lost
        self.assertIn(Flag.MERGED_DUPLICATE, event.flags)
        (fold,) = assembled.report.folded_undated
        self.assertEqual(fold.into_event_id, event.event_id)
        link = assembled.report.event_links[0]
        self.assertEqual(len(link.candidate_indexes), 2)

    def test_two_dated_losses_leave_the_restatement_alone(self):
        other = "Second loss: hail on February 2, 2026."
        assembled = assemble({"art-a": (LOSS, [explicit(LOSS, "Rear-end collision.", "loss", "2026-01-10")]),
                              "art-c": (other, [explicit(other, "Hail damage.", "loss", "2026-02-02")]),
                              "art-b": (LOSS_AGAIN, [undated(LOSS_AGAIN, "Loss was a rear-end collision.")])},
                             fold_undated_events=True)
        self.assertEqual(len(assembled.timeline.events), 3)
        self.assertEqual(assembled.report.folded_undated, [])

    def test_other_types_need_matching_wording(self):
        unrelated = "A payment was requested by the insured."
        assembled = assemble({"art-a": (PAID, [explicit(PAID, "Towing payment issued.", "payment", "2026-03-04")]),
                              "art-b": (PAID_AGAIN, [undated(PAID_AGAIN, "Towing payment issued to vendor.", "payment")]),
                              "art-c": (unrelated, [undated(unrelated, "Insured asked for money.", "payment")])},
                             fold_undated_events=True)
        summaries = sorted(e.summary for e in assembled.timeline.events)
        self.assertEqual(summaries, ["Insured asked for money.", "Towing payment issued."])

    def test_event_with_date_wording_is_never_folded(self):
        vague = "The loss happened sometime last spring."
        event = ExtractedEvent(summary="Loss last spring.", event_type="loss", date_text="last spring",
                               event_date=None, date_precision="unknown", date_basis="unknown", excerpt=vague)
        assembled = assemble({"art-a": (LOSS, [explicit(LOSS, "Rear-end collision.", "loss", "2026-01-10")]),
                              "art-b": (vague, [event])}, fold_undated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def fold(self, dated, undated_events, event_type="other"):
        documents = {"art-a": (" ".join(x[0] for x in dated),
                               [explicit(text, summary, event_type, day) for text, summary, day in dated])}
        for n, (text, summary) in enumerate(undated_events):
            documents[f"art-u{n}"] = (text, [undated(text, summary, event_type)])
        return assemble(documents, fold_undated_events=True)

    def test_summary_match_folds_when_the_excerpt_dilutes_the_words(self):
        # Auto Claim 1: the restatement's excerpt is a long sentence, its summary is not
        long = ("Per the shop's final invoice and the insured's call, repairs were completed and the "
                "rental was returned after the adjuster closed the supplement.")
        assembled = self.fold([("Repairs were completed on September 22, 2026.",
                                "Repairs were completed on September 22, 2026.", "2026-09-22")],
                              [(long, "Repairs were completed.")], "repair")
        self.assertEqual(len(assembled.timeline.events), 1)
        self.assertIn("summary matches", assembled.report.folded_undated[0].reason)

    def test_names_alone_do_not_fold_contact_or_other_events(self):
        # Auto Claim 1: a pickup from the shop is not the tow to the same shop
        assembled = self.fold([("Capital City Towing towed the vehicle to Lansing Collision Center on 9/8.",
                                "Capital City Towing towed the vehicle to Lansing Collision Center.", "2026-09-08")],
                              [("Per the rental desk, the insured later collected it once the shop had "
                                "finished and signed the release form at the front counter.",
                                "The vehicle was picked up from Lansing Collision Center.")])
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_paperwork_words_do_not_fold(self):
        # Auto Claim 12: two different documents included in the investigation
        assembled = self.fold([("A police report was included in the claim investigation on 8/12.",
                                "A police report was included in the claim investigation.", "2026-08-12")],
                              [("Recorded accounts from both parties were gathered by the adjuster during the "
                                "follow-up calls and attached afterwards.",
                                "Statements from both drivers were included in the claim investigation.")],
                              "contact")
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_summary_check_does_not_break_a_tie(self):
        # Auto Claim 5: "The vehicle was recovered." also matches photos of "the recovered vehicle"
        assembled = self.fold([("Police recovered the stolen vehicle on 8/7.", "Police recovered the stolen vehicle.", "2026-08-07"),
                               ("Photos of the recovered vehicle were taken on 8/10.",
                                "Photos documented the recovered vehicle.", "2026-08-10")],
                              [("Vehicle recovered.", "The vehicle was recovered.")])
        self.assertEqual(len(assembled.timeline.events), 3)  # two matches: left for the reviewer
        self.assertEqual(assembled.report.folded_undated, [])


if __name__ == "__main__":
    unittest.main()
