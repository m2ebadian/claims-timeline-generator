# Merging reworded restatements of one event from different documents (assembly/restatements.py).
# Off unless asked for; run_case turns it on.

import unittest
from datetime import date

from test_auto_links_and_folding import assemble, explicit

from timeline_pipeline.schema import ExtractedEvent, Flag

FNOL = "On September 8, 2026, Capital City Towing removed the insured vehicle and transported it to Lansing Collision Center."
POLICE = "Capital City Towing arrived on September 8, 2026 and removed the insured vehicle, transporting it to Lansing Collision Center."
RECEIPT = "Service Date: September 8, 2026. Capital City Towing delivered the vehicle to Lansing Collision Center. Tow Charge: $185.00"


def event(excerpt, summary, event_type="other", event_date="2026-09-08", people=(), amounts=()):
    return explicit(excerpt, summary, event_type, event_date).model_copy(
        update={"people": list(people), "amounts": list(amounts)})


def tow_documents():
    return {
        "art-fnol": (FNOL, [event(FNOL, "Capital City Towing removed the vehicle and took it to Lansing Collision Center.")]),
        "art-police": (POLICE, [event(POLICE, "Capital City Towing removed the vehicle to Lansing Collision Center.")]),
        "art-receipt": (RECEIPT, [event(RECEIPT, "Capital City Towing delivered the vehicle to Lansing Collision Center.",
                                        amounts=["$185.00"])]),
    }


