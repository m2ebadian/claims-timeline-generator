# Set aside undated template sentences that the packet repeats across documents.
#
# Synthetic packets append the same filing notes to many documents ("Documentation received
# and filed.", "File reviewed by assigned claims handler."). The model turns each copy into an
# undated event, so a case gets a pile of identical undated "events" that aren't claim events.
# An undated event is set aside when all of these hold:
#   - no event date, no date wording, no amounts, no conflicts, and it isn't a loss
#     (an undated loss restatement still says what happened)
#   - its excerpt appears word for word (ignoring case, punctuation and spacing) in at least
#     MIN_DOCUMENTS documents of the case, which a real one-off event wouldn't
# Spacing is ignored because packet PDFs wrap lines inside words, each document in another
# place: "Documentation re" + line break + "ceived and filed." in one, "Documenta" + line break +
# "tion received and filed." in the next. On Level 3 those 18 copies used to stay in the timeline.
# Set-aside events leave the timeline but are listed in the assembly report with their
# evidence, so nothing is lost.

import re

from pydantic import BaseModel

from timeline_pipeline.schema import Case, EventType, Evidence, TimelineEvent

MIN_DOCUMENTS = 2
MIN_EXCERPT_CHARS = 15  # very short excerpts ("Approved.") repeat by chance

BOILERPLATE_NOTE = (
    "Undated events whose excerpt is a template sentence repeated word for word in several "
    "documents of the case were set aside (not shown in the timeline). Loss events, events with "
    "date wording, amounts or conflicts are never set aside."
)


class SetAsideEvent(BaseModel):
    event_id: str
    event_type: EventType
    summary: str
    excerpt: str
    evidence: list[Evidence]
    documents_with_excerpt: int


def normalize(text: str) -> str:
    """Letters, digits and $ only, so a line break inside a word doesn't matter."""
    return re.sub(r"[^a-z0-9$]+", "", text.lower())


def is_boilerplate(event: TimelineEvent, texts: list[str]) -> int:
    """How many documents repeat the event's excerpt; 0 when it can't be boilerplate."""
    if event.event_date is not None or event.date_text or event.amounts or event.conflicts:
        return 0
    if event.event_type == EventType.LOSS:
        return 0
    excerpt = normalize(event.source_excerpt or "")
    if len(excerpt) < MIN_EXCERPT_CHARS:
        return 0
    count = sum(1 for text in texts if excerpt in text)
    return count if count >= MIN_DOCUMENTS else 0


def set_aside_boilerplate(case: Case, events: list[TimelineEvent],
                          links: list) -> tuple[list[TimelineEvent], list, list[SetAsideEvent]]:
    """events and links are parallel lists (EventCandidateLink per event)."""
    texts = [normalize(artifact.text) for artifact in case.artifacts]
    kept_events, kept_links, set_aside = [], [], []

    for event, link in zip(events, links, strict=True):
        documents = is_boilerplate(event, texts)
        if documents:
            set_aside.append(SetAsideEvent(
                event_id=event.event_id, event_type=event.event_type, summary=event.summary,
                excerpt=event.source_excerpt or "", evidence=list(event.evidence),
                documents_with_excerpt=documents,
            ))
        else:
            kept_events.append(event)
            kept_links.append(link)

    return kept_events, kept_links, set_aside
