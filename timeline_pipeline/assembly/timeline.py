import json
import uuid
from datetime import date, datetime, timezone
from typing import NamedTuple

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.boilerplate import set_aside_boilerplate
from timeline_pipeline.assembly.conflicting import merge_conflicting
from timeline_pipeline.assembly.unconfirmed import check_unconfirmed_assignments
from timeline_pipeline.assembly.contradictions import OccurrenceLink, OccurrenceStatus
from timeline_pipeline.assembly.cross_document import CandidateLink, LinkStatus
from timeline_pipeline.assembly.folding import fold_undated
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.assembly.restatements import (
    merge_restatements, merge_same_day_losses, merge_same_day_milestones, merge_same_day_restatements,
)
from timeline_pipeline.assembly.rules import apply_rules
from timeline_pipeline.assembly.report import AssemblyReport, AssemblyRun, EventCandidateLink, run_assembly
from timeline_pipeline.extraction.extract import ExtractionRun
from timeline_pipeline.schema import (
    Case,
    Conflict,
    DateBasis,
    DatePrecision,
    Evidence,
    Flag,
    ID_NAMESPACE,
    Timeline,
    TimelineEvent,
)

Member = tuple[AssemblyCandidate, float]  # candidate and its own score


class EventSource(NamedTuple):
    candidate_indexes: tuple[int, ...]
    members: list[Member]
    confidence: float
    merged: bool


class AssembledTimeline(NamedTuple):
    timeline: Timeline
    report: AssemblyReport


def make_event_id(case_id: str, candidates: list[AssemblyCandidate]) -> str:
    # uuid5 of the compact json ["timeline_event", case_id, [[artifact_id, event_index], ...]]
    # with the members sorted. event_index is the position in the artifact's extraction,
    # so if a new extraction returns events in another order these ids can change.
    members = sorted([candidate.artifact_id, candidate.resolved_date.index] for candidate in candidates)
    canonical = json.dumps(["timeline_event", case_id, members], separators=(",", ":"))
    return "evt-" + uuid.uuid5(ID_NAMESPACE, canonical).hex


def source_rank(member: Member) -> tuple[bool, float, str, int]:
    # provisional source selection: explicit dates first, then higher score,
    # then artifact_id and event index so the result never depends on input order
    candidate, score = member
    return (
        candidate.resolved_date.date_basis != DateBasis.EXPLICIT,
        -score,
        candidate.artifact_id,
        candidate.resolved_date.index,
    )


def choose_primary(members: list[Member]) -> AssemblyCandidate:
    return min(members, key=source_rank)[0]


def make_evidence(candidate: AssemblyCandidate) -> Evidence:
    if candidate.grounding.status == GroundingStatus.MATCHED:
        return candidate.grounding.evidence

    # no offsets because we don't know where it is. for unmatched and invalid
    # this is only what the model claimed, it isn't verified supporting text
    return Evidence(artifact_id=candidate.artifact_id, excerpt=candidate.event.excerpt)


def member_order(candidate: AssemblyCandidate) -> tuple[str, int]:
    return candidate.artifact_id, candidate.resolved_date.index


def anchor_order(evidence: Evidence) -> tuple[str, int, int, str]:
    return evidence.artifact_id, evidence.char_start or 0, evidence.char_end or 0, evidence.excerpt


def combined_evidence(primary: AssemblyCandidate, candidates: list[AssemblyCandidate],
                      anchor_evidence: list[Evidence]) -> list[Evidence]:
    others = [candidate for candidate in candidates if candidate is not primary]
    others.sort(key=member_order)

    # the event's own evidence comes first, anchors only back up how the date was worked out
    all_evidence = [make_evidence(candidate) for candidate in [primary] + others]
    all_evidence += sorted(anchor_evidence, key=anchor_order)

    unique = []
    for evidence in all_evidence:
        if evidence not in unique:
            unique.append(evidence)
    return unique


def combined_flags(candidates: list[AssemblyCandidate], merged: bool, contradicted: bool) -> list[Flag]:
    # everything is unverified until we actually check the excerpt supports the event
    present = {Flag.UNVERIFIED}

    for candidate in candidates:
        present.update(candidate.flags)

    if merged:
        present.add(Flag.MERGED_DUPLICATE)

    if contradicted:
        present.add(Flag.CONTRADICTION)

    return [flag for flag in Flag if flag in present]


