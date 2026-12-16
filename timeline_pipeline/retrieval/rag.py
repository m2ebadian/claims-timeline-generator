# RAG context for timeline extraction: the model sees only what Pinecone searches return.
#
#   case in Pinecone -> one search per event type (+ dates) -> retrieved passages per artifact
#   -> a "view" of each artifact holding only those passages -> extraction (same prompt, same model)
#   -> assembly against the FULL artifact text, so excerpts are still grounded at exact offsets.
#
# Each artifact's first chunk is always included: document headers carry the artifact date
# that relative dates are resolved against. Artifacts with no retrieved passage are left out
# of extraction and listed in the run report, never dropped silently.

from collections.abc import Callable
from dataclasses import dataclass, field

from timeline_pipeline.schema import Artifact, Case, EventType, PageRange

PASSAGE_SEPARATOR = "\n\n[...]\n\n"  # marks text left out between retrieved passages
DEFAULT_TOP_K = 8

# one query per event type in the SG-0 taxonomy, plus one for dates in general
RAG_QUERIES: dict[str, str] = {
    EventType.LOSS.value: "date of loss: when the accident, collision, storm, fire, theft or damage happened",
    EventType.CONTACT.value: "phone call, email, letter or message with the insured, claimant or other party; claim reported",
    EventType.INSPECTION.value: "adjuster or appraiser inspected the vehicle or property; site visit; photos taken",
    EventType.ESTIMATE.value: "repair estimate or appraisal written; estimated cost amount",
    EventType.REPAIR.value: "repairs started, scheduled or completed; tow, rental, contractor or body shop work",
    EventType.PAYMENT.value: "payment issued; check or deposit amount paid; invoice paid; deductible",
    EventType.DECISION.value: "coverage decision: claim approved, denied, closed, reopened, or liability determined",
    "dates": "dates and times of events: on, before, after, days later, the following week",
}


@dataclass
class Passage:
    artifact_id: str
    chunk_id: str
    char_start: int
    char_end: int
    score: float
    queries: list[str] = field(default_factory=list)


@dataclass
class RagContext:
    case_id: str
    top_k: int
    queries: dict[str, str]
    passages: list[Passage]
    artifacts_without_passages: list[str]  # artifact ids nothing was retrieved from
    view: Case  # what extraction reads

    def log(self) -> dict:
        # saved in the run report so every retrieved passage can be traced
        return {
            "top_k": self.top_k,
            "queries": self.queries,
            "passages": [
                {"artifact_id": p.artifact_id, "chunk_id": p.chunk_id, "char_start": p.char_start,
                 "char_end": p.char_end, "score": round(p.score, 4), "queries": p.queries}
                for p in self.passages
            ],
            "artifacts_without_passages": self.artifacts_without_passages,
        }


Search = Callable[[str, int], list]  # (query, top_k) -> SearchHit list for one case


def merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def passage_view(artifact: Artifact, spans: list[tuple[int, int]]) -> Artifact:
    # the artifact as extraction sees it: retrieved passages in document order, gaps marked.
    # Same artifact_id, so extracted events attach to the real artifact during assembly.
    text = PASSAGE_SEPARATOR.join(artifact.text[start:end] for start, end in merge_spans(spans))
    metadata = dict(artifact.metadata)
    metadata["rag_note"] = "retrieved passages only; [...] marks text that was not retrieved"
    return artifact.model_copy(update={
        "text": text,
        "pages": (PageRange(page_number=1, char_start=0, char_end=len(text)),),
        "metadata": metadata,
    })


def first_chunks(case: Case) -> dict[str, tuple[int, int]]:
    from timeline_pipeline.retrieval.chunks import case_nodes

    first: dict[str, tuple[int, int]] = {}
    nodes, _skipped = case_nodes(case)
    for node in nodes:
        artifact_id = node.metadata["artifact_id"]
        if artifact_id not in first:
            first[artifact_id] = (node.metadata["char_start"], node.metadata["char_end"])
    return first


def build_rag_context(case: Case, search: Search, queries: dict[str, str] | None = None,
                      top_k: int = DEFAULT_TOP_K, include_first_chunk: bool = True) -> RagContext:
    queries = dict(queries or RAG_QUERIES)
    artifacts = {a.artifact_id: a for a in case.artifacts}
    passages: dict[str, Passage] = {}

    for name, query in queries.items():
        for hit in search(query, top_k):
            artifact = artifacts.get(hit.artifact_id)
            if hit.case_id != case.case_id or artifact is None:
                raise ValueError(f"search for {case.case_id} returned a passage from outside the case")
            if artifact.text[hit.char_start:hit.char_end] != hit.text:
                raise ValueError(f"retrieved passage {hit.chunk_id} doesn't match its artifact's text")
            passage = passages.setdefault(hit.chunk_id, Passage(
                artifact_id=hit.artifact_id, chunk_id=hit.chunk_id, char_start=hit.char_start,
                char_end=hit.char_end, score=hit.score,
            ))
            passage.score = max(passage.score, hit.score)
            passage.queries.append(name)

    spans: dict[str, list[tuple[int, int]]] = {}
    for passage in passages.values():
        spans.setdefault(passage.artifact_id, []).append((passage.char_start, passage.char_end))
    if include_first_chunk:
        for artifact_id, span in first_chunks(case).items():
            spans.setdefault(artifact_id, []).append(span)

    view = []
    without = []
    for artifact in case.artifacts:
        if artifact.artifact_id in spans:
            view.append(passage_view(artifact, spans[artifact.artifact_id]))
        elif artifact.text.strip() and not artifact.needs_ocr:
            without.append(artifact.artifact_id)
        else:
            view.append(artifact)  # no text at all: extraction reports it as needing OCR

    ordered = sorted(passages.values(), key=lambda p: (p.artifact_id, p.char_start))
    return RagContext(case_id=case.case_id, top_k=top_k, queries=queries, passages=ordered,
                      artifacts_without_passages=without,
                      view=Case(case_id=case.case_id, artifacts=tuple(view)))
