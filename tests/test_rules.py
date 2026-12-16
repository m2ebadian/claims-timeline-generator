import unittest
from datetime import date

from timeline_pipeline.assembly.rules import FindingCode, apply_rules, check_gaps, check_type_sanity
from timeline_pipeline.schema import DateBasis, DatePrecision, Evidence, EventType, Flag, TimelineEvent


def event(event_id, event_type, amounts=None, flags=None):
    return TimelineEvent(
        event_id=event_id, event_date=date(2026, 3, 1), date_precision=DatePrecision.DAY,
        date_basis=DateBasis.EXPLICIT, date_text="March 1", event_type=event_type, summary="s",
        source="art-1", artifact_date=None, source_excerpt="x",
        evidence=[Evidence(artifact_id="art-1", excerpt="x")],
        confidence=0.5, amounts=amounts, flags=flags or [Flag.UNVERIFIED],
    )


class RuleTests(unittest.TestCase):
    def test_payment_without_amount_is_reported_not_changed(self):
        events = [event("e1", EventType.PAYMENT)]
        codes = [f.code for f in check_type_sanity(events)]
        self.assertEqual(codes, [FindingCode.PAYMENT_WITHOUT_AMOUNT])

    def test_payment_with_amount_is_fine(self):
        self.assertEqual(check_type_sanity([event("e1", EventType.PAYMENT, ["$100"])]), [])

    def test_estimate_without_amount(self):
        codes = [f.code for f in check_type_sanity([event("e1", EventType.ESTIMATE)])]
        self.assertEqual(codes, [FindingCode.ESTIMATE_WITHOUT_AMOUNT])

    def test_other_types_not_checked(self):
        self.assertEqual(check_type_sanity([event("e1", EventType.CONTACT)]), [])

    def test_payment_without_any_estimate_is_a_gap(self):
        findings = check_gaps([event("e1", EventType.PAYMENT, ["$1"])])
        self.assertEqual([f.code for f in findings], [FindingCode.PAYMENT_WITHOUT_ESTIMATE])

    def test_no_gap_when_an_estimate_exists(self):
        events = [event("e1", EventType.PAYMENT, ["$1"]), event("e2", EventType.ESTIMATE, ["$2"])]
        self.assertEqual(check_gaps(events), [])

    def test_apply_rules_adds_gap_flag_and_keeps_everything_else(self):
        events = [event("e1", EventType.PAYMENT, ["$1"]), event("e2", EventType.LOSS)]
        updated, findings = apply_rules(events)
        self.assertEqual(len(updated), 2)
        self.assertIn(Flag.GAP, updated[0].flags)
        self.assertIn(Flag.UNVERIFIED, updated[0].flags)
        self.assertNotIn(Flag.GAP, updated[1].flags)
        self.assertEqual(updated[0].event_type, EventType.PAYMENT)
        self.assertEqual(len(findings), 1)


if __name__ == "__main__":
    unittest.main()
