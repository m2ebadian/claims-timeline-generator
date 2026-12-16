# Disagreeing accounts of one occurrence (assembly/conflicting.py): merged, both values kept, flagged.

import unittest
from datetime import date
from unittest import mock

from test_auto_links_and_folding import assemble, explicit

from timeline_pipeline.assembly import conflicting
from timeline_pipeline.schema import Flag

FNOL = "The insured's vehicle was rear-ended on September 8, 2026 while stopped at a light."
POLICE = "Collision occurred on September 7, 2026 at Grand River Ave and Abbot Rd."


def event(excerpt, summary, event_type, event_date, amounts=()):
    return explicit(excerpt, summary, event_type, event_date).model_copy(update={"amounts": list(amounts)})


def assemble_on(documents, on=True):
    return assemble(documents, merge_restated_events=True, flag_contradictions=on)


class LossDateTests(unittest.TestCase):
    def documents(self, police_date="2026-09-07", police=POLICE):
        return {
            "art-fnol": (FNOL, [event(FNOL, "Insured vehicle rear-ended.", "loss", "2026-09-08")]),
            "art-police": (police, [event(police, "Vehicle 2 struck Vehicle 1.", "loss", police_date)]),
        }

    def test_off_by_default(self):
        self.assertEqual(len(assemble_on(self.documents(), on=False).timeline.events), 2)

    def test_two_loss_dates_become_one_contradicted_event(self):
        assembled = assemble_on(self.documents())
        (loss,) = assembled.timeline.events
        self.assertIn(Flag.CONTRADICTION, loss.flags)
        self.assertIn(Flag.MERGED_DUPLICATE, loss.flags)
        (conflict,) = loss.conflicts
        self.assertEqual(conflict.attribute, "event_date")
        self.assertEqual(sorted(conflict.values), ["2026-09-07", "2026-09-08"])
        self.assertEqual(set(conflict.artifact_ids), {"art-fnol", "art-police"})
        self.assertEqual({e.artifact_id for e in loss.evidence}, {"art-fnol", "art-police"})  # nothing lost
        (found,) = assembled.report.found_contradictions
        self.assertEqual((found.rule, found.attribute), ("loss_date", "event_date"))
        self.assertEqual(len(assembled.report.event_links[0].candidate_indexes), 2)

    def test_losses_far_apart_are_two_losses(self):
        police = POLICE.replace("September 7", "August 20")
        events = assemble_on(self.documents("2026-08-20", police)).timeline.events
        self.assertEqual(sorted(e.event_date for e in events), [date(2026, 8, 20), date(2026, 9, 8)])
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))


class AmountTests(unittest.TestCase):
    LETTER = "A payment of $9,800.00 was issued on November 20, 2026 for roof repairs."
    LEDGER = "Roof repair payment issued on November 20, 2026: $8,900.00"

    def documents(self, ledger_amount="$8,900.00", extra=None):
        ledger = self.LEDGER.replace("$8,900.00", ledger_amount)
        docs = {
            "art-letter": (self.LETTER, [event(self.LETTER, "Roof repair payment issued.", "payment", "2026-11-20",
                                               ["$9,800.00"])]),
            "art-ledger": (ledger, [event(ledger, "Roof repair payment issued.", "payment", "2026-11-20",
                                          [ledger_amount])]),
        }
        if extra:
            docs["art-other"] = extra
        return docs

    def test_two_amounts_become_one_contradicted_payment(self):
        (payment,) = assemble_on(self.documents()).timeline.events
        (conflict,) = payment.conflicts
        self.assertEqual(conflict.attribute, "amounts")
        self.assertEqual(sorted(conflict.values), ["$8,900.00", "$9,800.00"])
        self.assertIn(Flag.CONTRADICTION, payment.flags)

    def test_a_third_payment_that_day_makes_it_ambiguous(self):
        rental = "Rental payment of $310.00 issued on November 20, 2026."
        extra = (rental, [event(rental, "Rental payment issued.", "payment", "2026-11-20", ["$310.00"])])
        events = assemble_on(self.documents(extra=extra)).timeline.events
        self.assertEqual(len(events), 3)
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))

    def test_shared_amount_is_not_a_contradiction(self):
        # one list contains the other: a restatement (merged by restatements.py), not a conflict
        events = assemble_on(self.documents(ledger_amount="$9,800.00")).timeline.events
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))

    def test_other_types_are_not_checked(self):
        notes = "Inspected the kitchen ceiling on October 14, 2026."
        email = "The adjuster came out to inspect on October 16, 2026."
        events = assemble_on({
            "art-notes": (notes, [event(notes, "Kitchen ceiling inspected.", "inspection", "2026-10-14")]),
            "art-email": (email, [event(email, "Adjuster inspected.", "inspection", "2026-10-16")]),
        }).timeline.events
        self.assertEqual(len(events), 2)


