"""Demo backend for running a design WITHOUT the project folder.

It copies the calls the real ``backend.client.ApiClient`` makes (same names,
arguments and return shapes), so the designs work unchanged. Cases are saved
in ``demo_cases.json`` next to this file and start with sample data: the two
mock timelines from ``frontend/timelines.json`` and one made-up case that
shows every warning state. Nothing calls a model: "Generate timeline" just
re-uses the saved events of the included sources.

Inside the real project this file is ignored (core.py imports the real
backend first).
"""
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

STORE = Path(os.getenv("DEMO_STORE", Path(__file__).with_name("demo_cases.json")))



# fmt: off
SAMPLE_CASES = {'case-demo-tl-auto-0017': {'title': 'Auto Claim — SYN-AUTO-2026-0017', 'created_at': '2026-09-24T12:00:00+00:00', 'record': {'case': {'case_id': 'case-demo-tl-auto-0017', 'artifacts': [{'artifact_id': 'art-0017-0', 'filename': '02_Police_Report_Narrative.txt', 'source_key': '02_Police_Report_Narrative.txt', 'text': 'LANSING POLICE DEPARTMENT - SYNTHETIC TRAINING EXTRACT\nReport: LPD-26-091874 | Claim: SYN-AUTO-2026-0017\nIncident Date: September 8, 2026, 7:42 AM — rear-end collision, Cedar Street and West Avenue, Lansing MI. Capital City Towing removed the Honda CR-V at 8:35 AM.'}, {'artifact_id': 'art-0017-1', 'filename': '03_Adjuster_Activity_Log.csv', 'source_key': '03_Adjuster_Activity_Log.csv', 'text': 'Adjuster A. Rivera activity log, Sep 8–24 2026: initial contact, Sep 10 inspection, $6,842.17 estimate approved Sep 11, $1,126.44 supplement approved Sep 15, repairs completed Sep 22, pickup Sep 23, final payment $7,468.61 issued Sep 24.'}]}, 'excluded': [], 'uploads': [], 'reports': []}, 'run': {'timeline': {'events': [{'artifact_date': '2026-09-08', 'confidence': 0.99, 'date_basis': 'explicit', 'event_date': '2026-09-08', 'event_type': 'loss', 'flags': [], 'source': 'art-0017-0', 'source_excerpt': 'On September 8, 2026 at 7:42 AM, Vehicle 1, a 2022 Honda CR-V operated by Jordan Ellis, was stopped at a red traffic signal at Cedar Street and West Avenue in Lansing, Michigan. Vehicle 2, a 2019 Ford F-150, failed to stop and contacted the rear of Vehicle 1.', 'summary': 'Rear-end collision at Cedar St and West Ave, Lansing — Vehicle 2 failed to stop and struck the rear of the insured 2022 Honda CR-V.', 'event_id': 'evt-demo-001', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-0', 'excerpt': 'On September 8, 2026 at 7:42 AM, Vehicle 1, a 2022 Honda CR-V operated by Jordan Ellis, was stopped at a red traffic signal at Cedar Street and West Avenue in Lansing, Michigan. Vehicle 2, a 2019 Ford F-150, failed to stop and contacted the rear of Vehicle 1.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-08', 'confidence': 0.97, 'date_basis': 'explicit', 'event_date': '2026-09-08', 'event_type': 'other', 'flags': [], 'source': 'art-0017-0', 'source_excerpt': 'Capital City Towing arrived on September 8, 2026 at 8:22 AM and removed the Honda CR-V at 8:35 AM.', 'summary': 'Capital City Towing removed the Honda CR-V at 8:35 AM.', 'event_id': 'evt-demo-002', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-0', 'excerpt': 'Capital City Towing arrived on September 8, 2026 at 8:22 AM and removed the Honda CR-V at 8:35 AM.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-08', 'confidence': 0.98, 'date_basis': 'explicit', 'event_date': '2026-09-08', 'event_type': 'contact', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Spoke with Jordan Ellis on September 8, 2026 at 11:05 AM. Insured confirmed vehicle was at Lansing Collision Center. Inspection scheduled for September 10, 2026.', 'summary': 'Initial contact with Jordan Ellis — vehicle at Lansing Collision Center, inspection scheduled for September 10.', 'event_id': 'evt-demo-003', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Spoke with Jordan Ellis on September 8, 2026 at 11:05 AM. Insured confirmed vehicle was at Lansing Collision Center. Inspection scheduled for September 10, 2026.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-10', 'confidence': 0.98, 'date_basis': 'explicit', 'event_date': '2026-09-10', 'event_type': 'inspection', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Vehicle inspection was completed on September 10, 2026 at 2:15 PM at Lansing Collision Center. Rear bumper cover, reinforcement, liftgate, and rear body panel showed collision damage.', 'summary': 'Vehicle inspection completed at Lansing Collision Center — rear bumper, liftgate, and body panel damage confirmed.', 'event_id': 'evt-demo-004', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Vehicle inspection was completed on September 10, 2026 at 2:15 PM at Lansing Collision Center. Rear bumper cover, reinforcement, liftgate, and rear body panel showed collision damage.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-11', 'confidence': 0.96, 'date_basis': 'explicit', 'event_date': '2026-09-10', 'event_type': 'estimate', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Initial repair estimate dated September 10, 2026 was reviewed and approved on September 11, 2026. Approved initial repair amount: $6,842.17.', 'summary': 'Initial repair estimate of $6,842.17 received from Lansing Collision Center.', 'event_id': 'evt-demo-005', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Initial repair estimate dated September 10, 2026 was reviewed and approved on September 11, 2026. Approved initial repair amount: $6,842.17.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-11', 'confidence': 0.97, 'date_basis': 'explicit', 'event_date': '2026-09-11', 'event_type': 'decision', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Initial repair estimate dated September 10, 2026 was reviewed and approved on September 11, 2026. Approved initial repair amount: $6,842.17.', 'summary': 'Initial repair estimate approved — $6,842.17.', 'event_id': 'evt-demo-006', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Initial repair estimate dated September 10, 2026 was reviewed and approved on September 11, 2026. Approved initial repair amount: $6,842.17.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-14', 'confidence': 0.95, 'date_basis': 'explicit', 'event_date': '2026-09-14', 'event_type': 'estimate', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Lansing Collision Center submitted a supplemental estimate on September 14, 2026 after teardown identified damage to the left rear impact sensor and additional rear body panel deformation.', 'summary': 'Supplemental estimate submitted after teardown found sensor and panel damage.', 'event_id': 'evt-demo-007', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Lansing Collision Center submitted a supplemental estimate on September 14, 2026 after teardown identified damage to the left rear impact sensor and additional rear body panel deformation.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-15', 'confidence': 0.97, 'date_basis': 'explicit', 'event_date': '2026-09-15', 'event_type': 'decision', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Supplemental estimate was reviewed and approved on September 15, 2026. Supplemental amount: $1,126.44.', 'summary': 'Supplemental estimate approved — $1,126.44.', 'event_id': 'evt-demo-008', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Supplemental estimate was reviewed and approved on September 15, 2026. Supplemental amount: $1,126.44.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-22', 'confidence': 0.98, 'date_basis': 'explicit', 'event_date': '2026-09-22', 'event_type': 'repair', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Lansing Collision Center confirmed on September 22, 2026 that repairs were completed. Insured was notified on September 22, 2026 that the vehicle was ready for pickup.', 'summary': 'Repairs completed; insured notified vehicle is ready for pickup.', 'event_id': 'evt-demo-009', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Lansing Collision Center confirmed on September 22, 2026 that repairs were completed. Insured was notified on September 22, 2026 that the vehicle was ready for pickup.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-23', 'confidence': 0.96, 'date_basis': 'explicit', 'event_date': '2026-09-23', 'event_type': 'other', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Jordan Ellis confirmed on September 23, 2026 that the repaired vehicle was picked up from Lansing Collision Center at 12:40 PM.', 'summary': 'Insured picked up the repaired vehicle at 12:40 PM.', 'event_id': 'evt-demo-010', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Jordan Ellis confirmed on September 23, 2026 that the repaired vehicle was picked up from Lansing Collision Center at 12:40 PM.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-09-24', 'confidence': 0.99, 'date_basis': 'explicit', 'event_date': '2026-09-24', 'event_type': 'payment', 'flags': [], 'source': 'art-0017-1', 'source_excerpt': 'Final repair payment of $7,468.61 was issued on September 24, 2026 after application of the $500.00 collision deductible.', 'summary': 'Final repair payment of $7,468.61 issued after $500 collision deductible.', 'event_id': 'evt-demo-011', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0017-1', 'excerpt': 'Final repair payment of $7,468.61 was issued on September 24, 2026 after application of the $500.00 collision deductible.', 'page': 1}], 'conflicts': [], 'amounts': None}], 'generated_at': '2026-09-24T12:00:00+00:00', 'model': 'mock'}, 'run_report': None, 'artifact_ids': ['art-0017-0', 'art-0017-1']}}, 'case-demo-tl-auto-0006': {'title': 'Auto Claim — SYN-AUTO-006 (hail)', 'created_at': '2026-05-15T12:00:00+00:00', 'record': {'case': {'case_id': 'case-demo-tl-auto-0006', 'artifacts': [{'artifact_id': 'art-0006-0', 'filename': '03_Insured_Text_Transcript.txt', 'source_key': '03_Insured_Text_Transcript.txt', 'text': 'CLAIM MESSAGE TRANSCRIPT - SYN-AUTO-006\nMay 7, 2026 — Morgan Ellis reported windshield and roof damage with photos; car drivable. Claims rep scheduled a mobile glass appointment for May 8, 2026.'}, {'artifact_id': 'art-0006-1', 'filename': '06_Adjuster_Notes.csv', 'source_key': '06_Adjuster_Notes.csv', 'text': 'Adjuster notes, May 7–15 2026: coverage verified May 7, PDR estimate approved May 12, repairs completed May 14, payment issued May 15.'}]}, 'excluded': [], 'uploads': [], 'reports': []}, 'run': {'timeline': {'events': [{'artifact_date': '2026-05-07', 'confidence': 0.97, 'date_basis': 'explicit', 'event_date': '2026-05-07', 'event_type': 'loss', 'flags': [], 'source': 'art-0006-0', 'source_excerpt': 'May 7, 2026 9:04 AM - Morgan Ellis: I uploaded pictures of the windshield and roof damage today, May 7, 2026. The car is still drivable.', 'summary': 'Windshield and roof damage reported; vehicle still drivable.', 'event_id': 'evt-demo-001', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0006-0', 'excerpt': 'May 7, 2026 9:04 AM - Morgan Ellis: I uploaded pictures of the windshield and roof damage today, May 7, 2026. The car is still drivable.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-05-07', 'confidence': 0.95, 'date_basis': 'explicit', 'event_date': '2026-05-07', 'event_type': 'contact', 'flags': [], 'source': 'art-0006-0', 'source_excerpt': 'May 7, 2026 9:18 AM - Claims Representative: Thank you. A mobile glass appointment has been scheduled for May 8, 2026.', 'summary': 'Mobile glass appointment scheduled for May 8.', 'event_id': 'evt-demo-002', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0006-0', 'excerpt': 'May 7, 2026 9:18 AM - Claims Representative: Thank you. A mobile glass appointment has been scheduled for May 8, 2026.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-05-07', 'confidence': 0.94, 'date_basis': 'explicit', 'event_date': '2026-05-07', 'event_type': 'decision', 'flags': [], 'source': 'art-0006-1', 'source_excerpt': '"May 7, 2026",Coverage verified and weather report requested.', 'summary': 'Coverage verified; weather report requested.', 'event_id': 'evt-demo-003', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0006-1', 'excerpt': '"May 7, 2026",Coverage verified and weather report requested.', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-05-12', 'confidence': 0.96, 'date_basis': 'explicit', 'event_date': '2026-05-12', 'event_type': 'estimate', 'flags': [], 'source': 'art-0006-1', 'source_excerpt': '"May 12, 2026","PDR estimate reviewed and approved on May 12, 2026."', 'summary': 'PDR estimate reviewed and approved.', 'event_id': 'evt-demo-004', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0006-1', 'excerpt': '"May 12, 2026","PDR estimate reviewed and approved on May 12, 2026."', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-05-15', 'confidence': 0.96, 'date_basis': 'explicit', 'event_date': '2026-05-14', 'event_type': 'repair', 'flags': [], 'source': 'art-0006-1', 'source_excerpt': '"May 15, 2026","Confirmed repairs were completed on May 14, 2026 and payment was issued May 15, 2026."', 'summary': 'Repairs completed on May 14.', 'event_id': 'evt-demo-005', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0006-1', 'excerpt': '"May 15, 2026","Confirmed repairs were completed on May 14, 2026 and payment was issued May 15, 2026."', 'page': 1}], 'conflicts': [], 'amounts': None}, {'artifact_date': '2026-05-15', 'confidence': 0.98, 'date_basis': 'explicit', 'event_date': '2026-05-15', 'event_type': 'payment', 'flags': [], 'source': 'art-0006-1', 'source_excerpt': '"May 15, 2026","Confirmed repairs were completed on May 14, 2026 and payment was issued May 15, 2026."', 'summary': 'Repair payment issued.', 'event_id': 'evt-demo-006', 'date_precision': 'day', 'date_text': None, 'evidence': [{'artifact_id': 'art-0006-1', 'excerpt': '"May 15, 2026","Confirmed repairs were completed on May 14, 2026 and payment was issued May 15, 2026."', 'page': 1}], 'conflicts': [], 'amounts': None}], 'generated_at': '2026-05-15T12:00:00+00:00', 'model': 'mock'}, 'run_report': None, 'artifact_ids': ['art-0006-0', 'art-0006-1']}}, 'case-test-l5': {'title': 'Property Claim — TEST-L5 (made-up)', 'created_at': '2026-11-28T15:00:00+00:00', 'record': {'case': {'case_id': 'case-test-l5', 'artifacts': [{'artifact_id': 'art-l5-email', 'filename': '01_Homeowner_Email.txt', 'source_key': '01_Homeowner_Email.txt', 'text': 'From: Dana Reyes\nSent: October 4, 2026 9:12 AM\n\nYesterday, October 3, 2026, I found water leaking from the upstairs bathroom into the kitchen ceiling. I called the claims line this morning and they said an adjuster would come out two days after my call.\n'}, {'artifact_id': 'art-l5-invoice', 'filename': '02_Contractor_Invoice.pdf', 'source_key': '02_Contractor_Invoice.pdf', 'text': 'RIVERSIDE RESTORATION - INVOICE 2231\nDate: October 8, 2026\nCeiling drywall and pipe repair estimate.\nEstimate total: $4,210.00\nPage 2 - Summary\nTotal due: $4,120.00\nWork to begin once approved by the carrier.\n'}, {'artifact_id': 'art-l5-notes', 'filename': '03_Adjuster_Notes.csv', 'source_key': '03_Adjuster_Notes.csv', 'text': 'Adjuster notes - M. Okafor\nOct 4, 2026: Spoke with insured Dana Reyes, inspection set for two days after the call.\nOct 20, 2026: Payment of $3,620.00 issued after $500 deductible.\n'}, {'artifact_id': 'art-l5-photo', 'filename': '04_Ceiling_Photo.jpg', 'source_key': '04_Ceiling_Photo.jpg', 'text': ''}]}, 'excluded': [], 'uploads': [{'artifact_id': 'art-l5-failed'}], 'reports': [{'loaded': [], 'warnings': [{'artifact_id': 'art-l5-notes', 'message': "CSV has no header setting; rows kept as 'column N'."}], 'incomplete_coverage': [{'artifact_id': 'art-l5-photo', 'needs_ocr': True, 'text_coverage': 'none', 'pages_without_text': [1]}], 'failed': [{'artifact_id': 'art-l5-failed', 'filename': 'water_damage_scan.tif', 'reason': 'file is damaged and could not be opened'}]}]}, 'run': {'timeline': {'events': [{'event_id': 'e1', 'event_date': '2026-10-03', 'date_basis': 'explicit', 'event_type': 'loss', 'confidence': 0.93, 'summary': 'Homeowner Dana Reyes found water leaking from the upstairs bathroom into the kitchen ceiling.', 'source': 'art-l5-email', 'artifact_date': '2026-10-04', 'source_excerpt': 'Yesterday, October 3, 2026, I found water leaking from the upstairs bathroom into the kitchen ceiling.', 'flags': [], 'conflicts': [], 'evidence': [{'artifact_id': 'art-l5-email', 'excerpt': 'Yesterday, October 3, 2026, I found water leaking from the upstairs bathroom into the kitchen ceiling.', 'page': 1, 'char_start': 48, 'char_end': 150}]}, {'event_id': 'e2', 'event_date': '2026-10-04', 'date_basis': 'explicit', 'event_type': 'contact', 'confidence': 0.9, 'summary': 'Adjuster M. Okafor spoke with the insured and set up an inspection.', 'source': 'art-l5-notes', 'artifact_date': '2026-10-04', 'source_excerpt': 'Oct 4, 2026: Spoke with insured Dana Reyes, inspection set for two days after the call.', 'flags': [], 'conflicts': [], 'evidence': [{'artifact_id': 'art-l5-notes', 'excerpt': 'Oct 4, 2026: Spoke with insured Dana Reyes, inspection set for two days after the call.', 'page': 1, 'char_start': 27, 'char_end': 114}]}, {'event_id': 'e3', 'event_date': '2026-10-06', 'date_basis': 'relative', 'event_type': 'inspection', 'confidence': 0.71, 'summary': 'Inspection planned for two days after the Oct 4 call.', 'date_text': 'two days after the call', 'source': 'art-l5-notes', 'artifact_date': '2026-10-04', 'source_excerpt': 'Oct 4, 2026: Spoke with insured Dana Reyes, inspection set for two days after the call.', 'flags': [], 'conflicts': [], 'evidence': [{'artifact_id': 'art-l5-notes', 'excerpt': 'Oct 4, 2026: Spoke with insured Dana Reyes, inspection set for two days after the call.', 'page': 1, 'char_start': 27, 'char_end': 114}]}, {'event_id': 'e4', 'event_date': '2026-10-08', 'date_basis': 'explicit', 'event_type': 'estimate', 'confidence': 0.66, 'summary': 'Riverside Restoration estimate for ceiling drywall and pipe repair.', 'source': 'art-l5-invoice', 'artifact_date': '2026-10-08', 'source_excerpt': 'Estimate total: $4,210.00', 'flags': ['Invoice total differs between page 1 and page 2.'], 'conflicts': [{'attribute': 'amount', 'values': ['$4,210.00', '$4,120.00']}], 'evidence': [{'artifact_id': 'art-l5-invoice', 'excerpt': 'Estimate total: $4,210.00', 'page': 1, 'char_start': 101, 'char_end': 126}, {'artifact_id': 'art-l5-invoice', 'excerpt': 'Total due: $4,120.00', 'page': 2, 'char_start': 144, 'char_end': 164}]}, {'event_id': 'e5', 'event_date': None, 'date_basis': 'unknown', 'event_type': 'repair', 'confidence': 0.42, 'summary': 'Repair work to begin once the carrier approves.', 'source': 'art-l5-invoice', 'artifact_date': '2026-10-08', 'source_excerpt': 'Work to begin once approved by the carrier.', 'flags': ['No date found for when repairs started.'], 'conflicts': [], 'evidence': [{'artifact_id': 'art-l5-invoice', 'excerpt': 'Work to begin once approved by the carrier.', 'page': 2, 'char_start': 165, 'char_end': 208}]}, {'event_id': 'e6', 'event_date': '2026-10-20', 'date_basis': 'explicit', 'event_type': 'payment', 'confidence': 0.88, 'summary': 'Payment of $3,620.00 issued after the $500 deductible.', 'source': 'art-l5-notes', 'artifact_date': '2026-10-20', 'source_excerpt': 'Oct 20, 2026: Payment of $3,620.00 issued after $500 deductible.', 'flags': [], 'conflicts': [], 'evidence': [{'artifact_id': 'art-l5-notes', 'excerpt': 'Oct 20, 2026: Payment of $3,620.00 issued after $500 deductible.', 'page': 1, 'char_start': 115, 'char_end': 179}]}], 'generated_at': '2026-11-28T15:05:00+00:00', 'model': 'anthropic/claude-opus-5.5'}, 'run_report': {'partial_reasons': ['04_Ceiling_Photo.jpg needs OCR, so no events were read from it.'], 'cost_usd': 0.0412}, 'artifact_ids': ['art-l5-email', 'art-l5-invoice', 'art-l5-notes']}}}
# fmt: on


