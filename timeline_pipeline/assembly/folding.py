# Fold undated restatements into the one dated event they describe.
#
# Documents often restate a fact without a date ("The loss was a parking lot sideswipe.")
# next to the document that dates it. Kept separate, every restatement becomes its own
# undated event. Here an undated event with no date wording at all joins a dated event when
# the match is unambiguous:
#   - same event type, and
#   - loss: the case has exactly one dated loss event (a claim has one loss), or
#   - any other type: exactly one dated event of that type shares enough wording, measured on
#     summary + excerpt, or (only when that finds none) on the summaries alone. An excerpt drags in the rest of its sentence,
#     which kept "Repairs were completed." from matching "Repairs were completed on September 22";
#     the summary check finds those. For contact and other events it also needs a shared word
#     that says what happened (not a name, a place, or vehicle / insured / police...), so
#     "picked up from Lansing Collision Center" doesn't match a tow to the same shop. Words about
#     the paperwork ("included in the claim investigation") don't count there.
# Nothing is deleted: the restatement's evidence is added to the dated event, which gets
# merged_duplicate, and every fold is listed in the assembly report.

import re

from pydantic import BaseModel

from timeline_pipeline.assembly.duplicates import content_words
from timeline_pipeline.schema import EventType, Flag, TimelineEvent

MIN_SHARED_WORDS = 2
MIN_OVERLAP = 0.5  # share of the restatement's content words found in the dated event
ACTION_CHECKED_TYPES = {EventType.CONTACT, EventType.OTHER}
FILING_WORDS = {"included", "include", "claim", "claims", "investigation", "file", "filed",
                "documented", "noted", "record", "records"}
# who or what it happened to, not what happened
ACTOR_WORDS = FILING_WORDS | {"vehicle", "vehicles", "car", "insured", "claimant", "driver", "drivers",
                              "police", "officer", "adjuster", "insurer", "shop", "customer", "owner"}

FOLD_NOTE = (
    "Undated events with no date wording were folded into the single dated event of the same type "
    "they restate (for loss: the case's only dated loss; otherwise: clear word overlap). Their evidence "
    "was kept on that event. Ambiguous cases were left in the undated bucket."
)


class FoldedEvent(BaseModel):
    folded_event_id: str
    into_event_id: str
    event_type: EventType
    reason: str


def words(event: TimelineEvent) -> set[str]:
    return content_words(f"{event.summary} {event.source_excerpt or ''}", set())


def can_fold(event: TimelineEvent) -> bool:
    return (event.event_date is None and not event.date_text and not event.conflicts
            and Flag.CONTRADICTION not in event.flags)


def action_words(event: TimelineEvent) -> set[str]:
    """The summary's words without names and places (capitalised words after the first) or actors."""
    tokens = re.findall(r"[A-Za-z0-9$][A-Za-z0-9$',.-]*", event.summary)
    kept = " ".join(word for n, word in enumerate(tokens) if n == 0 or not word[0].isupper())
    return content_words(kept, ACTOR_WORDS)


def overlap_ratio(shared: set[str], own: set[str]) -> float:
    if len(shared) < MIN_SHARED_WORDS or not own:
        return 0.0
    return len(shared) / len(own)


def summary_overlap(restatement: TimelineEvent, dated: TimelineEvent) -> float:
    """overlap on the summaries alone; contact and other events must share an action word too."""
    if restatement.event_type in ACTION_CHECKED_TYPES and not action_words(restatement) & action_words(dated):
        return 0.0
    own = content_words(restatement.summary, FILING_WORDS)
    shared = own & content_words(dated.summary, FILING_WORDS)
    return overlap_ratio(shared, own)


def overlap(restatement: TimelineEvent, dated: TimelineEvent) -> float:
    own = words(restatement)
    shared = own & words(dated)
    return overlap_ratio(shared, own)


def find_target(event: TimelineEvent, dated: list[int], events: list[TimelineEvent]) -> tuple[int | None, str]:
    same_type = [i for i in dated if events[i].event_type == event.event_type]
    if event.event_type == EventType.LOSS:
        if len(same_type) == 1:
            return same_type[0], "the case has one dated loss event"
        return None, ""

    close = [i for i in same_type if overlap(event, events[i]) >= MIN_OVERLAP]
    if len(close) == 1:
        return close[0], f"the only dated {event.event_type.value} event with matching wording"
    if close:  # several match: ambiguous, the summary check mustn't pick one
        return None, ""
    close = [i for i in same_type if summary_overlap(event, events[i]) >= MIN_OVERLAP]
    if len(close) == 1:
        return close[0], f"the only dated {event.event_type.value} event whose summary matches"
    return None, ""


def fold_undated(events: list[TimelineEvent], links: list) -> tuple[list[TimelineEvent], list, list[FoldedEvent]]:
    """events and links are parallel lists (EventCandidateLink per event)."""
    dated = [i for i, event in enumerate(events) if event.event_date is not None]
    events = list(events)
    links = list(links)
    folded = []
    remove = set()

    for index, event in enumerate(list(events)):
        if not can_fold(event):
            continue
        target, reason = find_target(event, dated, events)
        if target is None:
            continue

        into = events[target]
        evidence = list(into.evidence) + [e for e in event.evidence if e not in into.evidence]
        flags = set(into.flags) | {Flag.MERGED_DUPLICATE}
        events[target] = into.model_copy(update={
            "evidence": evidence,
            "flags": [flag for flag in Flag if flag in flags],
        })
        links[target] = links[target].model_copy(update={
            "candidate_indexes": sorted(set(links[target].candidate_indexes) | set(links[index].candidate_indexes)),
        })
        folded.append(FoldedEvent(folded_event_id=event.event_id, into_event_id=into.event_id,
                                  event_type=event.event_type, reason=reason))
        remove.add(index)

    keep = [i for i in range(len(events)) if i not in remove]
    return [events[i] for i in keep], [links[i] for i in keep], folded
