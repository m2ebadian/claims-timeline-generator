# Models for how the backend saves cases. Pipeline models are in timeline_pipeline.schema

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from timeline_pipeline.ingest.report import IngestionReport
from timeline_pipeline.run_report import RunReport
from timeline_pipeline.schema import Case, Timeline

DEFAULT_TITLE = "Untitled case"
MAX_TITLE_CHARS = 120  # API and UI use the same limit for case names


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class StoredFile(BaseModel):
    artifact_id: str
    filename: str
    size_bytes: int = Field(ge=0)
    sha256: str
    has_header: bool | None = None  # CSV: first row is column names; None = not said (older uploads too)


class CaseRecord(BaseModel):
    # version of this storage file, not the pipeline SCHEMA_VERSION.
    # title, created_at and excluded have defaults, so older case.json files still load
    schema_version: Literal[1] = 1
    title: str = DEFAULT_TITLE
    created_at: datetime = Field(default_factory=now_utc)
    case: Case
    uploads: list[StoredFile] = []
    reports: list[IngestionReport] = []
    excluded: list[str] = []  # artifact ids the reviewer left out of the next run
    # SG-14: fingerprint of the case version last indexed in Pinecone for questions (None: never)
    indexed_fingerprint: str | None = None


class SavedRun(BaseModel):
    # the latest pipeline run for a case, saved next to case.json
    timeline: Timeline
    run_report: RunReport | None = None  # imported runs may not have one
    artifact_ids: list[str] = []  # the sources this run used, so the UI can tell when it is stale


# Issue #49: a reviewer's decision on one event. The model's event in run.json is never changed;
# the decision (and any edited values) is saved next to it in reviews.json, keyed by event_id.
class EventEdits(BaseModel):
    event_date: str | None = None  # ISO date (YYYY-MM-DD); None = not changed
    event_type: str | None = None  # one of the taxonomy's types; None = not changed
    summary: str | None = Field(default=None, max_length=1000)


class ReviewInput(BaseModel):
    decision: Literal["confirmed", "edited", "rejected"]
    edits: EventEdits = EventEdits()
    note: str = Field(default="", max_length=1000)
    by: str = Field(min_length=1, max_length=120)  # the reviewer's name, as they typed it


class Review(ReviewInput):
    at: datetime = Field(default_factory=now_utc)


class CaseSummary(BaseModel):
    # one small file per case (summary.json), so the case list doesn't read every document (#38)
    case_id: str
    title: str
    created_at: datetime
    sources: int
    events: int | None  # None = never run
    last_run_at: datetime | None
    to_review: int | None = None  # events a reviewer should check and hasn't decided yet; None = never run
    reviewed: int = 0  # events with a reviewer decision
