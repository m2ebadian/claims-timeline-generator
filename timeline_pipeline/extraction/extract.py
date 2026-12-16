"""Per-document event extraction (SG-2).

Turns each `Artifact` into structured events with a verbatim excerpt, without
assembling a timeline. Dates that need more than one document are left for SG-4.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable, NamedTuple

from pydantic import ValidationError

from timeline_pipeline import config
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMClient, LLMResponse
from timeline_pipeline.extraction.prompt import build_messages
from timeline_pipeline.extraction.report import ArtifactExtractionResult, ExtractionReport
from timeline_pipeline.schema import Artifact, ArtifactExtraction, Case

SCHEMA_NAME = "artifact_extraction"
MAX_VALIDATION_CHARS = 2000


class ExtractionFailed(ExtractionError):
    """The model answered, but not with something the schema accepts."""


@dataclass(frozen=True)
class ExtractionOutcome:
    extraction: ArtifactExtraction
    response: LLMResponse
    cached: bool


class ExtractionRun(NamedTuple):
    report: ExtractionReport
    extractions: dict[str, ArtifactExtraction]  # keyed by artifact_id, in case order


def model_output_schema() -> dict:
    return ArtifactExtraction.model_json_schema()


def _validation_message(error: ValidationError) -> str:
    parts = []
    for detail in error.errors():
        location = ".".join(str(part) for part in detail["loc"]) or "<root>"
        parts.append(f"{location}: {detail['msg']}")
    return "; ".join(parts)[:MAX_VALIDATION_CHARS]


def parse_extraction(content: str) -> ArtifactExtraction:
    """Validate model output, tolerating a markdown fence or surrounding prose."""
    return parse_model_output(content, ArtifactExtraction)


def parse_model_output(content: str, model_class):
    """Parse model output into model_class (a Pydantic model); also used by verification."""
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rstrip()
        if text.endswith("```"):
            text = text[:-3].rstrip()

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ExtractionFailed("the model returned no JSON object") from None
        try:
            payload = json.loads(text[start:end + 1])
        except json.JSONDecodeError as exc:
            raise ExtractionFailed(f"the model returned invalid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise ExtractionFailed("the model returned JSON that is not an object")
    try:
        return model_class.model_validate(payload)
    except ValidationError as exc:
        raise ExtractionFailed(_validation_message(exc)) from exc


def extract_artifact(
    artifact: Artifact,
    client: LLMClient,
    cache: ExtractionCache | None = None,
    prompt_version: str = config.PROMPT_VERSION,
) -> ExtractionOutcome:
    model = getattr(client, "model", "unknown")
    messages = build_messages(artifact, prompt_version)
    schema = model_output_schema()
    key = None

    if cache is not None:
        key = cache.key(
            messages=messages,
            schema=schema,
            schema_name=SCHEMA_NAME,
            model=model,
            prompt_version=prompt_version,
            temperature=getattr(client, "temperature", config.EXTRACTION_TEMPERATURE),
            max_tokens=getattr(client, "max_tokens", config.MAX_OUTPUT_TOKENS),
        )
        cached_response = cache.get(key)

        if cached_response is not None:
            try:
                extraction = parse_extraction(cached_response.content)
                return ExtractionOutcome(extraction, cached_response, True)
            except ExtractionFailed:
                pass

    last_error: ExtractionFailed | None = None

    for attempt in (1, 2):
        response = client.complete(messages, schema, SCHEMA_NAME)
        try:
            extraction = parse_extraction(response.content)
        except ExtractionFailed as exc:
            last_error = exc
            if attempt == 1:
                # SG-2: retry once, telling the model what the schema rejected
                messages = messages + [
                    {"role": "assistant", "content": response.content},
                    {"role": "user", "content": (
                        f"That output failed validation: {exc}. "
                        "Return corrected ArtifactExtraction JSON only."
                    )},
                ]
                continue
            break
        else:
            if cache is not None and key is not None:
                cache.put(key, response, prompt_version)
            return ExtractionOutcome(extraction, response, False)

    raise ExtractionFailed(f"model output failed validation after 2 attempts: {last_error}")


class RunCancelled(Exception):
    """Raised by a progress callback to stop a run between documents (nothing is saved)."""


# progress(done, total, filename): called before each document and once more at the end
# (filename ""). It may raise RunCancelled to stop the run before the next model call.
Progress = Callable[[int, int, str], None]


def extract_case(
    case: Case,
    client: LLMClient,
    cache: ExtractionCache | None = None,
    prompt_version: str = config.PROMPT_VERSION,
    progress: Progress | None = None,
) -> ExtractionRun:
    report = ExtractionReport(
        case_id=case.case_id,
        model=getattr(client, "model", "unknown"),
        prompt_version=prompt_version,
    )
    extractions: dict[str, ArtifactExtraction] = {}

    total = len(case.artifacts)
    for done, artifact in enumerate(case.artifacts):
        if progress is not None:
            progress(done, total, artifact.filename)
        if artifact.needs_ocr or not artifact.text.strip():
            report.add(ArtifactExtractionResult(
                artifact_id=artifact.artifact_id,
                filename=artifact.filename,
                status="skipped",
                error="needs OCR: no usable text to extract",
            ))
            continue

        try:
            outcome = extract_artifact(artifact, client, cache, prompt_version)
        except ExtractionError as exc:
            report.add(ArtifactExtractionResult(
                artifact_id=artifact.artifact_id,
                filename=artifact.filename,
                status="failed",
                error=str(exc),
            ))
            continue

        extractions[artifact.artifact_id] = outcome.extraction
        report.add(ArtifactExtractionResult(
            artifact_id=artifact.artifact_id,
            filename=artifact.filename,
            status="cached" if outcome.cached else "extracted",
            events=len(outcome.extraction.events),
            input_tokens=outcome.response.input_tokens,
            output_tokens=outcome.response.output_tokens,
        ))

    if progress is not None:
        progress(total, total, "")
    return ExtractionRun(report=report, extractions=extractions)
