# Assigned work that a follow-up doubts and no document confirms (assembly/unconfirmed.py, issue #8).
# The documents are the real AO Level 6 Packet 10 and Packet 8 text, character for character as ingestion
# reads them; the extracted events are built by hand. No model output was replayed.

import unittest

from test_auto_links_and_folding import CASE_ID, STAMP, explicit, undated
from test_conflicting import header

from timeline_pipeline.assembly import assemble_timeline
from timeline_pipeline.assembly.unconfirmed import check_unconfirmed_assignments
from timeline_pipeline.extraction import ArtifactExtractionResult, ExtractionReport, ExtractionRun
from timeline_pipeline.schema import Artifact, ArtifactExtraction, Case, PageRange


def p10(title, document_date, body):
    return header(title, "SYN-L6-010", document_date, "Homeowners", "Parker Lane") + body


ASSIGNED = "Assignment SYN-L6-010-FS concerns emergency mitigation completed for the reported fallen tree on detached garage."
NO_DATE = "Dispatch was requested. No completion date is recorded in this status document."
CHECKING = "We are checking whether emergency mitigation completed took place under assignment SYN-L6-010-FS."
CANNOT_VERIFY = "We cannot verify completion from the available work log."
FIELD = p10("FIELD ASSIGNMENT STATUS", "April 06, 2026", ASSIGNED + "\n" + NO_DATE)
FOLLOW_UP = p10("FOLLOW-UP ON OPEN ASSIGNMENT", "April 08, 2026",
                CHECKING + "\n" + CANNOT_VERIFY + " Please request confirmation if needed.")
NOTICE = p10("FIRST NOTICE OF LOSS", "March 30, 2026",
             "Parker Lane reported a fallen tree on detached garage at the insured location or insured vehicle on "
             "March 29, 2026.\nInitial account recorded for claim intake. Reported damage and coverage remain subject "
             "to investigation.")
ESTIMATE = p10("REPAIR ESTIMATE SUMMARY", "April 05, 2026",
               "Estimate prepared April 04, 2026 for damage associated with the fallen tree on detached garage.\n"
               "Estimated scope: assessment, material replacement and labor. Estimate number SYN-L6-010-EST.\n"
               "This estimate is not a confirmation that all proposed repairs have occurred.")
PAYMENT = p10("CLAIM PAYMENT ADVICE", "April 12, 2026",
              "Initial payment issued on April 11, 2026.\nPayment reference: SYN-L6-010-PAY. Amount: $6,884.00.\n"
              "Payment issuance does not establish the completion date of any separate repair or mitigation activity.")
WORK_ORDER = p10("VENDOR WORK ORDER", "April 08, 2026",
                 "Approval recorded on April 06, 2026 for assignment SYN-L6-010-WO.\n"
                 "Materials were ordered following approval. This record is not evidence of completed work.")


def p8(title, document_date, body):
    return header(title, "SYN-L6-008", document_date, "Homeowners", "Casey Monroe") + body


P8_FIELD = p8("FIELD ASSIGNMENT STATUS", "March 27, 2026",
              "Assignment SYN-L6-008-FS concerns emergency mitigation completed for the reported garage smoke loss.\n"
              + NO_DATE)
P8_FOLLOW_UP = p8("FOLLOW-UP ON OPEN ASSIGNMENT", "March 29, 2026",
                  "We are checking whether emergency mitigation completed took place under assignment SYN-L6-008-FS.\n"
                  + CANNOT_VERIFY + " Please request confirmation if needed.")
P8_DESK_REVIEW = p8("DESK REVIEW MEMORANDUM", "March 28, 2026",
                    "\nEstimate SYN-L6-008-EST reviewed for scope and pricing.\n"
                    "Prior records were checked; the disputed or unconfirmed field activity remains unresolved.")