class ReconcileTests(unittest.TestCase):
    # AO Level 5: a field register and a vendor's job log give one activity two dates
    REGISTER = "Field services register indicates: Repair work started on February 26, 2026."
    LOG = ("Regarding assignment SYN-L5-002-FS, our job log records the same activity (repair work started) "
           "on February 28, 2026. Please reconcile this date with the field services record.")

    def documents(self, log=LOG, log_date="2026-02-28", extra=None):
        docs = {
            "art-register": (self.REGISTER, [event(self.REGISTER, "Repair work started.", "repair", "2026-02-26")]),
            "art-log": (log, [event(log, "The job log records repair work starting on February 28, 2026, with a "
                                         "request to reconcile that date.", "repair", log_date)]),
        }
        if extra:
            docs["art-other"] = extra
        return docs

    def test_same_activity_on_another_date_becomes_one_contradicted_event(self):
        assembled = assemble_on(self.documents())
        (repair,) = assembled.timeline.events
        self.assertIn(Flag.CONTRADICTION, repair.flags)
        self.assertEqual(repair.summary, "Repair work started.")  # the plain record is kept, not the dispute
        (conflict,) = repair.conflicts
        self.assertEqual(conflict.attribute, "event_date")
        self.assertEqual(conflict.values, ["2026-02-26", "2026-02-28"])
        self.assertEqual(conflict.artifact_ids, ["art-register", "art-log"])
        self.assertEqual({e.artifact_id for e in repair.evidence}, {"art-register", "art-log"})
        (found,) = assembled.report.found_contradictions
        self.assertEqual(found.rule, "reconcile_date")

    def test_off_when_contradictions_are_off(self):
        self.assertEqual(len(assemble_on(self.documents(), on=False).timeline.events), 2)

    def test_no_dispute_wording_means_two_events(self):
        log = "Our job log records repair work started on February 28, 2026."
        events = assemble_on(self.documents(log=log)).timeline.events
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))

    def test_another_activity_is_not_matched(self):
        log = self.LOG.replace("repair work started", "emergency mitigation completed")
        events = assemble_on(self.documents(log=log)).timeline.events
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))

    def test_too_far_apart_is_not_matched(self):
        log = self.LOG.replace("February 28", "March 20")
        events = assemble_on(self.documents(log=log, log_date="2026-03-20")).timeline.events
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))

    def test_two_possible_records_is_ambiguous(self):
        crew = "Crew sheet: repair work started on March 1, 2026."
        extra = (crew, [event(crew, "Repair work started.", "repair", "2026-03-01")])
        events = assemble_on(self.documents(extra=extra)).timeline.events
        self.assertTrue(all(Flag.CONTRADICTION not in e.flags for e in events))

# --- assignment date rule (#14): the real Level 5 text, with hand-made extracted events ---------------
# Documents are AO's Level 5 Packet 2 (and 1, 10) as this repo's ingestion reads them; the events are what
# a model would extract from them. No model output was replayed: the trial's cache isn't on this computer.

def header(title, claim, document_date, line="Personal Auto", insured="Cameron Price"):
    return (f"{title}\nClaim reference: {claim}\nPolicy line: {line}\nClaimant / insured: {insured}\n"
            f"Document date: {document_date}\n")


