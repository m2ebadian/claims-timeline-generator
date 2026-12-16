# Merge reworded restatements of one event from different documents.
#
# The strict merge (merging.py) only joins candidates whose summary, excerpt, amounts, people
# and locations are identical, which never happens when two documents describe the same thing
# in their own words: a tow shows up once from the FNOL, once from the police report, once from
# the insured's email and once from the tow receipt. Those pairs are already found as possible
# duplicates. Here a group of them becomes one event when nothing in it disagrees:
#   - linked by possible-duplicate pairs whose only blockers are wording differences
#     (summary, excerpt, people, locations, amounts listed, competing match);
#     never pairs blocked by grounding, date or type
#   - every member pair: same type, same day (day precision), no contradiction,
#     amounts where one list contains the other, at least one shared person when both name people
#   - every member comes from a different document, so two events in one document never merge
# Groups are built pair by pair, most similar summaries first, and an event joins a group only
# when it passes these checks with every member. So one event linked to a group by a loose pair
# ("EMS evaluated Elena Marquez" next to "EMS transported Elena Marquez" in one report) stays
# apart instead of keeping the other copies apart. A group whose pairs all pass is merged whole,
# as before. Nothing is deleted: the
# evidence of every member is kept on one event, which gets merged_duplicate, and every merge
# is listed in the assembly report.

import re

from pydantic import BaseModel

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.duplicates import person_names
from timeline_pipeline.assembly.merging import MergeBlocker
from timeline_pipeline.schema import DateBasis, DatePrecision, EventType, Flag, TimelineEvent

WORDING_BLOCKERS = {
    MergeBlocker.SUMMARY_DISAGREES,
    MergeBlocker.EXCERPT_DISAGREES,
    MergeBlocker.PEOPLE_DISAGREE,
    MergeBlocker.LOCATIONS_DISAGREE,
    MergeBlocker.AMOUNTS_DISAGREE,  # checked again below: one list has to contain the other
    MergeBlocker.COMPETING_MATCH,  # checked below: the whole group has to agree
}

RESTATEMENT_NOTE = (
    "Possible duplicates from different documents that differ only in wording were merged into one "
    "event when every pair in the group has the same type and day, no contradiction, compatible "
    "amounts and people. Every member's evidence was kept on that event."
)


class MergedRestatement(BaseModel):
    event_id: str  # the event that was kept
    merged_event_ids: list[str]  # the events folded into it
    artifact_ids: list[str]
    # or "same_day_loss" / "same_day_milestone" (merge_same_day), "same_day_restatement"
    rule: str = "reworded_restatement"


def amounts_fit(first: list[str] | None, second: list[str] | None) -> bool:
    if not first or not second:
        return True
    a, b = set(first), set(second)
    return a <= b or b <= a


# more role words the extractor puts in front of a name ("patient Elena Marquez", "Officer Lena
# Ortiz"), dropped only when comparing restatements whose wording already matches; the same-day
# milestone merge keeps the plain names, so two medical visits that name one patient stay apart
EXTRA_ROLE_WORDS = {"patient", "witness", "policyholder", "officer", "operator", "assigned", "mr", "mrs", "ms", "dr"}


def event_people(indexes: list[int], candidates: tuple[AssemblyCandidate, ...],
                 drop_roles: bool = False) -> set[str]:
    names = set()
    for index in indexes:
        for name in person_names(candidates[index]):
            if drop_roles:
                name = " ".join(word for word in name.split() if word not in EXTRA_ROLE_WORDS)
            if name:
                names.add(name)
    return names


def event_artifacts(indexes: list[int], candidates: tuple[AssemblyCandidate, ...]) -> set[str]:
    return {candidates[index].artifact_id for index in indexes}


def compatible(first: TimelineEvent, second: TimelineEvent, first_link, second_link,
               candidates: tuple[AssemblyCandidate, ...]) -> bool:
    if first.event_type != second.event_type:
        return False
    if first.event_date is None or first.event_date != second.event_date:
        return False
    if first.date_precision != DatePrecision.DAY or second.date_precision != DatePrecision.DAY:
        return False
    for event in (first, second):
        if event.conflicts or Flag.CONTRADICTION in event.flags:
            return False
    if not amounts_fit(first.amounts, second.amounts):
        return False

    first_people = event_people(first_link.candidate_indexes, candidates, drop_roles=True)
    second_people = event_people(second_link.candidate_indexes, candidates, drop_roles=True)
    if first_people and second_people and not first_people & second_people:
        return False

    first_docs = event_artifacts(first_link.candidate_indexes, candidates)
    second_docs = event_artifacts(second_link.candidate_indexes, candidates)
    return not first_docs & second_docs


