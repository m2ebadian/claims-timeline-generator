from dataclasses import dataclass
from datetime import date

from timeline_pipeline.assembly.dates import resolve_event_dates
from timeline_pipeline.assembly.grounding import GroundingResult, GroundingStatus, ground_excerpt
from timeline_pipeline.extraction.dates import ResolvedDate
from timeline_pipeline.extraction.extract import ExtractionRun
from timeline_pipeline.schema import Artifact, ArtifactExtraction, Case, ExtractedEvent, Flag


@dataclass(frozen=True)
class AssemblyCandidate:
    artifact_id: str
    event: ExtractedEvent
    grounding: GroundingResult
    resolved_date: ResolvedDate
    artifact_date: date | None
    flags: tuple[Flag, ...]


def grounding_flags(grounding: GroundingResult) -> tuple[Flag, ...]:
    # ambiguous text is in the document, we just don't know which copy, so it isn't ungrounded
    if grounding.status in (GroundingStatus.UNMATCHED, GroundingStatus.INVALID):
        return (Flag.UNGROUNDED,)
    return ()


def build_candidates(artifact: Artifact, extraction: ArtifactExtraction) -> list[AssemblyCandidate]:
    candidates = []

    for dated in resolve_event_dates(extraction):
        grounding = ground_excerpt(artifact, dated.event.excerpt)
        candidates.append(AssemblyCandidate(
            artifact_id=artifact.artifact_id,
            event=dated.event,
            grounding=grounding,
            resolved_date=dated.resolved_date,
            artifact_date=dated.artifact_date,
            flags=dated.flags + grounding_flags(grounding),
        ))

    return candidates


def check_extraction_run(case: Case, extraction_run: ExtractionRun) -> None:
    if extraction_run.report.case_id != case.case_id:
        raise ValueError(
            f"extraction run is for case {extraction_run.report.case_id}, not {case.case_id}"
        )

    case_artifact_ids = {artifact.artifact_id for artifact in case.artifacts}
    unknown_ids = set(extraction_run.extractions) - case_artifact_ids
    if unknown_ids:
        raise ValueError(f"extractions for artifacts not in the case: {sorted(unknown_ids)}")


def build_case_candidates(case: Case, extraction_run: ExtractionRun) -> list[AssemblyCandidate]:
    check_extraction_run(case, extraction_run)
    candidates = []

    for artifact in case.artifacts:
        extraction = extraction_run.extractions.get(artifact.artifact_id)
        if extraction is not None:
            candidates.extend(build_candidates(artifact, extraction))

    return candidates