def final_amounts(amounts: list[str]) -> list[str] | None:
    # extraction can't tell "no amount" from "amount not captured", so empty means unknown
    if not amounts:
        return None
    return list(amounts)


def make_timeline_event(case_id: str, members: list[Member], confidence: float, merged: bool,
                        anchor_evidence: list[Evidence], conflicts: list[Conflict]) -> TimelineEvent:
    candidates = [member[0] for member in members]
    primary = choose_primary(members)

    return TimelineEvent(
        event_id=make_event_id(case_id, candidates),
        event_date=primary.resolved_date.event_date,
        date_precision=primary.resolved_date.date_precision,
        date_basis=primary.resolved_date.date_basis,
        date_text=primary.event.date_text,
        event_type=primary.event.event_type,
        summary=primary.event.summary,
        source=primary.artifact_id,
        artifact_date=primary.artifact_date,
        source_excerpt=primary.event.excerpt,
        evidence=combined_evidence(primary, candidates, anchor_evidence),
        amounts=final_amounts(primary.event.amounts),
        confidence=confidence,
        flags=combined_flags(candidates, merged, bool(conflicts)),
        conflicts=conflicts,
    )


PRECISION_ORDER = {DatePrecision.DAY: 0, DatePrecision.MONTH: 1, DatePrecision.YEAR: 2, DatePrecision.UNKNOWN: 3}


def event_sort_key(event: TimelineEvent) -> tuple[bool, date, int, bool, date, str]:
    # SG-4 ordering: undated last; then event date; on the same date the more precise one first
    # ("March 3" before "March"); then the earlier-written source document; event_id keeps it stable
    return (
        event.event_date is None,
        event.event_date or date.max,
        PRECISION_ORDER[event.date_precision],
        event.artifact_date is None,
        event.artifact_date or date.max,
        event.event_id,
    )


def find_event_sources(assembly_run: AssemblyRun) -> list[EventSource]:
    report = assembly_run.report
    merge_result = assembly_run.merge_result
    scores = {item.candidate_index: item.score for item in report.candidate_scores}
    sources = []

    for group, entry in zip(merge_result.merged, report.merges, strict=True):
        members = []
        for index, candidate in zip(group.candidate_indexes, group.candidates):
            members.append((candidate, scores[index]))
        sources.append(EventSource(group.candidate_indexes, members, entry.confidence.score, True))

    for index in merge_result.separate_indexes:
        member = (merge_result.candidates[index], scores[index])
        sources.append(EventSource((index,), [member], scores[index], False))

    return sources


def find_resolved_anchors(report: AssemblyReport) -> dict[int, int]:
    # only successful links count, so failed ones can never add evidence
    anchors = {}
    for item in report.date_link_resolutions:
        if item.status == LinkStatus.RESOLVED:
            anchors[item.dependent_index] = item.anchor_indexes[0]
    return anchors


def conflicts_for_event(report: AssemblyReport, candidate_indexes: tuple[int, ...]) -> list[Conflict]:
    conflicts = []

    for check in report.occurrence_checks:
        if check.status != OccurrenceStatus.DATE_CONFLICT:
            continue
        if check.first_index in candidate_indexes or check.second_index in candidate_indexes:
            if check.conflict not in conflicts:
                conflicts.append(check.conflict)

    conflicts.sort(key=lambda item: (item.values, item.artifact_ids))
    return conflicts


def build_events_and_links(assembly_run: AssemblyRun) -> tuple[list[TimelineEvent], list[EventCandidateLink]]:
    candidates = assembly_run.merge_result.candidates
    resolved_anchors = find_resolved_anchors(assembly_run.report)
    pairs = []

    for source in find_event_sources(assembly_run):
        anchor_indexes = set()
        for index in source.candidate_indexes:
            if index in resolved_anchors:
                anchor_indexes.add(resolved_anchors[index])

        anchor_indexes = sorted(anchor_indexes)
        anchor_evidence = [candidates[index].grounding.evidence for index in anchor_indexes]

        event = make_timeline_event(
            assembly_run.report.case_id, source.members, source.confidence, source.merged, anchor_evidence,
            conflicts_for_event(assembly_run.report, source.candidate_indexes),
        )
        link = EventCandidateLink(
            event_id=event.event_id,
            primary_artifact_id=event.source,
            candidate_indexes=list(source.candidate_indexes),
            anchor_candidate_indexes=anchor_indexes,
        )
        pairs.append((event, link))

    pairs.sort(key=lambda pair: event_sort_key(pair[0]))
    return [pair[0] for pair in pairs], [pair[1] for pair in pairs]


