import re
from dataclasses import dataclass
from enum import Enum

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.schema import DatePrecision


class DuplicateSignal(str, Enum):
    SAME_EXCERPT = "same_excerpt"
    SAME_AMOUNTS = "same_amounts"
    SIMILAR_TEXT = "similar_text"
    SHARED_PERSON = "shared_person"
    SHARED_LOCATION = "shared_location"
    SHARED_AMOUNT = "shared_amount"


# provisional numbers, picked by looking at one real claim
MIN_SHARED_WORDS = 3
STRONG_WORD_OVERLAP = 0.6
WORD_OVERLAP_WITH_CONTEXT = 0.5

STOP_WORDS = {
    "the", "and", "was", "were", "for", "with", "that", "this", "from", "have", "has", "had",
    "are", "his", "her", "their", "its", "who", "which", "after", "before", "under", "into",
    "than", "then", "been", "being", "you", "your", "our", "they", "them", "not", "but", "all",
    "any", "also", "about", "per", "yet",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december",
}
ROLE_WORDS = {"insured", "driver", "adjuster", "customer", "renter", "claimant", "owner"}
WORD_ENDINGS = ("ing", "ed", "es", "al", "s", "e")
NEGATION_WORDS = {"not", "no", "never", "cannot"}


# being in the same group only means "might be a duplicate", it is not approval to merge
@dataclass(frozen=True)
class CandidateGroup:
    candidates: tuple[AssemblyCandidate, ...]
    signals: tuple[DuplicateSignal, ...]  # empty when the group is one candidate


@dataclass(frozen=True)
class PotentialDuplicatePair:
    first_index: int  # always the smaller index in the input list
    second_index: int
    signals: tuple[DuplicateSignal, ...]


def can_be_compared(candidate: AssemblyCandidate) -> bool:
    if candidate.resolved_date.event_date is None:
        return False

    if candidate.resolved_date.date_precision != DatePrecision.DAY:
        return False

    # ambiguous is fine, the text is in the document
    return candidate.grounding.status in (GroundingStatus.MATCHED, GroundingStatus.AMBIGUOUS)


def clean_text(text: str) -> str:
    return " ".join(text.casefold().split())


def amounts_conflict(first: AssemblyCandidate, second: AssemblyCandidate) -> bool:
    first_amounts = set(first.event.amounts)
    second_amounts = set(second.event.amounts)
    return bool(first_amounts and second_amounts and first_amounts != second_amounts)


def people_conflict(first: AssemblyCandidate, second: AssemblyCandidate) -> bool:
    first_people = {clean_text(person) for person in first.event.people}
    second_people = {clean_text(person) for person in second.event.people}
    return bool(first_people and second_people and not first_people & second_people)


def is_comparable_pair(first: AssemblyCandidate, second: AssemblyCandidate) -> bool:
    if not can_be_compared(first) or not can_be_compared(second):
        return False

    if first.artifact_id == second.artifact_id:
        return False

    if first.resolved_date.event_date != second.resolved_date.event_date:
        return False

    return first.event.event_type == second.event.event_type


def duplicate_signals(first: AssemblyCandidate, second: AssemblyCandidate) -> list[DuplicateSignal]:
    if not is_comparable_pair(first, second):
        return []

    if amounts_conflict(first, second) or people_conflict(first, second):
        return []

    if clean_text(first.event.excerpt) != clean_text(second.event.excerpt):
        return []

    signals = [DuplicateSignal.SAME_EXCERPT]

    # matching amounts only back up a pair, two separate payments can be for the same amount
    if first.event.amounts and set(first.event.amounts) == set(second.event.amounts):
        signals.append(DuplicateSignal.SAME_AMOUNTS)

    return signals


def stem_word(word: str) -> str:
    for ending in WORD_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[:-len(ending)]
    return word


