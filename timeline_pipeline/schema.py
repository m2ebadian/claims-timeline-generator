# Shared models for ingestion, extraction, eval and the frontend.
# Evidence offsets always point into Artifact.text.

import json
import uuid
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

SCHEMA_VERSION = "1.0"
SchemaVersion = Literal["1.0"]

# never change this, it would change every AO id
ID_NAMESPACE = uuid.UUID("0fc1a555-541b-43aa-9f06-285065b1af6b")


def make_case_id() -> str:
    return "case-" + uuid.uuid4().hex


def make_artifact_id() -> str:
    return "art-" + uuid.uuid4().hex


def normalize_source_key(source_key: str) -> str:
    key = source_key.replace("\\", "/")
    parts = key.split("/")

    if key.startswith("/") or ":" in parts[0]:
        raise ValueError(f"source_key has to be relative: {source_key!r}")

    for part in parts:
        if part in ("", ".", ".."):
            raise ValueError(f"bad path in source_key: {source_key!r}")

    return key


def stable_case_id(batch_key: str, case_key: str) -> str:
    # json list so ("a/b", "c") and ("a", "b/c") don't give the same id
    name = json.dumps([batch_key, case_key])
    return "case-" + uuid.uuid5(ID_NAMESPACE, name).hex


def stable_artifact_id(case_id: str, source_key: str) -> str:
    name = json.dumps([case_id, normalize_source_key(source_key)])
    return "art-" + uuid.uuid5(ID_NAMESPACE, name).hex


def part_artifact_id(artifact_id: str, part: str) -> str:
    # one file that gives several artifacts (a workbook's sheets). stable if artifact_id is
    name = json.dumps([artifact_id, part])
    return "art-" + uuid.uuid5(ID_NAMESPACE, name).hex


class EventType(str, Enum):
    LOSS = "loss"
    CONTACT = "contact"
    INSPECTION = "inspection"
    ESTIMATE = "estimate"
    REPAIR = "repair"
    PAYMENT = "payment"
    DECISION = "decision"
    OTHER = "other"


class DateBasis(str, Enum):
    EXPLICIT = "explicit"
    REFERENCED = "referenced"
    RELATIVE = "relative"
    CROSS_ARTIFACT = "cross_artifact"
    INFERRED = "inferred"
    UNKNOWN = "unknown"


class DatePrecision(str, Enum):
    DAY = "day"
    MONTH = "month"
    YEAR = "year"
    UNKNOWN = "unknown"


class Flag(str, Enum):
    CONTRADICTION = "contradiction"
    GAP = "gap"
    UNGROUNDED = "ungrounded"
    UNVERIFIED = "unverified"
    UNDATED = "undated"
    MISSING_ARTIFACT_DATE = "missing_artifact_date"
    MERGED_DUPLICATE = "merged_duplicate"