def build_timeline_events(assembly_run: AssemblyRun) -> list[TimelineEvent]:
    return build_events_and_links(assembly_run)[0]


def assemble_timeline(case: Case, extraction_run: ExtractionRun, generated_at: datetime | None = None,
                      links: list[CandidateLink] | None = None,
                      occurrence_links: list[OccurrenceLink] | None = None,
                      auto_links: bool = False, fold_undated_events: bool = False,
                      merge_restated_events: bool = False,
                      set_aside_repeated_boilerplate: bool = False,
                      flag_contradictions: bool = False,
                      check_unconfirmed: bool = False) -> AssembledTimeline:
    # auto_links: apply anchor discoveries with exactly one anchor when no links are given.
    # fold_undated_events: fold undated restatements into the one dated event they describe.
    # merge_restated_events: merge reworded duplicates from different documents (restatements.py).
    # flag_contradictions: merge disagreeing accounts of one loss / one payment or estimate into one
    # event that keeps both values and gets contradiction (conflicting.py).
    # set_aside_repeated_boilerplate: drop undated template sentences repeated across documents
    # from the timeline, listing them in the report (boilerplate.py).
    # check_unconfirmed: report assigned work that a follow-up doubts and no document confirms
    # (unconfirmed.py); report only, the events don't change.
    # All are off by default here; the pipeline (run_case) turns them on.
    if generated_at is None:
        generated_at = datetime.now(timezone.utc)
    elif generated_at.utcoffset() is None:
        raise ValueError("generated_at needs a timezone")

    assembly_run = run_assembly(case, extraction_run, links, occurrence_links, auto_links=auto_links)
    events, event_links = build_events_and_links(assembly_run)
    restated = []
    if merge_restated_events:
        events, event_links, restated = merge_restatements(
            events, event_links, assembly_run.report.possible_duplicates, assembly_run.merge_result.candidates,
        )
        # a claim has one loss: same-day loss events from different documents are one loss
        events, event_links, losses = merge_same_day_losses(events, event_links, assembly_run.merge_result.candidates)
        restated += losses
        # an inspection / estimate / decision / repair / payment told by two documents on one day
        events, event_links, milestones = merge_same_day_milestones(
            events, event_links, assembly_run.merge_result.candidates)
        restated += milestones
        # a contact or "other" event told by two documents on one day in the same words
        events, event_links, same_words = merge_same_day_restatements(
            events, event_links, assembly_run.merge_result.candidates)
        restated += same_words
    found = []
    if flag_contradictions:
        events, event_links, found = merge_conflicting(events, event_links, assembly_run.merge_result.candidates,
                                                       case)
    folded = []
    if fold_undated_events:
        events, event_links, folded = fold_undated(events, event_links)
    set_aside = []
    if set_aside_repeated_boilerplate:
        events, event_links, set_aside = set_aside_boilerplate(case, events, event_links)
    events, findings = apply_rules(events)
    unconfirmed, confirmed = [], []
    if check_unconfirmed:
        unconfirmed, confirmed = check_unconfirmed_assignments(case, assembly_run.merge_result.candidates)

    timeline = Timeline(
        case_id=case.case_id,
        generated_at=generated_at,
        model=extraction_run.report.model,
        prompt_version=extraction_run.report.prompt_version,
        events=events,
    )
    report = assembly_run.report.model_copy(update={
        "event_links": event_links, "rule_findings": findings, "folded_undated": folded,
        "merged_restatements": restated, "set_aside_boilerplate": set_aside, "found_contradictions": found,
        "unconfirmed_assignments": unconfirmed, "confirmed_assignments": confirmed,
    })
    return AssembledTimeline(timeline, report)