P2_FIELD_LINE = "Field services register indicates: Repair work started on February 26, 2026."
P2_FIELD = (header("FIELD SERVICES INSPECTION RECORD", "SYN-L5-002", "March 01, 2026") + P2_FIELD_LINE + "\n"
            "Reference: field assignment SYN-L5-002-FS. Scope relates to the reported vehicle theft and recovery.")
P2_EMAIL_LINE = ("Regarding assignment SYN-L5-002-FS, our job log records the same activity (repair work started) "
                 "on February 28, 2026.")
RECONCILE = "Please reconcile this with the field services record before treating the activity date as established."
P2_EMAIL = (header("CORRESPONDENCE: DATE RECONCILIATION", "SYN-L5-002", "March 03, 2026") + P2_EMAIL_LINE + "\n"
            "Please reconcile this with the field services record before treating the activity date as established.")
P2_WORK_ORDER_LINE = "Approval recorded on February 24, 2026 for assignment SYN-L5-002-WO."
P2_WORK_ORDER = (header("VENDOR WORK ORDER", "SYN-L5-002", "February 26, 2026") + P2_WORK_ORDER_LINE + "\n"
                 "Materials were ordered following approval. This record is not evidence of completed work.")


def account(excerpt, summary, event_date, event_type="repair"):
    return explicit(excerpt, summary, event_type, event_date)


def assemble_documents(documents, on=True):
    """documents: {artifact_id: (text, artifact_date, events)}: like assemble(), with each document's own date."""
    from test_auto_links_and_folding import CASE_ID, STAMP

    from timeline_pipeline.assembly import assemble_timeline
    from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
    from timeline_pipeline.schema import Artifact, ArtifactExtraction, Case, PageRange

    artifacts, extractions = [], {}
    report = ExtractionReport(case_id=CASE_ID, model="test/model", prompt_version="extract_v3")
    for artifact_id, (text, artifact_date, events) in documents.items():
        artifacts.append(Artifact(artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=text,
                                  pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),)))
        extractions[artifact_id] = ArtifactExtraction(artifact_date=artifact_date, events=events)
        report.add(ArtifactExtractionResult(artifact_id=artifact_id, filename=f"{artifact_id}.txt",
                                            status="extracted", events=len(events)))
    case = Case(case_id=CASE_ID, artifacts=tuple(artifacts))
    return assemble_timeline(case, ExtractionRun(report=report, extractions=extractions), STAMP,
                             merge_restated_events=True, flag_contradictions=on)


def packet_2(field=P2_FIELD, field_line=P2_FIELD_LINE, field_date="2026-02-26", field_doc_date="2026-03-01",
             email=P2_EMAIL, email_line=P2_EMAIL_LINE, email_date="2026-02-28", extra=None):
    documents = {
        "art-field": (field, field_doc_date, [account(field_line, "Repair work started.", field_date)]),
        "art-email": (email, "2026-03-03", [account(email_line, "Repair work started, per the job log.", email_date)]),
        "art-work-order": (P2_WORK_ORDER, "2026-02-26", [account(P2_WORK_ORDER_LINE, "Repair approval recorded.",
                                                                   "2026-02-24", "decision")]),
    }
    documents.update(extra or {})
    return documents


def contradicted(assembled):
    return [e for e in assembled.timeline.events if Flag.CONTRADICTION in e.flags]


class BothDateRulesTests(unittest.TestCase):
    def test_assignment_rule_merges_first_and_the_event_is_merged_once(self):
        # packet 2 fits both rules; the assignment rule runs first and the reconcile rule skips the pair
        assembled = assemble_documents(packet_2())
        (found,) = assembled.report.found_contradictions
        self.assertEqual(found.rule, "same_assignment_date")
        (repair,) = [e for e in assembled.timeline.events if e.event_type.value == "repair"]
        self.assertEqual(len(repair.conflicts), 1)


