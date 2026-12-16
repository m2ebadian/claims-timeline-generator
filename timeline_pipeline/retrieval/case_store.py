# Pinecone as the case's source of truth: save a whole case, then rebuild it from the database
# alone, so extraction can run on what Pinecone holds instead of on local files.
#
# Two namespaces per case:
#   <case_id>              the searchable chunks (written by search.index_case)
#   manifest-<case_id>     one record per artifact: every Artifact field except the text, plus
#                          the whitespace that no chunk covers and a sha256 of the full text
#
# load_case() stitches the text back together from the chunks at their stored offsets, fills
# the uncovered whitespace from the manifest, and refuses to return anything whose sha256
# doesn't match. So the rebuilt case is byte-for-byte the ingested one: evidence offsets,
# grounding, and the extraction cache all behave exactly as they do for a local run.

import hashlib
import json
import logging
import math
import os
import time
from collections.abc import Callable, Iterable

from llama_index.core.base.embeddings.base import BaseEmbedding
from llama_index.core.vector_stores.utils import metadata_dict_to_node

from timeline_pipeline import config
from timeline_pipeline.retrieval.chunks import case_nodes
from timeline_pipeline.retrieval.errors import IncompleteCaseError, RetrievalError
from timeline_pipeline.retrieval.search import (
    IndexResult,
    case_namespace,
    index_case,
    list_ids,
    make_embed_model,
    open_pinecone_index,
    pinecone_store,
    search_case,
)
from timeline_pipeline.schema import Artifact, Case

MANIFEST_PREFIX = "manifest-"
RECORD_TYPE = "artifact_manifest"
MANIFEST_FORMAT = 1
METADATA_LIMIT_BYTES = 40_000  # Pinecone allows 40 KB of metadata per record
NAMESPACE_LIMIT = 100  # Pinecone Starter plan; set PINECONE_NAMESPACE_LIMIT=1000 on Builder
NAMESPACE_WARN_SHARE = 0.9  # warn at 90% of the limit (each case uses 2 namespaces)

log = logging.getLogger(__name__)
FETCH_BATCH = 100
DELETE_BATCH = 1000


def manifest_namespace(case_id: str) -> str:
    return MANIFEST_PREFIX + case_namespace(case_id)


def manifest_id(artifact_id: str) -> str:
    return f"manifest#{artifact_id}"


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def placeholder_vector(dimensions: int) -> list[float]:
    # manifests are fetched by id, never searched; Pinecone just refuses an all-zero vector
    return [1.0] + [0.0] * (dimensions - 1)


def uncovered_spans(text: str, spans: Iterable[tuple[int, int]]) -> list[list]:
    # the parts of the text no chunk holds: [start, text] pairs, whitespace only
    gaps = []
    covered = 0
    for start, end in sorted(spans) + [(len(text), len(text))]:
        if start > covered:
            gaps.append([covered, text[covered:start]])
        covered = max(covered, end)
    for start, gap in gaps:
        if gap.strip():
            raise RetrievalError(f"text at {start} isn't in any chunk; refusing to store a lossy copy")
    return gaps


def manifest_records(case: Case, dimensions: int) -> list[dict]:
    nodes, _skipped = case_nodes(case)
    spans: dict[str, list[tuple[int, int]]] = {a.artifact_id: [] for a in case.artifacts}
    for node in nodes:
        spans[node.metadata["artifact_id"]].append((node.metadata["char_start"], node.metadata["char_end"]))

    records = []
    for position, artifact in enumerate(case.artifacts):
        fields = artifact.model_dump(mode="json", exclude={"text", "text_coverage"})
        metadata = {
            "record_type": RECORD_TYPE,
            "manifest_format": MANIFEST_FORMAT,
            "case_id": case.case_id,
            "artifact_id": artifact.artifact_id,
            "position": position,
            "chunk_count": len(spans[artifact.artifact_id]),
            "text_length": len(artifact.text),
            "text_sha256": text_sha256(artifact.text),
            "embedding_model": config.EMBEDDING_MODEL,
            "artifact_json": json.dumps(fields, ensure_ascii=False),
            "gaps_json": json.dumps(uncovered_spans(artifact.text, spans[artifact.artifact_id]), ensure_ascii=False),
        }
        size = len(json.dumps(metadata, ensure_ascii=False).encode("utf-8"))
        if size > METADATA_LIMIT_BYTES:
            raise RetrievalError(f"the manifest for {artifact.filename} is {size} bytes, over Pinecone's limit")
        records.append({"id": manifest_id(artifact.artifact_id), "values": placeholder_vector(dimensions),
                        "metadata": metadata})
    return records


