"""Relative date resolution in Python, never in the model.

The extractor returns an offset and an anchor; this module turns that into a
calendar date when the anchor is the document date. Anchors that point at another
event or document are left unresolved for assembly (SG-4), which is the only
place that can see more than one artifact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from timeline_pipeline.schema import (
    ArtifactExtraction,
    DateBasis,
    DatePrecision,
    ExtractedEvent,
)

# a guard against a model inventing a date decades away
MAX_OFFSET_DAYS = 3650

ARTIFACT_DATE_ANCHORS = frozenset({
    "artifact_date",
    "artifact date",
    "document_date",
    "document date",
    "this_document",
    "this document",
    "the_document",
    "the document",
})

# phrases that don't point at one day, even if the model gave an offset for them
VAGUE_DATE_TEXT = re.compile(
    r"\b(?:months?|years?|(?:last|past|previous|prior|next|this)\s+week"
    r"|recently|few|several|couple|about|around|approximately|roughly)\b",
    re.IGNORECASE,
)


# The prompt gives a day and month with no year the year of the document. A January letter
# about "December 28" then lands eleven months after the letter: it was the year before.
# Past this many days after the document date, a date whose year isn't written moves back a year.
YEARLESS_FUTURE_DAYS = 183
WRITTEN_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)|'\d{2}\b|\d{1,2}[/.-]\d{1,2}[/.-]\d{2}(?!\d)")


def _year_written(event: ExtractedEvent) -> bool:
    """True when the date text (or, without one, the excerpt) writes a year, so the date isn't guessed."""
    text = event.date_text or event.excerpt
    return WRITTEN_YEAR.search(text) is not None


def _year_before(day: date) -> date | None:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February has no copy in the year before
        return None


# "3 business days after", "five working days ago": the prompt asks for the number of those days,
# so they are counted as weekdays. Public holidays are not known, so they still count.
BUSINESS_DAYS = re.compile(r"\b(?:business|working|work)[\s-]+days?\b", re.IGNORECASE)


def add_business_days(start: date, count: int) -> date:
    """start moved by `count` weekdays (Monday-Friday); negative counts go back."""
    step = timedelta(days=1 if count >= 0 else -1)
    day, remaining = start, abs(count)
    while remaining:
        day += step
        if day.weekday() < 5:
            remaining -= 1
    return day


def _business_days(date_text: str | None) -> bool:
    return date_text is not None and BUSINESS_DAYS.search(date_text) is not None


@dataclass(frozen=True)
class ResolvedDate:
    index: int
    event_date: date | None
    date_precision: DatePrecision
    date_basis: DateBasis
    resolved: bool
    reason: str | None = None
    year_guessed: bool = False  # the text gave no year and the guessed one put the event in the future


def _artifact_anchor(anchor: str) -> bool:
    normalized = " ".join(anchor.strip().lower().replace("-", " ").replace("_", " ").split())
    return normalized in ARTIFACT_DATE_ANCHORS or normalized.replace(" ", "_") in ARTIFACT_DATE_ANCHORS


def _vague_date_text(date_text: str | None) -> bool:
    return date_text is not None and VAGUE_DATE_TEXT.search(date_text) is not None


def resolve_event(
    index: int,
    event: ExtractedEvent,
    artifact_date: date | None,
) -> ResolvedDate:
    if event.date_basis == DateBasis.RELATIVE:
        relative = event.relative
        if relative is None:  # schema already rejects this; kept for hand-built events
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                "relative date without an offset")
        if abs(relative.offset_days) > MAX_OFFSET_DAYS:
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                f"offset of {relative.offset_days} days is out of range")
        if not _artifact_anchor(relative.anchor):
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                f"anchor is not the document date: {relative.anchor!r} (cross-artifact, SG-4)")
        if event.date_precision != DatePrecision.DAY or _vague_date_text(event.date_text):
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                f"relative date is not an exact day: {event.date_text!r}")
        if artifact_date is None:
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                "the document has no artifact_date to anchor the offset")
        try:
            if _business_days(event.date_text):
                resolved = add_business_days(artifact_date, relative.offset_days)
            else:
                resolved = artifact_date + timedelta(days=relative.offset_days)
        except OverflowError:
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                f"offset of {relative.offset_days} days from {artifact_date} "
                                "is outside the supported date range")
        return ResolvedDate(index, resolved, DatePrecision.DAY, event.date_basis, True)

    if event.event_date is None:
        if _vague_date_text(event.date_text):
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                f"relative date is not an exact day: {event.date_text!r}")
        return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                            "the text states no calendar date for this event")
    if (
        artifact_date is not None
        and (event.event_date - artifact_date).days > YEARLESS_FUTURE_DAYS
        and not _year_written(event)
    ):
        earlier = _year_before(event.event_date)
        if earlier is None:
            return ResolvedDate(index, None, DatePrecision.UNKNOWN, event.date_basis, False,
                                f"{event.event_date} has no year in the text and lands "
                                f"{(event.event_date - artifact_date).days} days after the document date",
                                year_guessed=True)
        return ResolvedDate(index, earlier, event.date_precision, event.date_basis, True,
                            f"no year in the text and {event.event_date} lands after the document "
                            f"date {artifact_date}, so the year before is used",
                            year_guessed=True)
    return ResolvedDate(index, event.event_date, event.date_precision, event.date_basis, True)


def resolve_extraction(
    extraction: ArtifactExtraction,
    artifact_date: date | None = None,
) -> tuple[ResolvedDate, ...]:
    anchor = artifact_date if artifact_date is not None else extraction.artifact_date
    return tuple(
        resolve_event(index, event, anchor)
        for index, event in enumerate(extraction.events)
    )
