# Developer-made Level 5 (conflicting) and Level 6 (incomplete) test cases, SG-9.
#
#   uv run python data/generated/build_level5_6.py
#
# AO hasn't sent Levels 5-6 yet, so these few cases let us measure contradiction and gap
# handling now. They are NOT AO data: every answer key says so in `origin`, and the data team
# should review them. Each case lists its seeded traps in data/generated/TRAPS.md.
#
# Writes data/v1/level_5_dev/<case>/ and data/v1/level_6_dev/<case>/ (documents + ground_truth.json),
# with the same stable ids as AO imports (stable_case_id(batch_key, case_key) and
# stable_artifact_id(case_id, file name)). The script checks that every answer-key excerpt is
# in its document word for word, that every answer key validates, and that every case ingests.

import json
import shutil
from pathlib import Path

from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.schema import GroundTruth, stable_artifact_id, stable_case_id

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "data" / "v1"
ORIGIN = "generated: data/generated/build_level5_6.py (developer-made, not AO data)"

# Each case: documents {file name: text}, artifact dates {file name: ISO date or None}, events
# [type, date or None, precision, basis, summary, [(file, excerpt), ...], amounts, flags, conflicts, date_text]
CASES = {
    # ---------------- Level 5: conflicting ----------------
    ("level_5_dev", "Level 5 Dev Case 1"): {
        "level": 5, "line_of_business": "Personal Auto", "claim_id": "DEV-L5-001",
        "traps": ["loss date: FNOL says September 8, police report says September 7",
                  "estimate amount: estimate says $2,400.00, adjuster log says $2,650.00",
                  "the tow is restated in two documents (a duplicate, not a conflict)"],
        "documents": {
            "01_FNOL.txt": (
                "FIRST NOTICE OF LOSS\nClaim: DEV-L5-001 | Reported: September 9, 2026\n\n"
                "The insured reports that the vehicle was rear-ended on September 8, 2026 while stopped at a light.\n"
                "The vehicle was towed by Northside Towing on September 8, 2026.\n"),
            "02_Police_Report.txt": (
                "POLICE REPORT NARRATIVE\nReport date: September 10, 2026\n\n"
                "Collision occurred on September 7, 2026 at Grand River Ave and Abbot Rd. Vehicle 2 struck Vehicle 1 "
                "from behind.\nNorthside Towing removed Vehicle 1 from the scene.\n"),
            "03_Repair_Estimate.txt": (
                "REPAIR ESTIMATE\nShop: East Lansing Body Works | Estimate date: September 12, 2026\n\n"
                "Estimate written on September 12, 2026 for rear bumper and trunk lid repair. Total: $2,400.00\n"),
            "04_Adjuster_Log.csv": (
                "Date,Entry\n"
                '2026-09-13,"Reviewed the shop estimate of $2,650.00 dated September 12 2026."\n'
                '2026-09-15,"Payment of $2,150.00 issued to East Lansing Body Works after the $500.00 deductible."\n'),
        },
        "artifact_dates": {"01_FNOL.txt": "2026-09-09", "02_Police_Report.txt": "2026-09-10",
                           "03_Repair_Estimate.txt": "2026-09-12", "04_Adjuster_Log.csv": None},
        "events": [
            ["contact", "2026-09-09", "day", "explicit", "Insured reported the claim",
             [("01_FNOL.txt", "Claim: DEV-L5-001 | Reported: September 9, 2026")], [], [], [], "Reported: September 9, 2026"],
            ["loss", "2026-09-08", "day", "explicit", "Insured vehicle was rear-ended while stopped",
             [("01_FNOL.txt", "The insured reports that the vehicle was rear-ended on September 8, 2026 while stopped at a light."),
              ("02_Police_Report.txt", "Collision occurred on September 7, 2026 at Grand River Ave and Abbot Rd.")],
             [], ["contradiction"],
             [{"attribute": "event_date", "values": ["2026-09-07", "2026-09-08"], "artifact_ids": ["02_Police_Report.txt", "01_FNOL.txt"]}],
             "September 8, 2026"],
            ["other", "2026-09-08", "day", "explicit", "Vehicle was towed by Northside Towing",
             [("01_FNOL.txt", "The vehicle was towed by Northside Towing on September 8, 2026."),
              ("02_Police_Report.txt", "Northside Towing removed Vehicle 1 from the scene.")], [], [], [], "September 8, 2026"],
            ["estimate", "2026-09-12", "day", "explicit", "Repair estimate written by East Lansing Body Works",
             [("03_Repair_Estimate.txt", "Estimate written on September 12, 2026 for rear bumper and trunk lid repair. Total: $2,400.00"),
              ("04_Adjuster_Log.csv", "Reviewed the shop estimate of $2,650.00 dated September 12 2026.")],
             ["$2,400.00"], ["contradiction"],
             [{"attribute": "amounts", "values": ["$2,400.00", "$2,650.00"], "artifact_ids": ["03_Repair_Estimate.txt", "04_Adjuster_Log.csv"]}],
             "September 12, 2026"],
            ["payment", "2026-09-15", "day", "explicit", "Payment issued to the body shop after the deductible",
             [("04_Adjuster_Log.csv", "Payment of $2,150.00 issued to East Lansing Body Works after the $500.00 deductible.")],
             ["$2,150.00", "$500.00"], [], [], "2026-09-15"],
        ],
    },
    ("level_5_dev", "Level 5 Dev Case 2"): {
        "level": 5, "line_of_business": "Homeowners", "claim_id": "DEV-L5-002",
        "traps": ["inspection date: adjuster notes say October 14, the insured's email says October 16",
                  "irrelevant detail: a neighbour's unrelated fence repair in the email"],
        "documents": {
            "01_Claim_Report.txt": (
                "PROPERTY CLAIM REPORT\nClaim: DEV-L5-002 | Report date: October 6, 2026\n\n"
                "A pipe burst in the upstairs bathroom on October 5, 2026 and water damaged the kitchen ceiling.\n"),
            "02_Adjuster_Notes.txt": (
                "ADJUSTER FIELD NOTES\nWritten: October 14, 2026\n\n"
                "Inspected the kitchen ceiling and upstairs bathroom on October 14, 2026. Moisture readings high.\n"),
            "03_Insured_Email.txt": (
                "From: Dana Park\nSent: October 18, 2026\n\n"
                "The adjuster came out to inspect the damage on October 16, 2026.\n"
                "Unrelated, but my neighbour finally fixed his fence on October 12, 2026.\n"),
            "04_Mitigation_Invoice.txt": (
                "DRY-OUT SERVICES INVOICE\nInvoice date: October 9, 2026\n\n"
                "Water extraction and drying completed on October 8, 2026. Amount due: $1,180.00\n"),
        },
        "artifact_dates": {"01_Claim_Report.txt": "2026-10-06", "02_Adjuster_Notes.txt": "2026-10-14",
                           "03_Insured_Email.txt": "2026-10-18", "04_Mitigation_Invoice.txt": "2026-10-09"},
        "events": [
            ["contact", "2026-10-06", "day", "explicit", "Claim reported", [("01_Claim_Report.txt", "Claim: DEV-L5-002 | Report date: October 6, 2026")], [], [], [], "October 6, 2026"],
            ["loss", "2026-10-05", "day", "explicit", "Pipe burst and water damaged the kitchen ceiling",
             [("01_Claim_Report.txt", "A pipe burst in the upstairs bathroom on October 5, 2026 and water damaged the kitchen ceiling.")], [], [], [], "October 5, 2026"],
            ["repair", "2026-10-08", "day", "explicit", "Water extraction and drying completed",
             [("04_Mitigation_Invoice.txt", "Water extraction and drying completed on October 8, 2026. Amount due: $1,180.00")], ["$1,180.00"], [], [], "October 8, 2026"],
            ["inspection", "2026-10-14", "day", "explicit", "Adjuster inspected the kitchen ceiling and bathroom",
             [("02_Adjuster_Notes.txt", "Inspected the kitchen ceiling and upstairs bathroom on October 14, 2026. Moisture readings high."),
              ("03_Insured_Email.txt", "The adjuster came out to inspect the damage on October 16, 2026.")], [], ["contradiction"],
             [{"attribute": "event_date", "values": ["2026-10-14", "2026-10-16"], "artifact_ids": ["02_Adjuster_Notes.txt", "03_Insured_Email.txt"]}],
             "October 14, 2026"],
        ],
    },
    ("level_5_dev", "Level 5 Dev Case 3"): {
        "level": 5, "line_of_business": "Commercial Property / TPP", "claim_id": "DEV-L5-003",
        "traps": ["payment amount: payment letter says $9,800.00, ledger says $8,900.00 (transposed digits)",
                  "relative date: 'two days after the storm'"],
        "documents": {
            "01_Loss_Notice.txt": (
                "COMMERCIAL LOSS NOTICE\nClaim: DEV-L5-003 | Notice date: November 3, 2026\n\n"
                "Hail storm damaged the warehouse roof on November 2, 2026.\n"),
            "02_Contractor_Status.txt": (
                "CONTRACTOR STATUS\nWritten: November 6, 2026\n\n"
                "Temporary roof tarping was installed two days after the storm.\n"),
            "03_Payment_Letter.txt": (
                "PAYMENT LETTER\nDate: November 20, 2026\n\n"
                "A payment of $9,800.00 was issued on November 20, 2026 for roof repairs.\n"),
            "04_Ledger.csv": ('Date,Entry\n2026-11-20,"Roof repair payment issued: $8,900.00"\n'),
        },
        "artifact_dates": {"01_Loss_Notice.txt": "2026-11-03", "02_Contractor_Status.txt": "2026-11-06",
                           "03_Payment_Letter.txt": "2026-11-20", "04_Ledger.csv": None},
        "events": [
            ["contact", "2026-11-03", "day", "explicit", "Loss notice filed", [("01_Loss_Notice.txt", "Claim: DEV-L5-003 | Notice date: November 3, 2026")], [], [], [], "November 3, 2026"],
            ["loss", "2026-11-02", "day", "explicit", "Hail storm damaged the warehouse roof", [("01_Loss_Notice.txt", "Hail storm damaged the warehouse roof on November 2, 2026.")], [], [], [], "November 2, 2026"],
            ["repair", "2026-11-04", "day", "cross_artifact", "Temporary roof tarping installed",
             [("02_Contractor_Status.txt", "Temporary roof tarping was installed two days after the storm.")], [], [], [], "two days after the storm"],
            ["payment", "2026-11-20", "day", "explicit", "Roof repair payment issued",
             [("03_Payment_Letter.txt", "A payment of $9,800.00 was issued on November 20, 2026 for roof repairs."),
              ("04_Ledger.csv", "Roof repair payment issued: $8,900.00")], ["$9,800.00"], ["contradiction"],
             [{"attribute": "amounts", "values": ["$8,900.00", "$9,800.00"], "artifact_ids": ["04_Ledger.csv", "03_Payment_Letter.txt"]}],
             "November 20, 2026"],
        ],
    },
    # ---------------- Level 6: incomplete ----------------
    ("level_6_dev", "Level 6 Dev Case 1"): {
        "level": 6, "line_of_business": "Personal Auto", "claim_id": "DEV-L6-001",
        "traps": ["payment with no estimate anywhere in the case (gap)",
                  "repair completion with no date at all (undated)",
                  "a referenced inspection report that is not in the packet (missing document)"],
        "documents": {
            "01_FNOL.txt": (
                "FIRST NOTICE OF LOSS\nClaim: DEV-L6-001 | Reported: August 3, 2026\n\n"
                "The insured's car was hit in a parking lot on August 2, 2026.\n"),
            "02_Adjuster_Note.txt": (
                "ADJUSTER NOTE\nWritten: August 20, 2026\n\n"
                "Repairs to the car were completed.\nSee the attached inspection report for the damage photos.\n"),
            "03_Payment_Record.csv": ('Date,Entry\n2026-08-21,"Payment of $1,750.00 issued to the insured."\n'),
        },
        "artifact_dates": {"01_FNOL.txt": "2026-08-03", "02_Adjuster_Note.txt": "2026-08-20", "03_Payment_Record.csv": None},
        "events": [
            ["contact", "2026-08-03", "day", "explicit", "Claim reported", [("01_FNOL.txt", "Claim: DEV-L6-001 | Reported: August 3, 2026")], [], [], [], "August 3, 2026"],
            ["loss", "2026-08-02", "day", "explicit", "Car hit in a parking lot", [("01_FNOL.txt", "The insured's car was hit in a parking lot on August 2, 2026.")], [], [], [], "August 2, 2026"],
            ["repair", None, "unknown", "unknown", "Repairs to the car completed",
             [("02_Adjuster_Note.txt", "Repairs to the car were completed.")], [], ["undated"], [], None],
            ["payment", "2026-08-21", "day", "explicit", "Payment issued to the insured",
             [("03_Payment_Record.csv", "Payment of $1,750.00 issued to the insured.")], ["$1,750.00"], ["gap"], [], "2026-08-21"],
        ],
    },
    ("level_6_dev", "Level 6 Dev Case 2"): {
        "level": 6, "line_of_business": "Homeowners", "claim_id": "DEV-L6-002",
        "traps": ["a payment with no estimate (gap)", "month-only date: 'in March 2026' (month precision)",
                  "letter with no date of its own (missing artifact date)"],
        "documents": {
            "01_Claim_Letter.txt": (
                "Dear claims team,\n\nOur basement flooded in March 2026 after heavy rain. We reported it by phone on "
                "April 2, 2026.\n"),
            "02_Payment_Advice.txt": ("PAYMENT ADVICE\nDate: April 30, 2026\n\nPayment of $3,200.00 issued on April 30, 2026 for flood cleanup.\n"),
        },
        "artifact_dates": {"01_Claim_Letter.txt": None, "02_Payment_Advice.txt": "2026-04-30"},
        "events": [
            ["loss", "2026-03-01", "month", "explicit", "Basement flooded after heavy rain",
             [("01_Claim_Letter.txt", "Our basement flooded in March 2026 after heavy rain.")], [], ["missing_artifact_date"], [], "March 2026"],
            ["contact", "2026-04-02", "day", "explicit", "Flood reported by phone",
             [("01_Claim_Letter.txt", "We reported it by phone on April 2, 2026.")], [], ["missing_artifact_date"], [], "April 2, 2026"],
            ["payment", "2026-04-30", "day", "explicit", "Payment issued for flood cleanup",
             [("02_Payment_Advice.txt", "Payment of $3,200.00 issued on April 30, 2026 for flood cleanup.")], ["$3,200.00"], ["gap"], [], "April 30, 2026"],
        ],
    },
    ("level_6_dev", "Level 6 Dev Case 3"): {
        "level": 6, "line_of_business": "Commercial Auto", "claim_id": "DEV-L6-003",
        "traps": ["relative date with a missing anchor: 'three days after the inspection' but no inspection is recorded",
                  "an estimate exists, so the payment is not a gap"],
        "documents": {
            "01_Incident_Report.txt": (
                "FLEET INCIDENT REPORT\nClaim: DEV-L6-003 | Report date: June 11, 2026\n\n"
                "Delivery van 14 sideswiped a guard rail on June 10, 2026.\n"),
            "02_Shop_Estimate.txt": ("SHOP ESTIMATE\nDate: June 15, 2026\n\nEstimate prepared on June 15, 2026: $4,050.00 for the right side panels.\n"),
            "03_Repair_Note.txt": ("REPAIR NOTE\n\nRepairs started three days after the inspection.\n"),
            "04_Payment.csv": ('Date,Entry\n2026-06-30,"Payment of $4,050.00 issued to Fleet Body Shop."\n'),
        },
        "artifact_dates": {"01_Incident_Report.txt": "2026-06-11", "02_Shop_Estimate.txt": "2026-06-15",
                           "03_Repair_Note.txt": None, "04_Payment.csv": None},
        "events": [
            ["contact", "2026-06-11", "day", "explicit", "Incident reported", [("01_Incident_Report.txt", "Claim: DEV-L6-003 | Report date: June 11, 2026")], [], [], [], "June 11, 2026"],
            ["loss", "2026-06-10", "day", "explicit", "Delivery van sideswiped a guard rail", [("01_Incident_Report.txt", "Delivery van 14 sideswiped a guard rail on June 10, 2026.")], [], [], [], "June 10, 2026"],
            ["estimate", "2026-06-15", "day", "explicit", "Shop estimate prepared", [("02_Shop_Estimate.txt", "Estimate prepared on June 15, 2026: $4,050.00 for the right side panels.")], ["$4,050.00"], [], [], "June 15, 2026"],
            ["repair", None, "unknown", "relative", "Repairs started, dated only relative to an inspection that isn't recorded",
             [("03_Repair_Note.txt", "Repairs started three days after the inspection.")], [], ["undated", "missing_artifact_date"], [], "three days after the inspection"],
            ["payment", "2026-06-30", "day", "explicit", "Payment issued to the body shop", [("04_Payment.csv", "Payment of $4,050.00 issued to Fleet Body Shop.")], ["$4,050.00"], [], [], "2026-06-30"],
        ],
    },
}