def packet(field=FIELD, follow_up=FOLLOW_UP, events=False, extra=None):
    documents = {
        "art-01": (NOTICE, "2026-03-30", []),
        "art-02": (field, "2026-04-06", [undated(ASSIGNED, "Emergency mitigation assigned.", "repair")] if events else []),
        "art-03": (follow_up, "2026-04-08",
                   [undated(CHECKING, "Mitigation completion not verified.", "repair")] if events else []),
    }
    documents.update(extra or {})
    return documents


def case_and_run(documents, images=()):
    artifacts, extractions = [], {}
    report = ExtractionReport(case_id=CASE_ID, model="test/model", prompt_version="extract_v3")
    for artifact_id, (text, artifact_date, events) in documents.items():
        artifacts.append(Artifact(artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=text,
                                  pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),)))
        extractions[artifact_id] = ArtifactExtraction(artifact_date=artifact_date, events=events)
        report.add(ArtifactExtractionResult(artifact_id=artifact_id, filename=f"{artifact_id}.txt",
                                            status="extracted", events=len(events)))
    for artifact_id in images:  # a photo sheet nobody OCR'd: no text at all
        artifacts.append(Artifact(artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.jpg", text="",
                                  pages=(PageRange(page_number=1, char_start=0, char_end=0),), needs_ocr=True))
        report.add(ArtifactExtractionResult(artifact_id=artifact_id, filename=f"{artifact_id}.jpg", status="skipped"))
    return Case(case_id=CASE_ID, artifacts=tuple(artifacts)), ExtractionRun(report=report, extractions=extractions)


def assemble(documents, images=(), on=True):
    case, run = case_and_run(documents, images)
    return assemble_timeline(case, run, STAMP, auto_links=True, fold_undated_events=True, merge_restated_events=True,
                             set_aside_repeated_boilerplate=True, flag_contradictions=True, check_unconfirmed=on)


def findings(documents, images=()):
    return assemble(documents, images).report.unconfirmed_assignments


def extra(text, artifact_id="art-09"):
    return {artifact_id: (p10("FIELD SERVICES NOTE", "April 10, 2026", text), "2026-04-10", [])}


class RealPacketTests(unittest.TestCase):
    def test_packet_10_is_one_finding(self):
        assembled = assemble(packet())
        (finding,) = assembled.report.unconfirmed_assignments
        self.assertEqual(assembled.report.confirmed_assignments, [])
        self.assertEqual(finding.assignment_id, "SYN-L6-010-FS")
        self.assertEqual(finding.step, "completion")
        self.assertEqual(finding.activity, ["emergency", "mitigation"])
        self.assertEqual(finding.artifact_ids, ["art-02", "art-03"])
        self.assertEqual([p.excerpt for p in finding.assignment], [ASSIGNED])
        self.assertEqual([p.excerpt for p in finding.follow_up], [CHECKING])
        self.assertEqual([p.excerpt for p in finding.doubt], [CHECKING, CANNOT_VERIFY])
        self.assertEqual(finding.unread_artifact_ids, [])

    def test_excerpts_are_verbatim_at_their_offsets(self):
        (finding,) = findings(packet())
        texts = {"art-02": FIELD, "art-03": FOLLOW_UP}
        for found in finding.assignment + finding.follow_up + finding.doubt:
            self.assertEqual(texts[found.artifact_id][found.char_start:found.char_end], found.excerpt)
        self.assertEqual(finding.assignment[0].char_start, FIELD.index(ASSIGNED))

    def test_reported_when_extraction_found_no_event(self):
        assembled = assemble(packet())
        self.assertEqual(assembled.timeline.events, [])
        (finding,) = assembled.report.unconfirmed_assignments
        self.assertEqual(finding.assignment[0].candidate_indexes, [])

    def test_candidate_indexes_point_at_the_related_extractions(self):
        case, run = case_and_run(packet(events=True))
        assembled = assemble(packet(events=True))
        (finding,) = assembled.report.unconfirmed_assignments
        from timeline_pipeline.assembly.timeline import run_assembly
        candidates = run_assembly(case, run).merge_result.candidates
        (index,) = finding.assignment[0].candidate_indexes
        self.assertEqual((candidates[index].artifact_id, candidates[index].event.excerpt), ("art-02", ASSIGNED))
        (index,) = finding.follow_up[0].candidate_indexes
        self.assertEqual((candidates[index].artifact_id, candidates[index].event.excerpt), ("art-03", CHECKING))

    def test_timeline_is_unchanged(self):
        documents = packet(events=True, extra={"art-06": (ESTIMATE, "2026-04-05", [
            explicit("Estimate prepared April 04, 2026", "Repair estimate prepared.", "estimate", "2026-04-04")])})
        on, off = assemble(documents), assemble(documents, on=False)
        self.assertEqual(len(on.report.unconfirmed_assignments), 1)
        self.assertEqual(off.report.unconfirmed_assignments, [])
        self.assertEqual([e.model_dump() for e in on.timeline.events], [e.model_dump() for e in off.timeline.events])
        self.assertEqual(on.report.model_dump(exclude={"unconfirmed_assignments", "confirmed_assignments"}),
                         off.report.model_dump(exclude={"unconfirmed_assignments", "confirmed_assignments"}))

    def test_off_by_default(self):
        case, run = case_and_run(packet())
        self.assertEqual(assemble_timeline(case, run, STAMP).report.unconfirmed_assignments, [])

    def test_packet_8_lists_the_unread_photo_and_ignores_the_desk_review(self):
        documents = {"art-02": (P8_FIELD, "2026-03-27", []), "art-03": (P8_FOLLOW_UP, "2026-03-29", []),
                     "art-10": (P8_DESK_REVIEW, "2026-03-28", [])}
        (finding,) = findings(documents, images=["art-09"])
        self.assertEqual(finding.assignment_id, "SYN-L6-008-FS")
        self.assertEqual(finding.artifact_ids, ["art-02", "art-03"])
        self.assertEqual(finding.unread_artifact_ids, ["art-09"])
        self.assertIn("readable text", assemble(documents).report.unconfirmed_assignments_note)