class AssignmentDateTests(unittest.TestCase):
    # These packets also carry "the same activity (...)" wording; turn the reconcile rule off so each
    # test checks the assignment rule alone (ReconcileTests covers that rule).
    def setUp(self):
        patcher = mock.patch.object(conflicting, "reconcile_pairs", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_not_merged(self, documents, repairs=2):
        assembled = assemble_documents(documents)
        self.assertEqual(contradicted(assembled), [])
        self.assertEqual(sum(1 for e in assembled.timeline.events if e.event_type.value in ("repair", "inspection")),
                         repairs)
        self.assertEqual(assembled.report.found_contradictions, [])

    def test_packet_2_field_record_and_job_log_become_one_contradicted_event(self):
        assembled = assemble_documents(packet_2())
        (repair,) = [e for e in assembled.timeline.events if e.event_type.value == "repair"]
        self.assertIn(Flag.CONTRADICTION, repair.flags)
        self.assertIn(Flag.MERGED_DUPLICATE, repair.flags)
        (conflict,) = repair.conflicts
        self.assertEqual(conflict.attribute, "event_date")
        self.assertEqual(sorted(conflict.values), ["2026-02-26", "2026-02-28"])
        self.assertEqual(set(conflict.artifact_ids), {"art-field", "art-email"})
        self.assertEqual({(e.artifact_id, e.excerpt) for e in repair.evidence},
                         {("art-field", P2_FIELD_LINE), ("art-email", P2_EMAIL_LINE)})  # both accounts kept
        # primary-date policy: the kept event shows the primary account's date, listed first in conflicts
        self.assertEqual(repair.event_date.isoformat(), conflict.values[0])
        (found,) = assembled.report.found_contradictions
        self.assertEqual((found.rule, found.attribute), ("same_assignment_date", "event_date"))
        self.assertEqual(len(assembled.timeline.events), 2)  # the work-order approval is untouched

    def test_off_when_contradiction_flagging_is_off(self):
        self.assertEqual(len(assemble_documents(packet_2(), on=False).timeline.events), 3)

    def test_packet_1_completion_with_a_wrapped_date(self):
        field_line = "Field services register indicates: Emergency mitigation completed on February 15, 2026."
        field = (header("FIELD SERVICES INSPECTION RECORD", "SYN-L5-001", "February 18, 2026", insured="Parker Lane")
                 + field_line + "\n"
                 "Reference: field assignment SYN-L5-001-FS. Scope relates to the reported rear-end collision.")
        email_line = ("Regarding assignment SYN-L5-001-FS, our job log records the same activity (emergency mitigation "
                      "completed) on February\n17, 2026.")  # the PDF wraps the date
        email = (header("CORRESPONDENCE: DATE RECONCILIATION", "SYN-L5-001", "February 20, 2026", insured="Parker Lane")
                 + email_line + "\n" + RECONCILE)
        assembled = assemble_documents({
            "art-field": (field, "2026-02-18", [account(field_line, "Emergency mitigation completed.", "2026-02-15")]),
            "art-email": (email, "2026-02-20", [account(email_line, "Emergency mitigation completed.", "2026-02-17")]),
        })
        (event,) = assembled.timeline.events
        self.assertEqual(sorted(event.conflicts[0].values), ["2026-02-15", "2026-02-17"])

    def test_packet_10_inspection(self):
        field_line = "Field services register indicates: On-site inspection performed on March 30, 2026."
        field = (header("FIELD SERVICES INSPECTION RECORD", "SYN-L5-010", "April 02, 2026", "Homeowners", "Riley Morgan")
                 + field_line + "\nReference: field assignment SYN-L5-010-FS. "
                 "Scope relates to the reported fallen tree on detached garage.")
        email_line = ("Regarding assignment SYN-L5-010-FS, our job log records the same activity (on-site inspection "
                      "performed) on March 31,\n2026.")
        email = (header("CORRESPONDENCE: DATE RECONCILIATION", "SYN-L5-010", "April 04, 2026", "Homeowners", "Riley Morgan")
                 + email_line + "\n" + RECONCILE)
        assembled = assemble_documents({
            "art-field": (field, "2026-04-02", [account(field_line, "On-site inspection.", "2026-03-30", "inspection")]),
            "art-email": (email, "2026-04-04", [account(email_line, "On-site inspection.", "2026-03-31", "inspection")]),
        })
        self.assertEqual(len(contradicted(assembled)), 1)

    def test_a_report_written_the_same_day_as_the_work_still_counts(self):
        # the date equals the field record's own document date, but the sentence ties it to the work
        field = P2_FIELD.replace("Document date: March 01, 2026", "Document date: February 26, 2026")
        self.assertEqual(len(contradicted(assemble_documents(packet_2(field=field, field_doc_date="2026-02-26")))), 1)

    def test_shared_claim_number_alone_is_not_an_assignment(self):
        field_line = "Repair work started on February 26, 2026 under assignment SYN-L5-002."
        email_line = "Regarding assignment SYN-L5-002, repair work started on February 28, 2026."
        field = header("FIELD SERVICES INSPECTION RECORD", "SYN-L5-002", "March 01, 2026") + field_line
        email = header("CORRESPONDENCE", "SYN-L5-002", "March 03, 2026") + email_line
        self.assert_not_merged(packet_2(field=field, field_line=field_line, email=email, email_line=email_line))

    def test_no_assignment_id_at_all(self):
        field = P2_FIELD.replace("Reference: field assignment SYN-L5-002-FS. ", "")
        email_line = "Our job log records the same activity (repair work started) on February 28, 2026."
        email = P2_EMAIL.replace(P2_EMAIL_LINE, email_line)
        self.assert_not_merged(packet_2(field=field, email=email, email_line=email_line))

    def test_different_assignments(self):
        email_line = P2_EMAIL_LINE.replace("SYN-L5-002-FS", "SYN-L5-002-RC")
        self.assert_not_merged(packet_2(email=P2_EMAIL.replace(P2_EMAIL_LINE, email_line), email_line=email_line))

    def test_start_and_completion_under_one_assignment_are_two_events(self):
        email_line = P2_EMAIL_LINE.replace("(repair work started)", "(repair work completed)")
        self.assert_not_merged(packet_2(email=P2_EMAIL.replace(P2_EMAIL_LINE, email_line), email_line=email_line))

    def test_two_different_completed_activities(self):
        field_line = "Field services register indicates: Emergency mitigation completed on February 26, 2026."
        email_line = P2_EMAIL_LINE.replace("(repair work started)", "(roof replacement completed)")
        self.assert_not_merged(packet_2(field=P2_FIELD.replace(P2_FIELD_LINE, field_line), field_line=field_line,
                                        email=P2_EMAIL.replace(P2_EMAIL_LINE, email_line), email_line=email_line))

    def test_date_from_the_document_header_only(self):
        # Level 6 Packet 10: the assignment is named but no activity date is written; a model that dated
        # the events with each document's date must not create a Level 5 style contradiction
        status_line = ("Assignment SYN-L6-010-FS concerns emergency mitigation completed for the reported fallen tree "
                       "on detached garage.")
        follow_line = "We are checking whether emergency mitigation completed took place under assignment SYN-L6-010-FS."
        status = (header("FIELD ASSIGNMENT STATUS", "SYN-L6-010", "April 06, 2026", "Homeowners", "Parker Lane")
                  + status_line + "\nDispatch was requested. No completion date is recorded in this status document.")
        follow = (header("FOLLOW-UP ON OPEN ASSIGNMENT", "SYN-L6-010", "April 08, 2026", "Homeowners", "Parker Lane")
                  + follow_line + "\nWe cannot verify completion from the available work log. "
                  "Please request confirmation if needed.")
        self.assert_not_merged({
            "art-status": (status, "2026-04-06", [account(status_line, "Emergency mitigation completed.", "2026-04-06")]),
            "art-follow": (follow, "2026-04-08", [account(follow_line, "Emergency mitigation completed.", "2026-04-08")]),
        })

    def test_activity_sentences_without_their_dates(self):
        # same assignment, step and activity, but neither sentence writes the date: the events only carry
        # each document's own date (March 01 / March 03), which says nothing about when the work started
        field_line, email_line = "Field services register indicates: Repair work started.", \
            "Regarding assignment SYN-L5-002-FS, our job log records the same activity (repair work started)."
        self.assert_not_merged(packet_2(field=P2_FIELD.replace(P2_FIELD_LINE, field_line), field_line=field_line,
                                        field_date="2026-03-01", email=P2_EMAIL.replace(P2_EMAIL_LINE, email_line),
                                        email_line=email_line, email_date="2026-03-03"))

    def test_same_day_or_far_apart_is_not_this_rule(self):
        far = P2_EMAIL_LINE.replace("February 28, 2026", "March 09, 2026")
        self.assert_not_merged(packet_2(email=P2_EMAIL.replace(P2_EMAIL_LINE, far), email_line=far,
                                        email_date="2026-03-09"))

    def test_a_third_account_makes_it_ambiguous(self):
        note_line = "Contractor note: under assignment SYN-L5-002-FS, repair work started on February 27, 2026."
        note = header("CONTRACTOR NOTE", "SYN-L5-002", "February 28, 2026") + note_line
        extra = {"art-note": (note, "2026-02-28", [account(note_line, "Repair work started.", "2026-02-27")])}
        self.assert_not_merged(packet_2(extra=extra), repairs=3)

    def test_two_assignment_ids_in_one_excerpt_are_ambiguous(self):
        email_line = P2_EMAIL_LINE.replace("assignment SYN-L5-002-FS,", "assignment SYN-L5-002-FS and work order "
                                                                         "SYN-L5-002-WO,")
        self.assert_not_merged(packet_2(email=P2_EMAIL.replace(P2_EMAIL_LINE, email_line), email_line=email_line))

    def test_document_fallback_needs_exactly_one_labelled_assignment(self):
        field = P2_FIELD + "\nSee also work order SYN-L5-002-WO."
        self.assert_not_merged(packet_2(field=field))

    def test_document_fallback_needs_the_id_next_to_the_activity(self):
        field = P2_FIELD.replace("\nReference: field assignment SYN-L5-002-FS. Scope relates",
                                 "\nScope relates") + "\nThe inspector filed it.\nReference: field assignment SYN-L5-002-FS."
        self.assert_not_merged(packet_2(field=field))

    def test_an_excerpt_found_twice_is_not_uniquely_grounded(self):
        control = P2_FIELD + "\nField services register indicates: Scope reviewed."  # a different extra line
        self.assertEqual(len(contradicted(assemble_documents(packet_2(field=control)))), 1)
        field = P2_FIELD + "\n" + P2_FIELD_LINE  # the same sentence twice: which copy is the account?
        assembled = assemble_documents(packet_2(field=field))
        self.assertEqual(contradicted(assembled), [])
        from timeline_pipeline.assembly.grounding import GroundingStatus
        self.assertEqual(assembled.report.grounding_count(GroundingStatus.AMBIGUOUS), 1)  # the reason: not unique


class AssignmentHelperTests(unittest.TestCase):
    def test_claim_ids_come_from_labelled_fields(self):
        from timeline_pipeline.assembly.conflicting import CLAIM_FIELD
        self.assertEqual(CLAIM_FIELD.findall("Claim reference: SYN-L5-002"), ["SYN-L5-002"])
        self.assertEqual(CLAIM_FIELD.findall("claim: SYN-L4-001 | record_date: 2026-01-17"), ["SYN-L4-001"])
        self.assertEqual(CLAIM_FIELD.findall("Reference: field assignment SYN-L5-002-FS."), [])

    def test_written_dates(self):
        from timeline_pipeline.assembly.conflicting import written_dates
        self.assertEqual(written_dates("on February\n17, 2026."), {date(2026, 2, 17)})
        self.assertEqual(written_dates("5 March 2026 and 2026-01-17"), {date(2026, 3, 5), date(2026, 1, 17)})
        self.assertEqual(written_dates("on February 30, 2026"), set())

    def test_step_and_activity(self):
        from timeline_pipeline.assembly.conflicting import step_and_activity
        self.assertEqual(step_and_activity(P2_FIELD_LINE), ("start", frozenset({"repair", "work"})))
        self.assertEqual(step_and_activity(P2_EMAIL_LINE), ("start", frozenset({"repair", "work"})))
        self.assertIsNone(step_and_activity("Repair started and was completed on May 2, 2026."))
        self.assertIsNone(step_and_activity("Materials were ordered on May 2, 2026."))


if __name__ == "__main__":
    unittest.main()