def fetch_records(pinecone_index, ids: list[str], namespace: str) -> dict[str, dict]:
    # id -> metadata
    found = {}
    for start in range(0, len(ids), FETCH_BATCH):
        response = pinecone_index.fetch(ids=ids[start:start + FETCH_BATCH], namespace=namespace)
        vectors = response["vectors"] if isinstance(response, dict) else response.vectors
        for record_id, vector in vectors.items():
            metadata = vector["metadata"] if isinstance(vector, dict) else vector.metadata
            found[record_id] = dict(metadata or {})
    return found


def delete_ids(pinecone_index, ids: list[str], namespace: str) -> None:
    for start in range(0, len(ids), DELETE_BATCH):
        pinecone_index.delete(ids=ids[start:start + DELETE_BATCH], namespace=namespace)


def save_case(case: Case, pinecone_index, embed_model: BaseEmbedding,
              dimensions: int = config.EMBEDDING_DIMENSIONS) -> IndexResult:
    """Index the chunks and write one manifest per artifact. Re-saving a case replaces it."""
    if not case.artifacts:
        raise RetrievalError(f"case {case.case_id} has no artifacts to store")

    records = manifest_records(case, dimensions)  # checks everything before anything is written
    result = index_case(case, pinecone_store(pinecone_index, case.case_id), embed_model,
                        pinecone_index=pinecone_index)

    namespace = manifest_namespace(case.case_id)
    pinecone_index.upsert(vectors=records, namespace=namespace, show_progress=False)
    keep = {record["id"] for record in records}
    stale = [record_id for record_id in list_ids(pinecone_index, namespace) if record_id not in keep]
    delete_ids(pinecone_index, stale, namespace)
    result.removed_stale += len(stale)
    return result


def chunk_rows(pinecone_index, case_id: str) -> list[dict]:
    namespace = case_namespace(case_id)
    rows = []
    for record_id, metadata in fetch_records(pinecone_index, list_ids(pinecone_index, namespace), namespace).items():
        if metadata.get("case_id") != case_id:
            raise RetrievalError(f"chunk {record_id} in {namespace} belongs to {metadata.get('case_id')!r}")
        node = metadata_dict_to_node(metadata)
        rows.append({
            "artifact_id": metadata["artifact_id"],
            "char_start": int(metadata["char_start"]),
            "char_end": int(metadata["char_end"]),
            "text": node.get_content(),
        })
    return rows


def rebuild_text(manifest: dict, chunks: list[dict]) -> str:
    artifact_id = manifest["artifact_id"]
    length = int(manifest["text_length"])
    if len(chunks) != int(manifest["chunk_count"]):
        raise IncompleteCaseError(
            f"{artifact_id}: Pinecone returned {len(chunks)} of {int(manifest['chunk_count'])} chunks"
        )

    chars: list[str | None] = [None] * length
    pieces = [(c["char_start"], c["text"]) for c in chunks] + [(s, g) for s, g in json.loads(manifest["gaps_json"])]
    for start, text in pieces:
        if start < 0 or start + len(text) > length:
            raise RetrievalError(f"{artifact_id}: a stored span runs past the end of the text")
        for offset, char in enumerate(text, start=start):
            if chars[offset] is not None and chars[offset] != char:
                raise RetrievalError(f"{artifact_id}: overlapping chunks disagree at offset {offset}")
            chars[offset] = char

    if None in chars:
        raise IncompleteCaseError(f"{artifact_id}: offset {chars.index(None)} isn't covered by any stored record")
    text = "".join(chars)
    if text_sha256(text) != manifest["text_sha256"]:
        raise RetrievalError(f"{artifact_id}: the rebuilt text doesn't match the stored checksum")
    return text


def load_case_once(pinecone_index, case_id: str) -> Case:
    namespace = manifest_namespace(case_id)
    manifests = fetch_records(pinecone_index, list_ids(pinecone_index, namespace), namespace)
    if not manifests:
        raise IncompleteCaseError(f"Pinecone has no stored case {case_id} (index it first)")

    chunks_by_artifact: dict[str, list[dict]] = {}
    for row in chunk_rows(pinecone_index, case_id):
        chunks_by_artifact.setdefault(row["artifact_id"], []).append(row)

    artifacts = []
    for manifest in sorted(manifests.values(), key=lambda m: int(m["position"])):
        if manifest.get("record_type") != RECORD_TYPE or int(manifest.get("manifest_format", 0)) != MANIFEST_FORMAT:
            raise RetrievalError(f"unknown manifest record for {manifest.get('artifact_id')!r}")
        if manifest.get("case_id") != case_id:
            raise RetrievalError(f"manifest {manifest.get('artifact_id')!r} belongs to {manifest.get('case_id')!r}")
        if manifest.get("embedding_model") != config.EMBEDDING_MODEL:
            raise RetrievalError(
                f"case {case_id} was indexed with {manifest.get('embedding_model')!r}, "
                f"this run uses {config.EMBEDDING_MODEL!r}; re-index it"
            )
        fields = json.loads(manifest["artifact_json"])
        text = rebuild_text(manifest, chunks_by_artifact.pop(manifest["artifact_id"], []))
        artifacts.append(Artifact(**fields, text=text))

    if chunks_by_artifact:
        raise IncompleteCaseError(f"chunks for artifacts without a manifest: {sorted(chunks_by_artifact)}")
    return Case(case_id=case_id, artifacts=tuple(artifacts))