class ApiError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


class ApiClient:
    def __init__(self, base_url=None):
        self.base_url = "demo (no server)"

    # storage
    def _load(self):
        if not STORE.exists():
            STORE.write_text(json.dumps(SAMPLE_CASES, indent=1))
        return json.loads(STORE.read_text())

    def _save(self, data):
        STORE.write_text(json.dumps(data, indent=1))

    def _get(self, data, case_id):
        if case_id not in data:
            raise ApiError(f"case {case_id} not found")
        return data[case_id]

    # api
    def health(self):
        return True

    def list_cases(self):
        out = []
        for cid, c in self._load().items():
            run = c.get("run")
            out.append({
                "case_id": cid, "title": c["title"], "created_at": c["created_at"],
                "sources": len(c["record"]["case"]["artifacts"]),
                "events": len(run["timeline"]["events"]) if run else None,
            })
        return out

    def create_case(self, title):
        data = self._load()
        cid = f"case-{uuid.uuid4()}"
        data[cid] = {"title": title, "created_at": _now(), "run": None,
                     "record": {"case": {"case_id": cid, "artifacts": []}, "excluded": [], "uploads": [], "reports": []}}
        self._save(data)
        return cid

    def rename_case(self, case_id, title):
        data = self._load()
        self._get(data, case_id)["title"] = title
        self._save(data)
        return True

    def delete_case(self, case_id):
        data = self._load()
        data.pop(case_id, None)
        self._save(data)
        return True

    def get_case(self, case_id):
        c = self._get(self._load(), case_id)
        rec = dict(c["record"])
        rec["title"] = c["title"]
        rec["created_at"] = c["created_at"]
        return rec

    def get_run(self, case_id):
        return self._get(self._load(), case_id).get("run")

    def upload(self, case_id, files):
        data = self._load()
        c = self._get(data, case_id)
        report = {"loaded": [], "failed": [], "warnings": [], "incomplete_coverage": []}
        for name, raw in files:
            aid = f"art-{uuid.uuid4()}"
            c["record"]["uploads"].append({"artifact_id": aid})
            if not name.lower().endswith((".txt", ".csv", ".md")):
                report["failed"].append({"artifact_id": aid, "filename": name,
                                         "reason": "demo mode reads .txt and .csv only (PDF, Word and images need the real backend)"})
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                report["failed"].append({"artifact_id": aid, "filename": name, "reason": "could not read the file"})
                continue
            c["record"]["case"]["artifacts"].append({"artifact_id": aid, "filename": name, "source_key": name, "text": text})
            report["loaded"].append({"artifact_id": aid, "filename": name})
        c["record"]["reports"].append(report)
        self._save(data)
        return report

    def set_excluded(self, case_id, excluded):
        data = self._load()
        self._get(data, case_id)["record"]["excluded"] = list(excluded)
        self._save(data)
        return True

    def remove_source(self, case_id, artifact_id):
        data = self._load()
        rec = self._get(data, case_id)["record"]
        rec["case"]["artifacts"] = [a for a in rec["case"]["artifacts"] if a["artifact_id"] != artifact_id]
        rec["uploads"] = [u for u in rec["uploads"] if u["artifact_id"] != artifact_id]
        self._save(data)
        return True

    def run(self, case_id, model=None):
        data = self._load()
        c = self._get(data, case_id)
        rec = c["record"]
        included = [a["artifact_id"] for a in rec["case"]["artifacts"] if a["artifact_id"] not in rec["excluded"]]
        old = (c.get("run") or {}).get("timeline", {}).get("events", [])
        c["run"] = {"timeline": {"events": [e for e in old if e.get("source") in included],
                                 "generated_at": _now(), "model": "demo (no model call)"},
                    "run_report": {"partial_reasons": [], "cost_usd": 0.0123}, "artifact_ids": included}
        self._save(data)
        return c["run"]

    def import_run(self, title, case, timeline, run_report):
        raise ApiError("Importing runs needs the real backend (demo mode).")