class ConfirmationTests(unittest.TestCase):
    def confirmed_by(self, text):
        assembled = assemble(packet(extra=extra(text)))
        self.assertEqual(assembled.report.unconfirmed_assignments, [])
        (check,) = assembled.report.confirmed_assignments
        return check

    def test_dated_confirmation(self):
        line = "Emergency mitigation was completed on April 07, 2026 under assignment SYN-L6-010-FS."
        check = self.confirmed_by(line)
        (confirmation,) = check.confirmations
        self.assertEqual((confirmation.artifact_id, confirmation.excerpt), ("art-09", line))

    def test_undated_confirmation(self):
        check = self.confirmed_by("Emergency mitigation was completed under assignment SYN-L6-010-FS.")
        self.assertEqual(check.confirmations[0].artifact_id, "art-09")
        self.assertEqual(check.artifact_ids, ["art-02", "art-03"])

    def test_confirmation_in_the_assignment_document_itself(self):
        field = FIELD + "\nThe vendor reports emergency mitigation finished under assignment SYN-L6-010-FS."
        self.assertEqual(findings(packet(field=field)), [])

    def test_completed_work_with_an_unknown_date_is_not_a_finding(self):
        follow_up = p10("FOLLOW-UP ON OPEN ASSIGNMENT", "April 08, 2026",
                        "Emergency mitigation was completed under assignment SYN-L6-010-FS.\n"
                        "The date of the work is not recorded in the work log.")
        assembled = assemble(packet(follow_up=follow_up))
        self.assertEqual(assembled.report.unconfirmed_assignments, [])
        self.assertEqual(assembled.report.confirmed_assignments, [])

    def test_completed_work_without_an_assignment_is_not_a_finding(self):
        # Level 6 Dev Case 1: "Repairs to the car were completed." is keyed undated, not a gap
        follow_up = p10("FOLLOW-UP ON OPEN ASSIGNMENT", "April 08, 2026", "Repairs to the car were completed.")
        self.assertEqual(findings(packet(follow_up=follow_up)), [])

    def test_confirmations_of_something_else_dont_count(self):
        for line in ("Emergency mitigation was completed under assignment SYN-L6-010-WO.",
                     "Emergency mitigation started under assignment SYN-L6-010-FS.",
                     "Roof repair was completed under assignment SYN-L6-010-FS."):
            with self.subTest(line=line):
                assembled = assemble(packet(extra=extra(line)))
                self.assertEqual(len(assembled.report.unconfirmed_assignments), 1)
                self.assertEqual(assembled.report.confirmed_assignments, [])

    def test_questions_negations_and_plans_dont_confirm(self):
        for line in ("Was emergency mitigation completed under assignment SYN-L6-010-FS?",
                     "Emergency mitigation was not completed under assignment SYN-L6-010-FS.",
                     "Emergency mitigation is scheduled to be completed under assignment SYN-L6-010-FS."):
            with self.subTest(line=line):
                (finding,) = findings(packet(extra=extra(line)))
                self.assertEqual(finding.confirmations, [])

    def test_disclaimers_dont_confirm_or_doubt(self):
        disclaimers = {"art-06": (ESTIMATE, "2026-04-05", []), "art-07": (PAYMENT, "2026-04-12", []),
                       "art-08": (WORK_ORDER, "2026-04-08", [])}
        (finding,) = findings(packet(extra=disclaimers))
        self.assertEqual(finding.confirmations, [])
        self.assertEqual(finding.artifact_ids, ["art-02", "art-03"])
        follow_up = p10("FOLLOW-UP ON OPEN ASSIGNMENT", "April 08, 2026", "")
        self.assertEqual(findings(packet(follow_up=follow_up, extra=disclaimers)), [])