class RestatementMergeTests(unittest.TestCase):
    def test_off_by_default(self):
        assembled = assemble(tow_documents())
        self.assertEqual(len(assembled.timeline.events), 3)
        self.assertEqual(assembled.report.merged_restatements, [])

    def test_one_tow_told_by_three_documents_becomes_one_event(self):
        assembled = assemble(tow_documents(), merge_restated_events=True)
        (tow,) = assembled.timeline.events

        self.assertEqual(tow.event_date, date(2026, 9, 8))
        self.assertEqual({e.artifact_id for e in tow.evidence}, {"art-fnol", "art-police", "art-receipt"})
        self.assertIn(Flag.MERGED_DUPLICATE, tow.flags)
        self.assertEqual(tow.amounts, ["$185.00"])  # the receipt's amount isn't lost

        (merge,) = assembled.report.merged_restatements
        self.assertEqual(merge.event_id, tow.event_id)
        self.assertEqual(len(merge.merged_event_ids), 2)
        self.assertEqual(merge.artifact_ids, ["art-fnol", "art-police", "art-receipt"])
        (link,) = assembled.report.event_links
        self.assertEqual(len(link.candidate_indexes), 3)

    def test_two_events_from_one_document_never_merge(self):
        arrived = "Capital City Towing arrived on September 8, 2026 at the scene to remove the insured vehicle for Lansing Collision Center."
        documents = tow_documents()
        text = FNOL + "\n" + arrived
        documents["art-fnol"] = (text, [
            event(FNOL, "Capital City Towing removed the vehicle and took it to Lansing Collision Center."),
            event(arrived, "Capital City Towing arrived to remove the vehicle for Lansing Collision Center."),
        ])
        assembled = assemble(documents, merge_restated_events=True)
        # any group holding both FNOL events is left alone
        for merge in assembled.report.merged_restatements:
            self.assertEqual(len(merge.artifact_ids), len(merge.merged_event_ids) + 1)
        fnol_events = [e for e in assembled.timeline.events if any(x.artifact_id == "art-fnol" for x in e.evidence)]
        self.assertEqual(len(fnol_events), 2)

    def test_different_days_stay_apart(self):
        documents = tow_documents()
        later = POLICE.replace("September 8", "September 9")
        documents["art-police"] = (later, [event(later, "Capital City Towing removed the vehicle to Lansing Collision Center.",
                                                 event_date="2026-09-09")])
        assembled = assemble(documents, merge_restated_events=True)
        dates = sorted(e.event_date for e in assembled.timeline.events)
        self.assertEqual(dates, [date(2026, 9, 8), date(2026, 9, 9)])  # FNOL + receipt merged, police alone

    def test_different_people_stay_apart(self):
        first = "Adjuster called the insured on October 2, 2026 to review the repair estimate and rental coverage."
        second = "On October 2, 2026 the adjuster called the claimant to review the repair estimate and rental coverage."
        assembled = assemble({
            "art-a": (first, [event(first, "Adjuster called to review the repair estimate and rental coverage.",
                                    "contact", "2026-10-02", people=["Jordan Ellis"])]),
            "art-b": (second, [event(second, "Adjuster called to review the repair estimate and rental coverage.",
                                     "contact", "2026-10-02", people=["Sam Lee"])]),
        }, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)
        self.assertEqual(assembled.report.merged_restatements, [])

    def test_conflicting_amounts_stay_apart(self):
        first = "Payment of $500.00 issued to Capital City Towing on September 20, 2026 for the tow."
        second = "On September 20, 2026 a payment of $650.00 was issued to Capital City Towing for the tow."
        assembled = assemble({
            "art-a": (first, [event(first, "Payment issued to Capital City Towing for the tow.", "payment",
                                    "2026-09-20", amounts=["$500.00"])]),
            "art-b": (second, [event(second, "Payment issued to Capital City Towing for the tow.", "payment",
                                     "2026-09-20", amounts=["$650.00"])]),
        }, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_amount_list_contained_in_the_other_merges(self):
        first = "Final repair payment of $7,468.61 issued on September 24, 2026 after the $500.00 deductible."
        second = "On September 24, 2026 the final repair payment of $7,468.61 was issued to the insured."
        assembled = assemble({
            "art-a": (first, [event(first, "Final repair payment issued after the deductible.", "payment",
                                    "2026-09-24", amounts=["$7,468.61", "$500.00"])]),
            "art-b": (second, [event(second, "Final repair payment issued to the insured.", "payment",
                                     "2026-09-24", amounts=["$7,468.61"])]),
        }, merge_restated_events=True)
        (payment,) = assembled.timeline.events
        self.assertEqual(payment.amounts, ["$7,468.61", "$500.00"])


class UnitTests(unittest.TestCase):
    def test_amounts_fit(self):
        from timeline_pipeline.assembly.restatements import amounts_fit
        self.assertTrue(amounts_fit(None, ["$1"]))
        self.assertTrue(amounts_fit(["$1", "$2"], ["$1"]))
        self.assertFalse(amounts_fit(["$1", "$2"], ["$1", "$3"]))


if __name__ == "__main__":
    unittest.main()


class SameDayLossTests(unittest.TestCase):
    # a claim has one loss: same-day loss events from different documents merge even when worded differently
    POLICE = "A 2019 Ford F-150 failed to stop on September 8, 2026 and struck the rear of a 2022 Honda CR-V."
    FNOL = "Date of Loss September 8, 2026. The insured was rear-ended while stopped at a red light."

    def documents(self, fnol_date="2026-09-08"):
        fnol = self.FNOL.replace("September 8", "September 9") if fnol_date != "2026-09-08" else self.FNOL
        return {
            "art-police": (self.POLICE, [event(self.POLICE, "Pickup truck struck the Honda.", "loss", "2026-09-08")]),
            "art-fnol": (fnol, [event(fnol, "Insured rear-ended at a red light.", "loss", fnol_date)]),
        }

    def test_off_by_default(self):
        self.assertEqual(len(assemble(self.documents()).timeline.events), 2)

    def test_merged_into_one_loss(self):
        assembled = assemble(self.documents(), merge_restated_events=True)
        (loss,) = assembled.timeline.events
        self.assertEqual({e.artifact_id for e in loss.evidence}, {"art-police", "art-fnol"})
        self.assertIn(Flag.MERGED_DUPLICATE, loss.flags)
        (merge,) = assembled.report.merged_restatements
        self.assertEqual(merge.rule, "same_day_loss")

    def test_different_days_are_left_to_the_contradiction_step(self):
        events = assemble(self.documents("2026-09-09"), merge_restated_events=True).timeline.events
        self.assertEqual(len(events), 2)

    def test_two_losses_in_one_document_stay_apart(self):
        text = self.POLICE + "\n" + self.FNOL
        assembled = assemble({"art-one": (text, [event(self.POLICE, "Pickup truck struck the Honda.", "loss", "2026-09-08"),
                                                 event(self.FNOL, "Insured rear-ended at a red light.", "loss", "2026-09-08")])},
                             merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)


class SameDayMilestoneTests(unittest.TestCase):
    # an inspection / estimate / decision / repair / payment told by two documents on one day is one event,
    # even when one summary is a bare "Payment was issued." and the other names the amount and payee
    LOG = "06/20/2026 Payment was issued."
    LETTER = "On June 20, 2026 a repair payment of $3,786.70 was issued to Northside Collision."

    def payment_documents(self, letter_amounts=("$3,786.70",), log_amounts=()):
        return {
            "art-log": (self.LOG, [event(self.LOG, "Payment was issued.", "payment", "2026-06-20",
                                         amounts=log_amounts)]),
            "art-letter": (self.LETTER, [event(self.LETTER, "A repair payment of $3,786.70 was issued to Northside Collision.",
                                               "payment", "2026-06-20", amounts=letter_amounts)]),
        }

    def test_off_by_default(self):
        self.assertEqual(len(assemble(self.payment_documents()).timeline.events), 2)

    def test_merged_into_one_event(self):
        assembled = assemble(self.payment_documents(), merge_restated_events=True)
        (payment,) = assembled.timeline.events
        self.assertEqual({e.artifact_id for e in payment.evidence}, {"art-log", "art-letter"})
        self.assertIn(Flag.MERGED_DUPLICATE, payment.flags)
        self.assertEqual(payment.amounts, ["$3,786.70"])
        (merge,) = assembled.report.merged_restatements
        self.assertEqual(merge.rule, "same_day_milestone")

    def test_merged_event_keeps_the_most_detailed_summary(self):
        (payment,) = assemble(self.payment_documents(), merge_restated_events=True).timeline.events
        self.assertEqual(payment.summary, "A repair payment of $3,786.70 was issued to Northside Collision.")

    def test_summary_detail_counts_amounts_dates_and_names(self):
        from timeline_pipeline.assembly.restatements import summary_detail
        self.assertEqual(summary_detail("Payment was issued."), (0, 3))
        self.assertEqual(summary_detail("A repair payment of $3,786.70 was issued to Northside Collision."), (3, 10))
        self.assertGreater(summary_detail("Inspection completed on 09/14."), summary_detail("Inspection completed."))

    def test_different_amounts_stay_apart(self):
        events = assemble(self.payment_documents(log_amounts=["$500.00"]), merge_restated_events=True).timeline.events
        self.assertEqual(len(events), 2)

    def test_same_document_stays_apart(self):
        text = self.LOG + "\n" + self.LETTER
        assembled = assemble({"art-one": (text, [
            event(self.LOG, "Payment was issued.", "payment", "2026-06-20"),
            event(self.LETTER, "A repair payment was issued to Northside Collision.", "payment", "2026-06-20"),
        ])}, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_different_types_and_days_stay_apart(self):
        docs = self.payment_documents()
        text, (letter,) = docs["art-letter"]
        docs["art-letter"] = (text, [letter.model_copy(update={"event_type": "estimate"})])
        self.assertEqual(len(assemble(docs, merge_restated_events=True).timeline.events), 2)
        docs = self.payment_documents()
        text = self.LETTER.replace("June 20", "June 21")
        docs["art-letter"] = (text, [event(text, "A repair payment was issued.", "payment", "2026-06-21")])
        self.assertEqual(len(assemble(docs, merge_restated_events=True).timeline.events), 2)

    def test_different_people_stay_apart(self):
        first = "On October 6, 2026 appraiser Morgan Lee inspected the Honda."
        second = "On October 6, 2026 appraiser Dana Cole inspected the Subaru."
        assembled = assemble({
            "art-a": (first, [event(first, "Morgan Lee inspected the Honda.", "inspection", "2026-10-06", people=["Morgan Lee"])]),
            "art-b": (second, [event(second, "Dana Cole inspected the Subaru.", "inspection", "2026-10-06", people=["Dana Cole"])]),
        }, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_payment_decision_does_not_merge_with_another_decision(self):
        first = "On October 8, 2026 an initial repair payment of $4,362.44 was authorized."
        second = "Repair authorization was issued to Northside Collision on October 8, 2026."
        assembled = assemble({
            "art-a": (first, [event(first, "An initial repair payment was authorized.", "decision", "2026-10-08")]),
            "art-b": (second, [event(second, "Repair authorization was issued to the shop.", "decision", "2026-10-08")]),
        }, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_two_approvals_of_the_same_kind_merge(self):
        first = "On September 29, 2026 the supplement was reviewed and approved."
        second = "Supplement approved by the insurer September 29, 2026."
        assembled = assemble({
            "art-a": (first, [event(first, "The supplement was reviewed and approved.", "decision", "2026-09-29")]),
            "art-b": (second, [event(second, "The insurer approved the supplement.", "decision", "2026-09-29")]),
        }, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 1)

    def test_other_and_contact_events_are_not_merged_by_this_rule(self):
        first = "On September 12, 2026 EMS transported the insured to the hospital."
        second = "The vehicle was towed from the scene on September 12, 2026."
        assembled = assemble({
            "art-a": (first, [event(first, "EMS transported the insured.", "other", "2026-09-12")]),
            "art-b": (second, [event(second, "The vehicle was towed.", "other", "2026-09-12")]),
        }, merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_payment_decision_no_longer_keeps_two_copies_of_another_decision_apart(self):
        # Auto Claim 11: the payment authorization used to block the whole day's decisions
        paid = "On October 8, 2026 an initial repair payment of $4,362.44 was authorized."
        issued = "Repair authorization was issued to Northside Collision on October 8, 2026."
        received = "10/08/2026 Repair authorization was received."
        assembled = assemble({
            "art-a": (paid, [event(paid, "An initial repair payment was authorized.", "decision", "2026-10-08")]),
            "art-b": (issued, [event(issued, "Repair authorization was issued to Northside Collision.", "decision", "2026-10-08")]),
            "art-c": (received, [event(received, "Repair authorization was received.", "decision", "2026-10-08")]),
        }, merge_restated_events=True)
        summaries = sorted(e.summary for e in assembled.timeline.events)
        self.assertEqual(summaries, ["An initial repair payment was authorized.",
                                     "Repair authorization was issued to Northside Collision."])
        self.assertEqual([m.rule for m in assembled.report.merged_restatements], ["same_day_milestone"])


class GreedyGroupTests(unittest.TestCase):
    # Auto Claim 2: one report says EMS evaluated Elena Marquez and, separately, transported her. The
    # evaluation is linked to the transport copies by similar text, and used to keep all of them apart.
    REPORT = ("Fairview EMS transported Elena Marquez to Fairview Regional Hospital on September 12, 2026.\n"
              "Fairview EMS evaluated Elena Marquez at the scene on September 12, 2026.")
    HOSPITAL = "On September 12, 2026 Fairview EMS transported Elena Marquez to Fairview Regional Hospital."
    LETTER = "Elena Marquez was transported to Fairview Regional Hospital by Fairview EMS on September 12, 2026."

    def documents(self, people=("Elena Marquez", "patient Elena Marquez", "policyholder Elena Marquez")):
        transport, evaluation = self.REPORT.split("\n")
        return {
            "art-report": (self.REPORT, [
                event(transport, "Fairview EMS transported Elena Marquez to Fairview Regional Hospital.",
                      "other", "2026-09-12", people=[people[0]]),
                event(evaluation, "Fairview EMS evaluated Elena Marquez at the scene.",
                      "other", "2026-09-12", people=[people[0]]),
            ]),
            "art-hospital": (self.HOSPITAL, [event(self.HOSPITAL, "Fairview EMS transported Elena Marquez to Fairview Regional Hospital.",
                                                   "other", "2026-09-12", people=[people[1]])]),
            "art-letter": (self.LETTER, [event(self.LETTER, "Elena Marquez was transported to Fairview Regional Hospital.",
                                               "other", "2026-09-12", people=[people[2]])]),
        }

    def test_copies_merge_and_the_other_event_from_the_same_report_stays(self):
        assembled = assemble(self.documents(), merge_restated_events=True)
        transport = [e for e in assembled.timeline.events if "transported" in e.summary]
        evaluation = [e for e in assembled.timeline.events if "evaluated" in e.summary]
        self.assertEqual(len(transport), 1)
        self.assertEqual({x.artifact_id for x in transport[0].evidence}, {"art-report", "art-hospital", "art-letter"})
        self.assertEqual(len(evaluation), 1)
        self.assertEqual({x.artifact_id for x in evaluation[0].evidence}, {"art-report"})

    def test_role_words_in_front_of_a_name_are_ignored(self):
        from timeline_pipeline.assembly.restatements import EXTRA_ROLE_WORDS
        self.assertTrue({"patient", "policyholder", "witness", "officer"} <= EXTRA_ROLE_WORDS)
        assembled = assemble(self.documents(), merge_restated_events=True)
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_greedy_groups_joins_only_members_that_fit_every_other(self):
        from unittest import mock
        from timeline_pipeline.assembly import restatements
        events = ["a", "b", "c", "d"]
        # a-b, b-c and b-d are linked, but a and c may not merge (one document): the most similar
        # pair a-b joins first, so c stays out of the group and d, which fits both, joins it
        fits = {(0, 1), (1, 2), (0, 3), (1, 3)}
        scores = {("a", "b"): 0.9, ("b", "c"): 0.5}
        with mock.patch.object(restatements, "compatible",
                               lambda x, y, *_: (events.index(x), events.index(y)) in fits),              mock.patch.object(restatements, "similarity", lambda x, y: scores.get((x, y), 0.1)):
            groups = restatements.greedy_groups(events, [None] * 4, {(0, 1), (1, 2), (1, 3)}, ())
        self.assertEqual(groups, [[0, 1, 3]])


class SameDayRestatementTests(unittest.TestCase):
    def two(self, first_summary, second_summary, event_type="contact", people=((), ())):
        first = f"08/13/2026 {first_summary}"
        second = f"On August 13, 2026: {second_summary}"
        return assemble({
            "art-a": (first, [event(first, first_summary, event_type, "2026-08-13", people=people[0])]),
            "art-b": (second, [event(second, second_summary, event_type, "2026-08-13", people=people[1])]),
        }, merge_restated_events=True)

    def test_same_thing_in_other_words_merges(self):
        assembled = self.two("A telephone statement was obtained from witness Morgan Price.",
                             "A witness statement was obtained.")
        (merged,) = assembled.timeline.events
        self.assertIn(Flag.MERGED_DUPLICATE, merged.flags)

    def test_same_wording(self):
        from timeline_pipeline.assembly.restatements import same_wording

        def check(first, second):
            return same_wording(event("x", first, "contact"), event("x", second, "contact"))

        self.assertTrue(check("A telephone statement was obtained from witness Morgan Price.",
                              "A witness statement was obtained."))
        self.assertTrue(check("A subrogation referral was opened.",
                              "The subrogation referral was opened for recovery of the deductible."))
        # names alone, or only who did it, are not the same thing
        self.assertFalse(check("Fairview EMS evaluated Elena Marquez at the scene.",
                               "Fairview EMS transported Elena Marquez to Fairview Regional Hospital."))
        self.assertFalse(check("Police contacted the driver.",
                               "Police confirmed that the other vehicle and driver had been identified."))
        self.assertFalse(check("Claim was reported.", "Claim was closed."))

    def test_claim_reported_merges(self):
        assembled = self.two("Natalie Brooks reported the claim to the insurance company on August 13, 2026.",
                             "The claim was reported on August 13, 2026.")
        self.assertEqual(len(assembled.timeline.events), 1)

    def test_shared_actor_words_alone_do_not_merge(self):
        assembled = self.two("Police contacted the driver.",
                             "Police confirmed that the other vehicle and driver had been identified.")
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_milestone_types_are_not_merged_by_this_rule(self):
        assembled = self.two("The rental vehicle inspection was completed.", "The vehicle inspection was completed.",
                             "inspection", people=(["Dana Cole"], ["Morgan Lee"]))
        self.assertEqual(len(assembled.timeline.events), 2)

    def test_wording_ignores_names_numbers_and_actors(self):
        from timeline_pipeline.assembly.restatements import wording
        self.assertEqual(wording("Fairview EMS evaluated Elena Marquez at the scene."), {"evaluated", "scene"})
        self.assertEqual(wording("Jordan Ellis picked up a rental vehicle."), {"picked", "up", "rental"})
        self.assertEqual(wording("Repairs were completed on 09/14."), {"repairs", "completed"})
