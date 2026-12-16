# What one run did and what it cost (SG-6), saved next to the timeline.

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from timeline_pipeline.extraction.client import LLMResponse
from timeline_pipeline.ingest.report import IngestionWarning
from timeline_pipeline.schema import SCHEMA_VERSION, SchemaVersion

COST_NOTE = (
    "Covers only the model calls made in this run, including validation retries; "
    "cached documents cost nothing. cost_usd is null if any call came back without a price."
)


class UsageMeter:
    # wraps a client and adds up every call that reaches the model. it counts here and not
    # from the extraction report because that one repeats a cached answer's original tokens
    # and only keeps the last attempt of a retried document
    def __init__(self, client) -> None:
        self._client = client
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd: float | None = 0.0

    def __getattr__(self, name):
        # model, temperature and max_tokens are part of the cache key, so they must pass through
        return getattr(self._client, name)

    def complete(self, messages, response_schema, schema_name) -> LLMResponse:
        response = self._client.complete(messages, response_schema, schema_name)
        self.calls += 1
        self.input_tokens += response.input_tokens
        self.output_tokens += response.output_tokens
        if self.cost_usd is not None:
            self.cost_usd = None if response.cost_usd is None else self.cost_usd + response.cost_usd
        return response


class FileNotProcessed(BaseModel):
    filename: str
    source_key: str | None = None
    stage: Literal["ingestion", "extraction"]
    status: Literal["failed", "skipped"]
    reason: str | None


class Durations(BaseModel):
    ingestion_seconds: float
    extraction_seconds: float
    assembly_seconds: float
    total_seconds: float
    database_seconds: float = 0.0  # saving to / reading back from Pinecone (text_source "pinecone")
    verification_seconds: float = 0.0  # SG-5 --verify


class RunReport(BaseModel):
    schema_version: SchemaVersion = SCHEMA_VERSION
    case_id: str
    started_at: datetime
    model: str
    prompt_version: str
    # where the extracted text came from: the ingested files, the case as read back from Pinecone,
    # or only the passages Pinecone searches returned (RAG)
    text_source: Literal["files", "pinecone", "pinecone_rag"] = "files"
    retrieval: dict | None = None  # RAG runs: the queries and every retrieved passage
    verification: dict | None = None  # --verify runs: every checked event, its passages and verdict
    status: Literal["complete", "partial"]
    partial_reasons: list[str]
    documents_loaded: int
    documents_extracted: int
    documents_cached: int
    events: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    cost_note: str = COST_NOTE
    durations: Durations
    files_not_processed: list[FileNotProcessed]
    ingestion_warnings: list[IngestionWarning]


class BatchCaseResult(BaseModel):
    case_key: str
    status: Literal["complete", "partial", "failed"]
    case_id: str | None = None
    events: int = 0
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0
    seconds: float = 0.0
    reasons: list[str] = []
    output_dir: str | None = None


class BatchReport(BaseModel):
    schema_version: SchemaVersion = SCHEMA_VERSION
    batch_key: str
    model: str
    started_at: datetime
    total_seconds: float
    complete: int
    partial: int
    failed: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # null if any case's cost is unknown, even if the others are known
    cost_note: str = COST_NOTE
    cases: list[BatchCaseResult]
