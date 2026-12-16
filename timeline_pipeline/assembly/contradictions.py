from dataclasses import dataclass
from datetime import date
from enum import Enum

from pydantic import BaseModel

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.schema import Conflict, DatePrecision, Evidence

LINK_SOURCE = "caller_supplied_unverified"


class OccurrenceStatus(str, Enum):
    DATE_CONFLICT = "date_conflict"
    DATES_AGREE = "dates_agree"
    NOT_COMPARABLE = "not_comparable"
    INSUFFICIENT_GROUNDING = "insufficient_grounding"
    INVALID_LINK = "invalid_link"


# the caller is saying these two describe one occurrence. nothing here checks that
@dataclass(frozen=True)
class OccurrenceLink:
    first_index: int
    second_index: int


class OccurrenceAccount(BaseModel):
    candidate_index: int
    artifact_id: str
    event_date: date | None
    date_precision: DatePrecision
    date_text: str | None
    evidence: Evidence | None


# a conflict is a proposal for a reviewer, neither date is treated as the right one
class OccurrenceCheck(BaseModel):
    status: OccurrenceStatus
    first_index: int  # the smaller index
    second_index: int
    accounts: list[OccurrenceAccount] = []
    conflict: Conflict | None = None  # values and artifact_ids line up with accounts
    reason: str | None = None
    link_source: str = LINK_SOURCE


def make_account(index: int, candidate: AssemblyCandidate) -> OccurrenceAccount:
    return OccurrenceAccount(
        candidate_index=index,
        artifact_id=candidate.artifact_id,
        event_date=candidate.resolved_date.event_date,
        date_precision=candidate.resolved_date.date_precision,
        date_text=candidate.event.date_text,
        evidence=candidate.grounding.evidence,
    )


def has_comparable_date(candidate: AssemblyCandidate) -> bool:
    resolved_date = candidate.resolved_date
    return (
        resolved_date.resolved
        and resolved_date.event_date is not None
        and resolved_date.date_precision == DatePrecision.DAY
    )


def invalid_reason(first_index: int, second_index: int, count: int) -> str | None:
    # negative numbers are checked here because python would accept them as list indexes
    for index in (first_index, second_index):
        if index < 0 or index >= count:
            return f"candidate index {index} is out of range"

    if first_index == second_index:
        return "a candidate can't be linked to itself"

    return None


def account_order(item: tuple[int, AssemblyCandidate]) -> tuple[str, int]:
    return item[1].artifact_id, item[1].resolved_date.index


def check_pair(first_index: int, second_index: int, candidates: list[AssemblyCandidate]) -> OccurrenceCheck:
    # sorted by document, so the result doesn't depend on where candidates sit in the list
    pair = sorted(
        [(first_index, candidates[first_index]), (second_index, candidates[second_index])],
        key=account_order,
    )
    accounts = [make_account(index, candidate) for index, candidate in pair]
    details = {"first_index": first_index, "second_index": second_index, "accounts": accounts}

    for index, candidate in pair:
        if candidate.grounding.status != GroundingStatus.MATCHED:
            return OccurrenceCheck(
                status=OccurrenceStatus.INSUFFICIENT_GROUNDING,
                reason=f"candidate {index} doesn't have one exact excerpt match",
                **details,
            )

    for index, candidate in pair:
        if not has_comparable_date(candidate):
            return OccurrenceCheck(
                status=OccurrenceStatus.NOT_COMPARABLE,
                reason=f"candidate {index} doesn't have a resolved date exact to the day",
                **details,
            )

    if accounts[0].event_date == accounts[1].event_date:
        return OccurrenceCheck(status=OccurrenceStatus.DATES_AGREE, **details)

    conflict = Conflict(
        attribute="event_date",
        values=[account.event_date.isoformat() for account in accounts],
        artifact_ids=[account.artifact_id for account in accounts],
    )
    return OccurrenceCheck(status=OccurrenceStatus.DATE_CONFLICT, conflict=conflict, **details)


def check_linked_dates(candidates: list[AssemblyCandidate], links: list[OccurrenceLink]) -> list[OccurrenceCheck]:
    pairs = set()
    for link in links:
        pairs.add((min(link.first_index, link.second_index), max(link.first_index, link.second_index)))

    checks = []
    for first_index, second_index in sorted(pairs):
        reason = invalid_reason(first_index, second_index, len(candidates))
        if reason:
            checks.append(OccurrenceCheck(
                status=OccurrenceStatus.INVALID_LINK,
                first_index=first_index,
                second_index=second_index,
                reason=reason,
            ))
        else:
            checks.append(check_pair(first_index, second_index, candidates))

    return checks
