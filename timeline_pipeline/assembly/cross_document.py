from dataclasses import dataclass, replace
from datetime import date
from enum import Enum

from pydantic import BaseModel

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.extraction.dates import _artifact_anchor, resolve_event
from timeline_pipeline.schema import DateBasis, DatePrecision, Flag


class LinkStatus(str, Enum):
    RESOLVED = "resolved"
    ALREADY_RESOLVED = "already_resolved"
    AMBIGUOUS_ANCHORS = "ambiguous_anchors"
    INVALID_LINK = "invalid_link"
    ANCHOR_NOT_USABLE = "anchor_not_usable"
    DEPENDENT_NOT_USABLE = "dependent_not_usable"


@dataclass(frozen=True)
class CandidateLink:
    dependent_index: int
    anchor_index: int


class LinkResolution(BaseModel):
    status: LinkStatus
    dependent_index: int
    anchor_indexes: list[int]  # more than one only when the anchors are ambiguous
    anchor_artifact_id: str | None = None
    anchor_date: date | None = None
    offset_days: int | None = None
    resolved_date: date | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CrossDocumentResult:
    candidates: tuple[AssemblyCandidate, ...]
    resolutions: tuple[LinkResolution, ...]


def link_problem(link: CandidateLink, candidates: list[AssemblyCandidate]) -> str | None:
    # negative numbers are checked here because python would accept them as list indexes
    for index in (link.dependent_index, link.anchor_index):
        if index < 0 or index >= len(candidates):
            return f"candidate index {index} is out of range"

    if link.dependent_index == link.anchor_index:
        return "a candidate can't be its own anchor"

    if candidates[link.dependent_index].artifact_id == candidates[link.anchor_index].artifact_id:
        return "the anchor is in the same document, so this isn't a cross-document date"

    return None


def dependent_problem(candidate: AssemblyCandidate) -> str | None:
    relative = candidate.event.relative

    if candidate.event.date_basis != DateBasis.RELATIVE or relative is None:
        return "the event doesn't have a relative date"

    if _artifact_anchor(relative.anchor):
        return "the event is relative to its own document date, not another event"

    return None


def anchor_problem(anchor: AssemblyCandidate) -> str | None:
    if not anchor.resolved_date.resolved or anchor.resolved_date.event_date is None:
        return "the anchor has no resolved date"

    if anchor.resolved_date.date_precision != DatePrecision.DAY:
        return "the anchor's date isn't exact to the day"

    if anchor.grounding.status != GroundingStatus.MATCHED:
        return "the anchor's excerpt doesn't have one exact match"

    return None


def make_resolved_candidate(candidate: AssemblyCandidate, anchor_date: date):
    # resolve_event already does the offset, vagueness, precision and overflow checks.
    # this temporary copy only tells it to count from the anchor's date
    relative = candidate.event.relative.model_copy(update={"anchor": "artifact_date"})
    event_for_resolver = candidate.event.model_copy(update={"relative": relative})
    result = resolve_event(candidate.resolved_date.index, event_for_resolver, anchor_date)

    if not result.resolved:
        return None, result.reason

    flags = tuple(flag for flag in candidate.flags if flag != Flag.UNDATED)
    resolved_date = replace(result, date_basis=DateBasis.CROSS_ARTIFACT)
    return replace(candidate, resolved_date=resolved_date, flags=flags), None


def resolve_single_link(dependent_index: int, anchor_index: int, candidates: list[AssemblyCandidate]):
    candidate = candidates[dependent_index]
    anchor = candidates[anchor_index]
    relative = candidate.event.relative

    details = {
        "dependent_index": dependent_index,
        "anchor_indexes": [anchor_index],
        "anchor_artifact_id": anchor.artifact_id,
        "anchor_date": anchor.resolved_date.event_date,
        "offset_days": relative.offset_days if relative is not None else None,
    }

    problem = dependent_problem(candidate)
    if problem:
        return None, LinkResolution(status=LinkStatus.DEPENDENT_NOT_USABLE, reason=problem, **details)

    problem = anchor_problem(anchor)
    if problem:
        return None, LinkResolution(status=LinkStatus.ANCHOR_NOT_USABLE, reason=problem, **details)

    new_candidate, reason = make_resolved_candidate(candidate, anchor.resolved_date.event_date)
    if new_candidate is None:
        return None, LinkResolution(status=LinkStatus.DEPENDENT_NOT_USABLE, reason=reason, **details)

    resolution = LinkResolution(
        status=LinkStatus.RESOLVED,
        resolved_date=new_candidate.resolved_date.event_date,
        **details,
    )
    return new_candidate, resolution


def resolve_linked_dates(candidates: list[AssemblyCandidate], links: list[CandidateLink]) -> CrossDocumentResult:
    resolutions = []
    anchors_for = {}

    for link in links:
        problem = link_problem(link, candidates)
        if problem:
            resolutions.append(LinkResolution(
                status=LinkStatus.INVALID_LINK,
                dependent_index=link.dependent_index,
                anchor_indexes=[link.anchor_index],
                reason=problem,
            ))
        else:
            anchors_for.setdefault(link.dependent_index, set()).add(link.anchor_index)

    # always reads the original list, so one resolved date can't be used as an anchor (no chaining)
    new_candidates = list(candidates)

    for dependent_index, anchor_set in anchors_for.items():
        anchor_indexes = sorted(anchor_set)

        if candidates[dependent_index].resolved_date.resolved:
            resolutions.append(LinkResolution(
                status=LinkStatus.ALREADY_RESOLVED,
                dependent_index=dependent_index,
                anchor_indexes=anchor_indexes,
                resolved_date=candidates[dependent_index].resolved_date.event_date,
            ))
        elif len(anchor_indexes) > 1:
            resolutions.append(LinkResolution(
                status=LinkStatus.AMBIGUOUS_ANCHORS,
                dependent_index=dependent_index,
                anchor_indexes=anchor_indexes,
                reason=f"{len(anchor_indexes)} different anchors were proposed",
            ))
        else:
            new_candidate, resolution = resolve_single_link(dependent_index, anchor_indexes[0], candidates)
            resolutions.append(resolution)
            if new_candidate is not None:
                new_candidates[dependent_index] = new_candidate

    resolutions.sort(key=lambda item: (item.dependent_index, item.anchor_indexes))
    return CrossDocumentResult(tuple(new_candidates), tuple(resolutions))