def letters_only(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def content_words(text: str, skip: set[str]) -> set[str]:
    words = set()
    for word in letters_only(text):
        if len(word) > 2 and word not in STOP_WORDS and word not in skip:
            words.add(stem_word(word))
    return words


def people_words(candidate: AssemblyCandidate) -> set[str]:
    words = set()
    for person in candidate.event.people:
        words.update(letters_only(person))
    return words


def person_names(candidate: AssemblyCandidate) -> set[str]:
    # "insured Jordan Ellis" and "driver Jordan Ellis" are the same person
    names = set()
    for person in candidate.event.people:
        words = [word for word in letters_only(person) if word not in ROLE_WORDS]
        names.add(" ".join(words))
    return names


def context_signals(first: AssemblyCandidate, second: AssemblyCandidate) -> list[DuplicateSignal]:
    signals = []

    if person_names(first) & person_names(second):
        signals.append(DuplicateSignal.SHARED_PERSON)

    first_locations = {clean_text(place) for place in first.event.locations}
    second_locations = {clean_text(place) for place in second.event.locations}
    if first_locations & second_locations:
        signals.append(DuplicateSignal.SHARED_LOCATION)

    first_amounts = set(first.event.amounts)
    second_amounts = set(second.event.amounts)
    if first_amounts and first_amounts == second_amounts:
        signals.append(DuplicateSignal.SAME_AMOUNTS)
    elif first_amounts & second_amounts:
        signals.append(DuplicateSignal.SHARED_AMOUNT)

    return signals


def is_negation(word: str) -> bool:
    return word in NEGATION_WORDS or word.endswith("n't") or word.endswith("n’t")


def negated_and_plain_words(text: str) -> tuple[set[str], set[str]]:
    # "no." is short for number, as in "Claim No. 12"
    words = re.findall(r"[a-z]+(?:['’]t)?", re.sub(r"\bno\.", " ", text.lower()))
    negated = set()
    plain = set()
    negate_next = False

    for word in words:
        if is_negation(word):
            negate_next = True
        elif len(word) > 2 and word not in STOP_WORDS:
            if negate_next:
                negated.add(stem_word(word))
            else:
                plain.add(stem_word(word))
            negate_next = False

    return negated, plain


def negation_disagrees(first_text: str, second_text: str) -> bool:
    # only the same word counts, so "no injury" on one side can't block a reworded pair
    first_negated, first_plain = negated_and_plain_words(first_text)
    second_negated, second_plain = negated_and_plain_words(second_text)
    return bool(first_negated & second_plain or second_negated & first_plain)


def similar_text_signals(first: AssemblyCandidate, second: AssemblyCandidate) -> list[DuplicateSignal]:
    # amount lists can mix payments and deductibles, so only "nothing in common" counts as different
    first_amounts = set(first.event.amounts)
    second_amounts = set(second.event.amounts)
    if first_amounts and second_amounts and not first_amounts & second_amounts:
        return []

    # names are left out so one shared person can't make two events look alike
    skip = people_words(first) | people_words(second)
    first_text = first.event.excerpt
    second_text = second.event.excerpt

    # an identical summary could just be a template, so then only the excerpts count
    if clean_text(first.event.summary) != clean_text(second.event.summary):
        first_text = first_text + " " + first.event.summary
        second_text = second_text + " " + second.event.summary

    if negation_disagrees(first_text, second_text):
        return []

    first_words = content_words(first_text, skip)
    second_words = content_words(second_text, skip)
    shared = first_words & second_words

    if len(shared) < MIN_SHARED_WORDS:
        return []

    overlap = len(shared) / min(len(first_words), len(second_words))
    context = context_signals(first, second)

    if overlap >= STRONG_WORD_OVERLAP or (overlap >= WORD_OVERLAP_WITH_CONTEXT and context):
        return [DuplicateSignal.SIMILAR_TEXT] + context

    return []


def discovery_signals(first: AssemblyCandidate, second: AssemblyCandidate) -> list[DuplicateSignal]:
    signals = duplicate_signals(first, second)
    if signals:
        return signals

    if not is_comparable_pair(first, second):
        return []

    return similar_text_signals(first, second)


def signals_with_group(candidate: AssemblyCandidate, group: list[AssemblyCandidate]) -> list[DuplicateSignal]:
    # has to pair up with every member, otherwise A~B and B~C would pull in C
    all_signals = []

    for member in group:
        signals = duplicate_signals(member, candidate)
        if not signals:
            return []
        all_signals.extend(signals)

    return all_signals


def add_unique_signals(existing: list[DuplicateSignal], new: list[DuplicateSignal]) -> None:
    for signal in new:
        if signal not in existing:
            existing.append(signal)


def group_potential_duplicates(candidates: list[AssemblyCandidate]) -> list[CandidateGroup]:
    groups = []
    group_signals = []

    for candidate in candidates:
        placed = False

        for index, group in enumerate(groups):
            signals = signals_with_group(candidate, group)
            if signals:
                group.append(candidate)
                add_unique_signals(group_signals[index], signals)
                placed = True
                break

        if not placed:
            groups.append([candidate])
            group_signals.append([])

    result = []
    for group, signals in zip(groups, group_signals):
        result.append(CandidateGroup(tuple(group), tuple(signals)))

    return result


def find_potential_duplicate_pairs(candidates: list[AssemblyCandidate]) -> list[PotentialDuplicatePair]:
    pairs = []

    for first_index in range(len(candidates)):
        for second_index in range(first_index + 1, len(candidates)):
            signals = discovery_signals(candidates[first_index], candidates[second_index])
            if signals:
                pairs.append(PotentialDuplicatePair(first_index, second_index, tuple(signals)))

    return pairs