class TextCoverage(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"


# what the LLM returns for one artifact
class RelativeDate(BaseModel):
    offset_days: int = Field(description="Days from the anchor; 'two days ago' -> -2")
    anchor: str = Field(
        description="'artifact_date', or a short description of the event this date is relative to"
    )


class ExtractedEvent(BaseModel):
    summary: str = Field(description="One sentence, only facts stated in the text")
    event_type: EventType
    date_text: str | None = Field(description="Verbatim phrase that dates the event, or null")
    event_date: date | None = Field(description="Only when the text states a calendar date")
    date_precision: DatePrecision
    date_basis: DateBasis
    relative: RelativeDate | None = None
    excerpt: str = Field(description="Verbatim supporting text copied from the artifact")
    people: list[str] = []
    amounts: list[str] = []
    locations: list[str] = []
    @model_validator(mode="after")
    def check_date_basis(self) -> "ExtractedEvent":
        if self.date_basis == DateBasis.RELATIVE:
            if self.relative is None:
                raise ValueError("relative date needs an offset and anchor")
            if self.event_date is not None:
                raise ValueError("relative dates must be resolved in code")

        if self.date_basis == DateBasis.EXPLICIT:
            if self.event_date is None:
                raise ValueError("explicit date needs an event_date")

        if self.date_precision == DatePrecision.UNKNOWN:
            if self.event_date is not None:
                raise ValueError("event_date needs a known date precision")

        return self


class ArtifactExtraction(BaseModel):
    artifact_date: date | None = Field(
        description="Date this document was written or sent, not the date of events in it"
    )
    events: list[ExtractedEvent]


class Evidence(BaseModel):
    artifact_id: str
    excerpt: str
    page: int | None = Field(default=None, ge=1)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_offsets(self) -> "Evidence":
        if self.char_start is None and self.char_end is None:
            return self

        if self.char_start is None or self.char_end is None:
            raise ValueError("char_start and char_end go together")

        if self.char_end < self.char_start:
            raise ValueError("char_end is before char_start")

        return self


class Conflict(BaseModel):
    attribute: str
    values: list[str]
    artifact_ids: list[str]


# SG-5: a second model call checks a doubtful event against passages retrieved from the case
class VerificationVerdict(str, Enum):
    SUPPORTED = "supported"  # the passages back the event as it stands
    CORRECTED = "corrected"  # the passages back the event but give another date, amount or type
    UNSUPPORTED = "unsupported"  # nothing in the passages backs it


class VerifierAnswer(BaseModel):
    verdict: VerificationVerdict
    chunk_id: str | None = Field(description="id of the passage relied on, copied from its header; null when unsupported")
    excerpt: str | None = Field(description="verbatim text copied from that passage; null when unsupported")
    corrected_event_date: date | None = Field(default=None, description="only for corrected: the date the passage states")
    corrected_amounts: list[str] | None = Field(default=None, description="only for corrected: the amounts the passage states")
    corrected_event_type: EventType | None = Field(default=None, description="only for corrected: the right event type")
    reason: str = Field(description="one sentence explaining the verdict")


class TimelineEvent(BaseModel):
    event_id: str
    event_date: date | None
    date_precision: DatePrecision
    date_basis: DateBasis
    date_text: str | None
    event_type: EventType
    summary: str
    source: str
    artifact_date: date | None
    source_excerpt: str
    evidence: list[Evidence] = Field(min_length=1)
    amounts: list[str] | None = None  # None = unknown, [] = no amount
    confidence: float = Field(ge=0.0, le=1.0)
    flags: list[Flag] = []
    conflicts: list[Conflict] = []


class Timeline(BaseModel):
    schema_version: SchemaVersion = SCHEMA_VERSION
    case_id: str
    generated_at: datetime
    model: str
    prompt_version: str
    events: list[TimelineEvent]


class PageRange(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_number: int = Field(ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)


class Artifact(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: SchemaVersion = SCHEMA_VERSION
    artifact_id: str = Field(default_factory=make_artifact_id)
    case_id: str
    filename: str
    source_key: str | None = None
    mime_type: str = "application/octet-stream"
    text: str
    pages: tuple[PageRange, ...] = Field(min_length=1)
    needs_ocr: bool = False
    loader: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)


    @field_validator("source_key")
    @classmethod
    def check_source_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_source_key(value)

    @model_validator(mode="after")
    def check_pages(self) -> "Artifact":
        prev_end = 0

        for number, page in enumerate(self.pages, start=1):
            if page.page_number != number:
                raise ValueError(f"page {page.page_number} is out of order")

            if number == 1 and page.char_start != 0:
                raise ValueError("first page has to start at 0")

            if page.char_start < prev_end or page.char_end < page.char_start:
                raise ValueError(f"bad char range on page {number}")

            gap = self.text[prev_end:page.char_start]
            if gap.strip():
                raise ValueError(f"text found between pages before page {number}")

            prev_end = page.char_end

        if prev_end != len(self.text):
            raise ValueError("last page has to end at the end of the text")

        return self

    def empty_pages(self) -> list[int]:
        empty = []
        for page in self.pages:
            if not self.text[page.char_start:page.char_end].strip():
                empty.append(page.page_number)
        return empty

    def page_for_offset(self, offset: int) -> int | None:
        for page in self.pages:
            if page.char_start <= offset < page.char_end:
                return page.page_number
        return None

    @computed_field
    @property
    def text_coverage(self) -> TextCoverage:
        empty = len(self.empty_pages())

        if empty == 0:
            return TextCoverage.COMPLETE
        if empty == len(self.pages):
            return TextCoverage.EMPTY
        return TextCoverage.PARTIAL


class Case(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: SchemaVersion = SCHEMA_VERSION
    case_id: str = Field(default_factory=make_case_id)
    artifacts: tuple[Artifact, ...] = ()

    @model_validator(mode="after")
    def check_artifacts(self) -> "Case":
        ids = [a.artifact_id for a in self.artifacts]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate artifact ids in case")

        for a in self.artifacts:
            if a.case_id != self.case_id:
                raise ValueError(f"artifact {a.artifact_id} is from a different case")

        return self


# ground truth is the timeline event minus confidence
class GroundTruthEvidence(BaseModel):
    artifact_id: str
    artifact_date: date | None = None
    excerpt: str | None = None


class GroundTruthEvent(BaseModel):
    event_id: str
    event_date: date | None
    date_precision: DatePrecision
    date_basis: DateBasis
    date_text: str | None = None
    event_type: EventType
    summary: str
    source: str
    artifact_date: date | None
    source_excerpt: str | None = None
    evidence: list[GroundTruthEvidence] = Field(min_length=1)
    amounts: list[str] | None = None  # None = unknown, [] = no amount
    flags: list[Flag] = []
    conflicts: list[Conflict] = []
    # AO Levels 3-4: how a relative or cross-artifact date was derived (eval/import_ao_packets.py)
    dependency_chain: str | None = None


class GroundTruth(BaseModel):
    schema_version: SchemaVersion = SCHEMA_VERSION
    case_id: str
    level: int | None = Field(default=None, ge=1, le=6)
    line_of_business: str | None = None
    claim_id: str | None = None
    origin: str | None = None
    events: list[GroundTruthEvent]


EVENT_TYPE_TAXONOMY: dict[EventType, tuple[str, str]] = {
    EventType.LOSS: (
        "The incident that caused the claim (collision, fire, theft, water/storm damage, injury).",
        "Vehicle 2 failed to stop and struck the rear of the insured's Honda CR-V on 2026-09-08.",
    ),
    EventType.CONTACT: (
        "A communication or report between parties: FNOL/claim reported, calls, emails, letters, notices.",
        "Adjuster spoke with the insured by phone on 2026-09-08 to confirm the vehicle's location.",
    ),
    EventType.INSPECTION: (
        "Someone examined the damaged property, vehicle, scene, or person (adjuster, appraiser, engineer).",
        "Field adjuster inspected the vehicle at Lansing Collision Center on 2026-09-10.",
    ),
    EventType.ESTIMATE: (
        "A repair/replacement cost estimate or supplement was written or submitted (not its approval).",
        "Lansing Collision Center submitted a supplemental estimate on 2026-09-14 after teardown.",
    ),
    EventType.REPAIR: (
        "Actual repair or mitigation work on the loss: repairs started, resumed or finished, tarps, "
        "water extraction, emergency service, restoration. Towing and vehicle pickup/drop-off are other, not repair.",
        "Repairs to the vehicle were completed on 2026-09-22.",
    ),
    EventType.PAYMENT: (
        "Money moved: claim payment, settlement, reimbursement, deductible applied, invoice paid.",
        "Final repair payment of $7,468.61 was issued on 2026-09-24.",
    ),
    EventType.DECISION: (
        "A coverage or claim decision: approval/authorization, denial, liability finding, review concluded, closure.",
        "Initial repair estimate was reviewed and approved on 2026-09-11.",
    ),
    EventType.OTHER: (
        "A significant dated event that fits none of the above (towing, vehicle pickup/drop-off, rental start/end, police citation, recovery).",
        "Rental vehicle was picked up by the insured on 2026-09-11.",
    ),
}


def taxonomy_markdown() -> str:
    lines = ["| event_type | definition | example |", "|---|---|---|"]
    for event_type, (definition, example) in EVENT_TYPE_TAXONOMY.items():
        lines.append(f"| `{event_type.value}` | {definition} | {example} |")
    return "\n".join(lines)


def load_timeline(path: str | Path) -> Timeline:
    return Timeline.model_validate_json(Path(path).read_text(encoding="utf-8"))


def load_ground_truth(path: str | Path) -> GroundTruth:
    return GroundTruth.model_validate_json(Path(path).read_text(encoding="utf-8"))


def load_artifact(path: str | Path) -> Artifact:
    return Artifact.model_validate_json(Path(path).read_text(encoding="utf-8"))
