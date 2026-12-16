from enum import Enum

from pydantic import BaseModel

from timeline_pipeline.schema import EventType, Flag, TimelineEvent

# Rules that look at the finished events. They flag and report, they never change a type,
# date or amount, and they never delete an event.

SANITY_NOTE = (
    "Type-sanity findings are report-only: the event_type vocabulary has no flag for them, "
    "and the model's label is never overridden."
)


class FindingCode(str, Enum):
    PAYMENT_WITHOUT_AMOUNT = "payment_without_amount"
    ESTIMATE_WITHOUT_AMOUNT = "estimate_without_amount"
    PAYMENT_WITHOUT_ESTIMATE = "payment_without_estimate"


class RuleFinding(BaseModel):
    code: FindingCode
    event_id: str
    message: str


# types that should normally carry a money amount
AMOUNT_TYPES = {
    EventType.PAYMENT: FindingCode.PAYMENT_WITHOUT_AMOUNT,
    EventType.ESTIMATE: FindingCode.ESTIMATE_WITHOUT_AMOUNT,
}


def check_type_sanity(events: list[TimelineEvent]) -> list[RuleFinding]:
    findings = []
    for event in events:
        code = AMOUNT_TYPES.get(event.event_type)
        # amounts None means "not captured", [] means "no amount": both are worth a look
        if code is not None and not event.amounts:
            findings.append(RuleFinding(
                code=code, event_id=event.event_id,
                message=f"a {event.event_type.value} event usually carries an amount, this one has none",
            ))
    return findings


def check_gaps(events: list[TimelineEvent]) -> list[RuleFinding]:
    # a payment in a case with no estimate at all
    if any(event.event_type == EventType.ESTIMATE for event in events):
        return []
    findings = []
    for event in events:
        if event.event_type == EventType.PAYMENT:
            findings.append(RuleFinding(
                code=FindingCode.PAYMENT_WITHOUT_ESTIMATE, event_id=event.event_id,
                message="payment recorded but the case has no estimate event",
            ))
    return findings


def apply_rules(events: list[TimelineEvent]) -> tuple[list[TimelineEvent], list[RuleFinding]]:
    # returns the events (gap flag added where a gap rule fired) and every finding
    gaps = check_gaps(events)
    gap_ids = {finding.event_id for finding in gaps}

    updated = []
    for event in events:
        if event.event_id in gap_ids and Flag.GAP not in event.flags:
            present = set(event.flags) | {Flag.GAP}
            event = event.model_copy(update={"flags": [flag for flag in Flag if flag in present]})
        updated.append(event)

    return updated, check_type_sanity(events) + gaps
