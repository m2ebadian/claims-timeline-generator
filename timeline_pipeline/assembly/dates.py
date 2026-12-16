from dataclasses import dataclass
from datetime import date

from timeline_pipeline.extraction.dates import ResolvedDate, resolve_extraction
from timeline_pipeline.schema import ArtifactExtraction, ExtractedEvent, Flag


@dataclass(frozen=True)
class DatedEvent:
    event: ExtractedEvent
    resolved_date: ResolvedDate
    artifact_date: date | None
    flags: tuple[Flag, ...]


def date_flags(event_date: date | None, artifact_date: date | None) -> tuple[Flag, ...]:
    flags = []

    if event_date is None:
        flags.append(Flag.UNDATED)

    if artifact_date is None:
        flags.append(Flag.MISSING_ARTIFACT_DATE)

    return tuple(flags)


def resolve_event_dates(extraction: ArtifactExtraction) -> list[DatedEvent]:
    artifact_date = extraction.artifact_date
    resolved_dates = resolve_extraction(extraction)
    dated_events = []

    for event, resolved_date in zip(extraction.events, resolved_dates, strict=True):
        flags = date_flags(resolved_date.event_date, artifact_date)
        dated_events.append(DatedEvent(event, resolved_date, artifact_date, flags))

    return dated_events