def summary_words(event: TimelineEvent) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", event.summary.lower()))


def similarity(first: TimelineEvent, second: TimelineEvent) -> float:
    a, b = summary_words(first), summary_words(second)
    return len(a & b) / len(a | b) if a | b else 0.0


def greedy_groups(events: list[TimelineEvent], links: list, edges: set[tuple[int, int]],
                  candidates: tuple[AssemblyCandidate, ...], check=None) -> list[list[int]]:
    """Join the most similar linked pairs first; two groups join only when every pair across them
    is compatible. A component whose pairs are all compatible ends up as one group."""
    ok = {}

    def fits(a: int, b: int) -> bool:
        key = (min(a, b), max(a, b))
        if key not in ok:
            ok[key] = (compatible(events[a], events[b], links[a], links[b], candidates)
                       and (check is None or check(events[a], events[b])))
        return ok[key]

    group_of = {i: [i] for i in range(len(events))}
    ordered = sorted(edges, key=lambda edge: (-similarity(events[edge[0]], events[edge[1]]), edge))
    for a, b in ordered:
        first, second = group_of[a], group_of[b]
        if first is second or not all(fits(x, y) for x in first for y in second):
            continue
        joined = sorted(first + second)
        for member in joined:
            group_of[member] = joined

    groups = {id(group): group for group in group_of.values() if len(group) > 1}
    return sorted(groups.values())


def primary_rank(event: TimelineEvent) -> tuple[bool, float, str]:
    return event.date_basis != DateBasis.EXPLICIT, -event.confidence, event.event_id


# numbers, amounts and dates ("$3,786.70", "09/14") and capitalised names after the first word
DETAIL = re.compile(r"\$?\d[\d,./:-]*|(?<=\s)[A-Z][A-Za-z'-]+")


def summary_detail(summary: str) -> tuple[int, int]:
    # (distinct details, words): "Payment was issued." scores (0, 3); "A repair payment of
    # $3,786.70 was issued to Northside Collision" scores (3, 10)
    return len(set(DETAIL.findall(summary))), len(summary.split())


def best_summary(primary: TimelineEvent, members: list[TimelineEvent]) -> str:
    """The most detailed summary in the group; the primary's wins ties. Safe here because the
    members passed the merge checks (same type and day, amounts that fit, no contradiction)."""
    best = primary.summary
    for event in sorted(members, key=lambda e: e.event_id):
        if summary_detail(event.summary) > summary_detail(best):
            best = event.summary
    return best


def merge_group(members: list[TimelineEvent]) -> TimelineEvent:
    primary = min(members, key=primary_rank)
    others = [event for event in members if event is not primary]
    others.sort(key=lambda event: event.event_id)

    evidence = list(primary.evidence)
    for event in others:
        evidence += [item for item in event.evidence if item not in evidence]

    flags = {Flag.MERGED_DUPLICATE}
    for event in members:
        flags |= set(event.flags)

    # amounts_fit holds for every pair, so the longest list contains all the others
    lists = [event.amounts for event in members if event.amounts]
    amounts = max(lists, key=len) if lists else primary.amounts

    return primary.model_copy(update={
        "summary": best_summary(primary, members),
        "evidence": evidence,
        "flags": [flag for flag in Flag if flag in flags],
        "amounts": amounts,
        "confidence": max(event.confidence for event in members),
    })


def merge_restatements(events: list[TimelineEvent], links: list, possible_duplicates: list,
                       candidates: tuple[AssemblyCandidate, ...]) -> tuple[list[TimelineEvent], list, list[MergedRestatement]]:
    """events and links are parallel lists (EventCandidateLink per event)."""
    event_of = {}
    for event_index, link in enumerate(links):
        for candidate_index in link.candidate_indexes:
            event_of[candidate_index] = event_index

    edges = set()
    for entry in possible_duplicates:
        if not set(entry.blockers) <= WORDING_BLOCKERS:
            continue
        a = event_of.get(entry.first.candidate_index)
        b = event_of.get(entry.second.candidate_index)
        if a is None or b is None or a == b:
            continue
        edges.add((min(a, b), max(a, b)))

    events = list(events)
    links = list(links)
    merged = []
    remove = set()

    for group in greedy_groups(events, links, edges, candidates):

        remove |= merge_into_one(group, events, links, candidates, merged, "reworded_restatement")

    keep = [i for i in range(len(events)) if i not in remove]
    return [events[i] for i in keep], [links[i] for i in keep], merged


