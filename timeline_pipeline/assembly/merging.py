from dataclasses import dataclass
from datetime import date
from enum import Enum

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.duplicates import (
    PotentialDuplicatePair,
    clean_text,
    find_potential_duplicate_pairs,
)
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.schema import DatePrecision


class MergeBlocker(str, Enum):
    NOT_UNIQUE_GROUNDING = "not_unique_grounding"
    DATE_DISAGREES = "date_disagrees"
    TYPE_DISAGREES = "type_disagrees"
    SUMMARY_DISAGREES = "summary_disagrees"
    EXCERPT_DISAGREES = "excerpt_disagrees"
    AMOUNTS_DISAGREE = "amounts_disagree"
    PEOPLE_DISAGREE = "people_disagree"
    LOCATIONS_DISAGREE = "locations_disagree"
    COMPETING_MATCH = "competing_match"


# passing the policy is still a heuristic, it doesn't prove these are the same event
@dataclass(frozen=True)
class MergedCandidates:
    candidate_indexes: tuple[int, ...]
    candidates: tuple[AssemblyCandidate, ...]


@dataclass(frozen=True)
class PossibleDuplicate:
    pair: PotentialDuplicatePair
    blockers: tuple[MergeBlocker, ...]


@dataclass(frozen=True)
class MergeResult:
    candidates: tuple[AssemblyCandidate, ...]  # all indexes below point into this
    merged: tuple[MergedCandidates, ...]
    possible_duplicates: tuple[PossibleDuplicate, ...]
    separate_indexes: tuple[int, ...]  # every candidate that wasn't merged


def resolved_day(candidate: AssemblyCandidate) -> date | None:
    if candidate.resolved_date.date_precision != DatePrecision.DAY:
        return None
    return candidate.resolved_date.event_date


def cleaned_set(values: list[str]) -> set[str]:
    return {clean_text(value) for value in values}


def merge_blockers(first: AssemblyCandidate, second: AssemblyCandidate) -> list[MergeBlocker]:
    blockers = []

    if first.grounding.status != GroundingStatus.MATCHED or second.grounding.status != GroundingStatus.MATCHED:
        blockers.append(MergeBlocker.NOT_UNIQUE_GROUNDING)

    if resolved_day(first) is None or resolved_day(first) != resolved_day(second):
        blockers.append(MergeBlocker.DATE_DISAGREES)

    if first.event.event_type != second.event.event_type:
        blockers.append(MergeBlocker.TYPE_DISAGREES)

    if clean_text(first.event.summary) != clean_text(second.event.summary):
        blockers.append(MergeBlocker.SUMMARY_DISAGREES)

    if clean_text(first.event.excerpt) != clean_text(second.event.excerpt):
        blockers.append(MergeBlocker.EXCERPT_DISAGREES)

    if set(first.event.amounts) != set(second.event.amounts):
        blockers.append(MergeBlocker.AMOUNTS_DISAGREE)

    if cleaned_set(first.event.people) != cleaned_set(second.event.people):
        blockers.append(MergeBlocker.PEOPLE_DISAGREE)

    if cleaned_set(first.event.locations) != cleaned_set(second.event.locations):
        blockers.append(MergeBlocker.LOCATIONS_DISAGREE)

    return blockers


def connected_components(pairs: list[PotentialDuplicatePair]) -> list[list[int]]:
    neighbors = {}
    for pair in pairs:
        neighbors.setdefault(pair.first_index, []).append(pair.second_index)
        neighbors.setdefault(pair.second_index, []).append(pair.first_index)

    components = []
    seen = set()

    for start in sorted(neighbors):
        if start in seen:
            continue

        seen.add(start)
        component = []
        to_visit = [start]

        while to_visit:
            index = to_visit.pop()
            component.append(index)
            for neighbor in neighbors[index]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    to_visit.append(neighbor)

        components.append(sorted(component))

    return components


def every_member_paired(component: list[int], component_pairs: list[PotentialDuplicatePair]) -> bool:
    size = len(component)
    return len(component_pairs) == size * (size - 1) // 2


def decide_merges(candidates: list[AssemblyCandidate]) -> MergeResult:
    pairs = find_potential_duplicate_pairs(candidates)
    merged = []
    possible_duplicates = []

    for component in connected_components(pairs):
        component_pairs = [pair for pair in pairs if pair.first_index in component]
        pair_blockers = []
        for pair in component_pairs:
            pair_blockers.append(merge_blockers(candidates[pair.first_index], candidates[pair.second_index]))

        if every_member_paired(component, component_pairs) and not any(pair_blockers):
            members = tuple(candidates[index] for index in component)
            merged.append(MergedCandidates(tuple(component), members))
            continue

        # with 3 or more linked candidates, each pair has a rival outside it
        has_competitors = len(component) > 2
        for pair, blockers in zip(component_pairs, pair_blockers):
            if has_competitors:
                blockers.append(MergeBlocker.COMPETING_MATCH)
            possible_duplicates.append(PossibleDuplicate(pair, tuple(blockers)))

    possible_duplicates.sort(key=lambda item: (item.pair.first_index, item.pair.second_index))

    merged_indexes = set()
    for group in merged:
        merged_indexes.update(group.candidate_indexes)

    separate_indexes = []
    for index in range(len(candidates)):
        if index not in merged_indexes:
            separate_indexes.append(index)

    return MergeResult(tuple(candidates), tuple(merged), tuple(possible_duplicates), tuple(separate_indexes))
