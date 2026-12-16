"""Split each artifact's text into overlapping chunks with exact offsets.

Chunks point into `Artifact.text` (the same text extraction reads), so a
retrieved chunk's `char_start`/`char_end` line up with extracted evidence.
"""

from __future__ import annotations

from dataclasses import dataclass

from timeline_pipeline.schema import Artifact, Case

DEFAULT_CHUNK_CHARS = 1200  # roughly 300 tokens
DEFAULT_OVERLAP_CHARS = 200


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # f"{artifact_id}:{n}", stable across re-runs
    case_id: str
    artifact_id: str
    filename: str
    page: int
    char_start: int
    char_end: int
    text: str


def _page_for(artifact: Artifact, offset: int) -> int:
    for page in artifact.pages:
        if page.char_start <= offset < page.char_end:
            return page.page_number
    return artifact.pages[-1].page_number


def _break_point(text: str, start: int, limit: int) -> int:
    """End the chunk at the last newline or space before `limit`, if there is one
    in the back half of the window; otherwise cut at `limit`."""
    if limit >= len(text):
        return len(text)
    floor = start + (limit - start) // 2
    for sep in ("\n\n", "\n", ". ", " "):
        cut = text.rfind(sep, floor, limit)
        if cut != -1:
            return cut + len(sep)
    return limit


def chunk_artifact(
    artifact: Artifact,
    chunk_chars: int = DEFAULT_CHUNK_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
) -> list[Chunk]:
    if overlap_chars >= chunk_chars:
        raise ValueError("overlap must be smaller than the chunk size")
    text = artifact.text
    if artifact.needs_ocr or not text.strip():
        return []

    chunks: list[Chunk] = []
    start = 0
    while start < len(text):
        end = _break_point(text, start, start + chunk_chars)
        # trim surrounding whitespace without losing exact offsets
        s, e = start, end
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if s < e:
            chunks.append(
                Chunk(
                    chunk_id=f"{artifact.artifact_id}:{len(chunks)}",
                    case_id=artifact.case_id,
                    artifact_id=artifact.artifact_id,
                    filename=artifact.filename,
                    page=_page_for(artifact, s),
                    char_start=s,
                    char_end=e,
                    text=text[s:e],
                )
            )
        if end >= len(text):
            break
        next_start = max(end - overlap_chars, start + 1)
        # begin the overlap at a word boundary, not mid-word
        while next_start < end and not text[next_start - 1].isspace():
            next_start += 1
        if not text[next_start - 1].isspace():  # no boundary in the window: overlap mid-word
            next_start = max(end - overlap_chars, start + 1)
        start = next_start
    return chunks


def chunk_case(case: Case, **kwargs) -> list[Chunk]:
    return [chunk for artifact in case.artifacts for chunk in chunk_artifact(artifact, **kwargs)]