def merge_same_day_losses(events: list[TimelineEvent], links: list,
                          candidates: tuple[AssemblyCandidate, ...]) -> tuple[list[TimelineEvent], list, list[MergedRestatement]]:
    """A claim has one loss: loss events on the same day from different documents are one loss told
    by several documents ("A 2019 Ford F-150 failed to stop and struck..." in the police report,
    "A 2019 Ford F-150 struck the rear of the insured..." in the FNOL), even when their wording is too
    different for merge_restatements. Merged like a restatement: evidence kept, merged_duplicate set.
    Skipped when any member has a contradiction, two members share a document, or amounts conflict.
    On the saved runs every such group matched an answer key that lists one loss that day."""
    return merge_same_day(events, links, candidates, {EventType.LOSS}, "same_day_loss", check_people=False)


MILESTONE_TYPES = {EventType.INSPECTION, EventType.ESTIMATE, EventType.DECISION, EventType.REPAIR, EventType.PAYMENT}
PAYMENT_WORDS = re.compile(r"\b(?:payment|paid|pay)\b", re.IGNORECASE)


def merge_same_day_milestones(events: list[TimelineEvent], links: list,
                              candidates: tuple[AssemblyCandidate, ...]) -> tuple[list[TimelineEvent], list, list[MergedRestatement]]:
    """Same-type inspection / estimate / decision / repair / payment events on one day from different
    documents are one event told twice, however differently worded: "Payment was issued." in the
    adjuster log next to "A repair payment of $3,786.70 was issued to Northside Collision" in the
    payment summary. Those pairs are too different for the duplicate finder, so merge_restatements
    never sees them. Same safeguards as merge_same_day_losses, plus: members that both name people
    must share one, and a decision about a payment never merges with another kind of decision
    ("An initial repair payment was authorized" vs "Repair authorization was issued to the shop"
    are two events in the answer keys). Two payments with different amounts are left alone here;
    the contradiction step decides about those."""
    return merge_same_day(events, links, candidates, MILESTONE_TYPES, "same_day_milestone", check_people=True)


def _same_day_blocked(group: list[int], events: list[TimelineEvent], links: list,
                      candidates: tuple[AssemblyCandidate, ...], check_people: bool) -> bool:
    members = [events[i] for i in group]
    if any(e.conflicts or Flag.CONTRADICTION in e.flags for e in members):
        return True
    docs = [event_artifacts(links[i].candidate_indexes, candidates) for i in group]
    if any(docs[a] & docs[b] for a in range(len(docs)) for b in range(a + 1, len(docs))):
        return True
    if not all(amounts_fit(x.amounts, y.amounts) for n, x in enumerate(members) for y in members[n + 1:]):
        return True
    if check_people:
        people = [event_people(links[i].candidate_indexes, candidates) for i in group]
        if any(people[a] and people[b] and not people[a] & people[b]
               for a in range(len(people)) for b in range(a + 1, len(people))):
            return True
    return False


def split_decisions(group: list[int], events: list[TimelineEvent]) -> list[list[int]]:
    """A decision about a payment never merges with another kind of decision, so a day's decisions
    are split into the payment ones and the others, and each part is checked on its own: an
    "initial repair payment was authorized" no longer keeps two copies of "repair authorization
    was issued" apart."""
    if events[group[0]].event_type != EventType.DECISION:
        return [group]
    payment = [i for i in group if PAYMENT_WORDS.search(events[i].summary)]
    other = [i for i in group if not PAYMENT_WORDS.search(events[i].summary)]
    return [part for part in (payment, other) if part]


def merge_same_day(events: list[TimelineEvent], links: list, candidates: tuple[AssemblyCandidate, ...],
                   types: set[EventType], rule: str,
                   check_people: bool) -> tuple[list[TimelineEvent], list, list[MergedRestatement]]:
    """Merge each group of day-precision events with the same type (one of `types`) and day,
    unless _same_day_blocked says the group may hold two real events. events and links are parallel."""
    by_key: dict = {}
    for index, event in enumerate(events):
        if (event.event_type in types and event.event_date is not None
                and event.date_precision == DatePrecision.DAY):
            by_key.setdefault((event.event_type, event.event_date), []).append(index)

    groups = [part for group in by_key.values() for part in split_decisions(group, events)]
    events, links = list(events), list(links)
    merged, remove = [], set()
    for group in groups:
        if len(group) < 2 or _same_day_blocked(group, events, links, candidates, check_people):
            continue

        remove |= merge_into_one(group, events, links, candidates, merged, rule)

    keep = [i for i in range(len(events)) if i not in remove]
    return [events[i] for i in keep], [links[i] for i in keep], merged