def load_case(pinecone_index, case_id: str, attempts: int = 5, delay: float = 2.0,
              sleeper: Callable[[float], None] = time.sleep) -> Case:
    """Rebuild a stored case from Pinecone alone.

    Pinecone is eventually consistent: right after a save, list/fetch can miss fresh records,
    so an incomplete read is retried a few times before giving up.
    """
    for attempt in range(1, attempts + 1):
        try:
            return load_case_once(pinecone_index, case_id)
        except IncompleteCaseError:
            if attempt == attempts:
                raise
            sleeper(delay)
    raise AssertionError("unreachable")


class PineconeCaseStore:
    """save/load/delete for whole cases. Opens Pinecone and the embedding model on first use,
    so building one costs nothing; tests pass a fake index and an offline embedding model."""

    def __init__(self, pinecone_index=None, embed_model: BaseEmbedding | None = None,
                 dimensions: int = config.EMBEDDING_DIMENSIONS, attempts: int = 5, delay: float = 2.0,
                 sleeper: Callable[[float], None] = time.sleep) -> None:
        self._index = pinecone_index
        self._embed_model = embed_model
        self.dimensions = dimensions
        self.attempts = attempts
        self.delay = delay
        self.sleeper = sleeper

    @property
    def index(self):
        if self._index is None:
            self._index = open_pinecone_index()
        return self._index

    @property
    def embed_model(self) -> BaseEmbedding:
        if self._embed_model is None:
            self._embed_model = make_embed_model()
        return self._embed_model

    def save(self, case: Case) -> IndexResult:
        result = save_case(case, self.index, self.embed_model, self.dimensions)
        try:  # best effort: a failed stats call must not fail the save
            warning = namespace_room_warning(self.index)
        except Exception as exc:
            log.debug("couldn't read Pinecone index stats: %s", exc)
        else:
            if warning:
                log.warning(warning)
        return result

    def drop(self, case_id: str) -> list[str]:
        """Delete the case's two namespaces (chunks and manifest). Returns the ones that existed."""
        return drop_case(self.index, case_id)

    def load(self, case_id: str) -> Case:
        return load_case(self.index, case_id, self.attempts, self.delay, self.sleeper)

    def delete(self, case_id: str) -> int:
        return delete_case(self.index, case_id)

    def search(self, case_id: str, query: str, top_k: int) -> list:
        return search_case(case_id, query, pinecone_store(self.index, case_id), self.embed_model, top_k=top_k)


def delete_case(pinecone_index, case_id: str) -> int:
    removed = 0
    for namespace in (case_namespace(case_id), manifest_namespace(case_id)):
        ids = list_ids(pinecone_index, namespace)
        delete_ids(pinecone_index, ids, namespace)
        removed += len(ids)
    return removed


def is_not_found(exc: Exception) -> bool:
    return getattr(exc, "status", None) == 404 or "NotFound" in type(exc).__name__


def drop_case(pinecone_index, case_id: str) -> list[str]:
    """Delete both namespaces of a case. delete_case only empties them; this frees them, so a deleted
    case no longer counts toward the plan's namespace limit. A namespace that doesn't exist is skipped."""
    dropped = []
    for namespace in (case_namespace(case_id), manifest_namespace(case_id)):
        try:
            pinecone_index.delete_namespace(name=namespace)
        except Exception as exc:
            if is_not_found(exc):
                continue
            raise
        dropped.append(namespace)
    return dropped


def namespace_limit() -> int:
    value = os.getenv("PINECONE_NAMESPACE_LIMIT")
    return int(value) if value and value.strip().isdigit() and int(value) > 0 else NAMESPACE_LIMIT


def namespace_room_warning(pinecone_index, limit: int | None = None) -> str | None:
    """A warning when the index holds 90% or more of the namespace limit, else None."""
    limit = limit or namespace_limit()
    stats = pinecone_index.describe_index_stats()
    namespaces = stats.get("namespaces") if isinstance(stats, dict) else getattr(stats, "namespaces", None)
    count = len(namespaces or {})
    if count < math.ceil(limit * NAMESPACE_WARN_SHARE):
        return None
    return (f"Pinecone index has {count} namespaces, near or over the limit of {limit} (2 per case). "
            "Delete unused cases, or set PINECONE_NAMESPACE_LIMIT if your plan allows more "
            "(docs/PINECONE_CAPACITY.md).")