def build_case(batch_key: str, case_key: str, spec: dict) -> GroundTruth:
    folder = OUT / batch_key / case_key
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for name, text in spec["documents"].items():
        (folder / name).write_bytes(text.encode("utf-8"))  # bytes: no newline translation, offsets stay exact

    case_id = stable_case_id(batch_key, case_key)
    ids = {name: stable_artifact_id(case_id, name) for name in spec["documents"]}
    events = []
    for n, (etype, edate, precision, basis, summary, cites, amounts, flags, conflicts, date_text) in enumerate(spec["events"], 1):
        for name, excerpt in cites:
            assert excerpt in spec["documents"][name], f"{case_key}: excerpt not in {name}: {excerpt!r}"
        events.append({
            "event_id": f"{spec['claim_id'].lower()}-{n:02d}", "event_date": edate, "date_precision": precision,
            "date_basis": basis, "date_text": date_text, "event_type": etype, "summary": summary,
            "source": ids[cites[0][0]], "artifact_date": spec["artifact_dates"][cites[0][0]],
            "source_excerpt": cites[0][1],
            "evidence": [{"artifact_id": ids[name], "artifact_date": spec["artifact_dates"][name], "excerpt": excerpt}
                         for name, excerpt in cites],
            "amounts": amounts, "flags": flags,
            "conflicts": [{**c, "artifact_ids": [ids[name] for name in c["artifact_ids"]]} for c in conflicts],
        })
    truth = GroundTruth(case_id=case_id, level=spec["level"], line_of_business=spec["line_of_business"],
                        claim_id=spec["claim_id"], origin=ORIGIN, events=events)
    (folder / "ground_truth.json").write_text(truth.model_dump_json(indent=2), encoding="utf-8")

    case, report = ingest_case(folder, batch_key=batch_key, case_key=case_key, has_header=True,
                               exclude={"ground_truth.json"})
    assert not report.failed, report.failed
    assert {a.artifact_id for a in case.artifacts} == set(ids.values()), "artifact ids differ from the answer key"
    # excerpts must be in the text the pipeline reads (a CSV row becomes "Date: … | Entry: …"),
    # not just in the raw file
    loaded = {a.artifact_id: a.text for a in case.artifacts}
    for event in truth.events:
        for evidence in event.evidence:
            assert evidence.excerpt in loaded[evidence.artifact_id], \
                f"{case_key}: excerpt not in the ingested text: {evidence.excerpt!r}"
    return truth


def traps_markdown() -> str:
    lines = ["# Developer-made Level 5 and 6 test cases", "",
             "Made by `build_level5_6.py` so contradiction and gap handling can be measured before AO sends "
             "Levels 5-6. **Not AO data**: every answer key's `origin` says so. Data team: please review.", ""]
    for (batch_key, case_key), spec in CASES.items():
        lines += [f"## {case_key} (`data/v1/{batch_key}`, {spec['line_of_business']})", ""]
        lines += [f"- {trap}" for trap in spec["traps"]] + [""]
    return "\n".join(lines)


def main() -> None:
    for (batch_key, case_key), spec in CASES.items():
        truth = build_case(batch_key, case_key, spec)
        print(f"{batch_key}/{case_key}: {len(spec['documents'])} documents, {len(truth.events)} answer-key events")
    (Path(__file__).parent / "TRAPS.md").write_text(traps_markdown(), encoding="utf-8")


if __name__ == "__main__":
    main()
