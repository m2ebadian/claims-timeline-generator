from dataclasses import dataclass
from enum import Enum

from timeline_pipeline.schema import Artifact, Evidence


class GroundingStatus(str, Enum):
    MATCHED = "matched"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"
    INVALID = "invalid"


@dataclass(frozen=True)
class GroundingResult:
    status: GroundingStatus
    match_count: int = 0
    evidence: Evidence | None = None  # only set when status is MATCHED


def find_match_starts(text: str, excerpt: str) -> list[int]:
    starts = []
    start = text.find(excerpt)

    while start != -1:
        starts.append(start)
        # move by one so overlapping matches get counted too
        start = text.find(excerpt, start + 1)

    return starts


def page_for_span(artifact: Artifact, char_start: int, char_end: int) -> int | None:
    for page in artifact.pages:
        if page.char_start <= char_start and char_end <= page.char_end:
            return page.page_number
    return None


def ground_excerpt(artifact: Artifact, excerpt: str) -> GroundingResult:
    if not excerpt.strip():
        return GroundingResult(GroundingStatus.INVALID)

    starts = find_match_starts(artifact.text, excerpt)

    if len(starts) == 0:
        return GroundingResult(GroundingStatus.UNMATCHED)

    if len(starts) > 1:
        return GroundingResult(GroundingStatus.AMBIGUOUS, match_count=len(starts))

    char_start = starts[0]
    char_end = char_start + len(excerpt)
    evidence = Evidence(
        artifact_id=artifact.artifact_id,
        excerpt=excerpt,
        page=page_for_span(artifact, char_start, char_end),
        char_start=char_start,
        char_end=char_end,
    )
    return GroundingResult(GroundingStatus.MATCHED, match_count=1, evidence=evidence)