class NoFindingTests(unittest.TestCase):
    def test_missing_date_without_doubt(self):
        # both documents say no date is recorded; neither doubts the work happened
        follow_up = p10("FOLLOW-UP ON OPEN ASSIGNMENT", "April 08, 2026", ASSIGNED + "\n" + NO_DATE)
        self.assertEqual(findings(packet(follow_up=follow_up)), [])

    def test_assignment_alone(self):
        self.assertEqual(findings({"art-02": (FIELD, "2026-04-06", [])}), [])

    def test_follow_up_alone(self):
        self.assertEqual(findings({"art-03": (FOLLOW_UP, "2026-04-08", [])}), [])

    def test_both_in_one_document(self):
        self.assertEqual(findings({"art-02": (FIELD + "\n" + CHECKING + "\n" + CANNOT_VERIFY, "2026-04-06", [])}), [])

    def test_mismatches(self):
        for old, new in (("SYN-L6-010-FS", "SYN-L6-011-FS"),
                         ("emergency mitigation completed", "emergency mitigation started"),
                         ("emergency mitigation completed", "roof repair completed")):
            with self.subTest(new=new):
                self.assertEqual(findings(packet(follow_up=FOLLOW_UP.replace(old, new))), [])

    def test_doubt_about_another_assignment(self):
        follow_up = p10("FOLLOW-UP ON OPEN ASSIGNMENT", "April 08, 2026",
                        "Emergency mitigation completed under assignment SYN-L6-010-FS is pending.\n"
                        "We cannot verify the work under assignment SYN-L6-010-WO.")
        self.assertEqual(findings(packet(follow_up=follow_up)), [])
        follow_up = follow_up.replace("SYN-L6-010-WO", "SYN-L6-010-FS")
        self.assertEqual(len(findings(packet(follow_up=follow_up))), 1)

    def test_claim_reference_is_not_an_assignment(self):
        text = "We are checking whether emergency mitigation completed took place under claim SYN-L6-010."
        follow_up = FOLLOW_UP.replace(CHECKING, text)
        self.assertEqual(findings(packet(follow_up=follow_up)), [])

    def test_checks_text_without_any_candidates(self):
        case, _ = case_and_run(packet())
        found, confirmed = check_unconfirmed_assignments(case)
        self.assertEqual((len(found), confirmed), (1, []))


if __name__ == "__main__":
    unittest.main()