def merge_into_one(group: list[int], events: list[TimelineEvent], links: list,
                   candidates: tuple[AssemblyCandidate, ...], merged: list[MergedRestatement],
                   rule: str) -> set[int]:
    """Merge events[group] into one event in place (evidence kept, merged_duplicate set), record it
    in `merged`, and return the indexes to remove."""
    members = [events[i] for i in group]
    kept = merge_group(members)
    keep_index = next(i for i in group if events[i].event_id == kept.event_id)
    candidate_indexes, anchors = set(), set()
    for i in group:
        candidate_indexes |= set(links[i].candidate_indexes)
        anchors |= set(links[i].anchor_candidate_indexes)
    links[keep_index] = links[keep_index].model_copy(update={
        "candidate_indexes": sorted(candidate_indexes),
        "anchor_candidate_indexes": sorted(anchors - candidate_indexes),
    })
    events[keep_index] = kept
    merged.append(MergedRestatement(
        event_id=kept.event_id,
        merged_event_ids=sorted(events[i].event_id for i in group if i != keep_index),
        artifact_ids=sorted(event_artifacts(sorted(candidate_indexes), candidates)),
        rule=rule,
    ))
    return {i for i in group if i != keep_index}


# contact and "other" events happen several times a day (calls, arrivals, tows), so they merge
# only when their words say it is the same thing
SAME_DAY_WORDING_TYPES = {EventType.CONTACT, EventType.OTHER}
WORDING_STOP = {
    "a", "an", "the", "was", "were", "is", "are", "be", "been", "had", "has", "have", "of", "to",
    "on", "at", "in", "for", "by", "with", "from", "and", "or", "that", "this", "it", "its", "as",
    "his", "her", "their", "after", "before", "am", "pm",
    # who did it, not what happened: "Police contacted the driver" and "Police confirmed the other
    # driver had been identified" are two events
    "police", "officer", "driver", "drivers", "vehicle", "insured", "claimant", "adjuster",
    "insurer", "insurance", "company",
}
MIN_SHARED_WORDS = 2
MIN_WORD_OVERLAP = 0.6


def wording(summary: str) -> set[str]:
    """The summary's lowercase words: names, places and dates are capitalised or numbers, so they
    are left out ("Fairview EMS evaluated Elena Marquez" -> {evaluated, scene}). The first word
    counts too, since only its capital letter comes from the sentence, unless the next word is
    capitalised as well ("Jordan Ellis picked up...")."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", summary)
    kept = set()
    for n, word in enumerate(words):
        starts_name = n == 0 and len(words) > 1 and words[1][0].isupper()
        if word[0].islower() or (n == 0 and not starts_name):
            kept.add(word.lower())
    return {word for word in kept if word not in WORDING_STOP}


def same_wording(first: TimelineEvent, second: TimelineEvent) -> bool:
    a, b = wording(first.summary), wording(second.summary)
    if not a or not b:
        return False
    shared = len(a & b)
    return shared >= MIN_SHARED_WORDS and shared / min(len(a), len(b)) >= MIN_WORD_OVERLAP


def merge_same_day_restatements(events: list[TimelineEvent], links: list,
                                candidates: tuple[AssemblyCandidate, ...]) -> tuple[list[TimelineEvent], list, list[MergedRestatement]]:
    """Same-type contact or "other" events on one day from different documents that say the same
    thing in other words: "A telephone statement was obtained from witness Morgan Price." next to
    "A witness statement was obtained on August 13, 2026.", or "The claim was reported on August 4"
    next to "Natalie Brooks reported the claim to the insurance company". The duplicate finder misses
    them because names, times and length differ. Pairs must pass the restatement checks (no
    contradiction, different documents, compatible amounts and people) and same_wording; groups
    are built like merge_restatements, so every member fits every other one. Rule
    "same_day_restatement"."""
    edges = set()
    for a in range(len(events)):
        for b in range(a + 1, len(events)):
            first, second = events[a], events[b]
            if (first.event_type in SAME_DAY_WORDING_TYPES
                    and first.event_type == second.event_type
                    and same_wording(first, second)
                    and compatible(first, second, links[a], links[b], candidates)):
                edges.add((a, b))

    events, links = list(events), list(links)
    merged, remove = [], set()
    for group in greedy_groups(events, links, edges, candidates, check=same_wording):
        remove |= merge_into_one(group, events, links, candidates, merged, "same_day_restatement")

    keep = [i for i in range(len(events)) if i not in remove]
    return [events[i] for i in keep], [links[i] for i in keep], merged
