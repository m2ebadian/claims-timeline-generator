"""The intermediary between the embedding model and the reranker.

    query -> dense top-N (embeddings, cosine)  \
                                                 > reciprocal-rank fusion -> top `candidates`
    query -> lexical top-N (BM25, exact dates) /                            -> reranker -> top `k`

One `CaseRetriever` covers exactly one case, so retrieval can never return
evidence from another claim (the SG-3 `case_id` isolation rule). The index is
in memory; a Chroma store can replace `_vectors` without changing `search()`.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from timeline_pipeline import config
from timeline_pipeline.retrieval.chunk import Chunk, chunk_case
from timeline_pipeline.retrieval.client import EmbeddingClient, RerankClient, RetrievalError
from timeline_pipeline.retrieval.lexical import BM25
from timeline_pipeline.schema import Case

RRF_K = 60  # standard reciprocal-rank-fusion constant


class EmbeddingCache:
    """sha256(model + text) -> vector on disk, so re-indexing a case costs nothing."""

    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory) if directory is not None else config.EMBEDDING_CACHE_DIR

    def _path(self, model: str, text: str) -> Path:
        key = hashlib.sha256(json.dumps([model, text], ensure_ascii=False).encode("utf-8")).hexdigest()
        return self.directory / f"{key}.json"

    def get(self, model: str, text: str) -> list[float] | None:
        try:
            vector = json.loads(self._path(model, text).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        if not isinstance(vector, list) or not vector:
            return None
        return [float(x) for x in vector]

    def put(self, model: str, text: str, vector: list[float]) -> None:
        path = self._path(model, text)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(vector), encoding="utf-8")
        tmp.replace(path)


@dataclass
class Hit:
    chunk: Chunk
    score: float  # rerank score when reranked, else the fused RRF score
    dense_rank: int | None = None  # 1-based; None = not in that list
    lexical_rank: int | None = None
    fused_rank: int | None = None
    rerank_score: float | None = None

    def to_dict(self) -> dict:
        c = self.chunk
        return {
            "chunk_id": c.chunk_id,
            "artifact_id": c.artifact_id,
            "filename": c.filename,
            "page": c.page,
            "char_start": c.char_start,
            "char_end": c.char_end,
            "score": round(self.score, 6),
            "dense_rank": self.dense_rank,
            "lexical_rank": self.lexical_rank,
            "fused_rank": self.fused_rank,
            "rerank_score": None if self.rerank_score is None else round(self.rerank_score, 6),
            "text": c.text,
        }


@dataclass
class IndexStats:
    chunks: int = 0
    embedded: int = 0  # paid embedding calls' inputs
    cached: int = 0
    skipped_artifacts: list[str] = field(default_factory=list)  # needs_ocr / blank


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _ranks(scores: list[float], limit: int, positive_only: bool = False) -> dict[int, int]:
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    if positive_only:
        order = [i for i in order if scores[i] > 0]
    return {i: rank for rank, i in enumerate(order[:limit], start=1)}


class CaseRetriever:
    def __init__(
        self,
        case: Case,
        embedder: EmbeddingClient,
        reranker: RerankClient | None = None,
        cache: EmbeddingCache | None = None,
        **chunk_kwargs,
    ) -> None:
        self.case = case
        self.embedder = embedder
        self.reranker = reranker
        self.cache = cache
        self.chunks = chunk_case(case, **chunk_kwargs)
        self.stats = IndexStats(
            chunks=len(self.chunks),
            skipped_artifacts=[
                a.filename for a in case.artifacts if a.needs_ocr or not a.text.strip()
            ],
        )
        self._bm25 = BM25([c.text for c in self.chunks])
        self._vectors = self._embed_chunks()

    def _embed_chunks(self) -> list[list[float]]:
        model = self.embedder.model
        vectors: list[list[float] | None] = [None] * len(self.chunks)
        missing: list[int] = []
        for i, chunk in enumerate(self.chunks):
            hit = self.cache.get(model, chunk.text) if self.cache else None
            if hit is None:
                missing.append(i)
            else:
                vectors[i] = hit
                self.stats.cached += 1
        if missing:
            fresh = self.embedder.embed([self.chunks[i].text for i in missing])
            if len(fresh) != len(missing):
                raise RetrievalError(f"expected {len(missing)} embeddings, got {len(fresh)}")
            for i, vector in zip(missing, fresh):
                vectors[i] = vector
                if self.cache:
                    self.cache.put(model, self.chunks[i].text, vector)
            self.stats.embedded = len(missing)
        return [v for v in vectors if v is not None]

    def search(self, query: str, k: int = 5, candidates: int = 20, rerank: bool = True) -> list[Hit]:
        """Hybrid search inside this case; reranks the fused candidates when a
        reranker is configured and `rerank` is true."""
        if not self.chunks or not query.strip():
            return []
        pool = max(candidates, k)

        query_vector = self.embedder.embed([query])[0]
        dense = _ranks([_cosine(query_vector, v) for v in self._vectors], pool)
        lexical = _ranks(self._bm25.scores(query), pool, positive_only=True)

        fused_scores: dict[int, float] = {}
        for ranks in (dense, lexical):
            for i, rank in ranks.items():
                fused_scores[i] = fused_scores.get(i, 0.0) + 1.0 / (RRF_K + rank)
        fused = sorted(fused_scores, key=lambda i: fused_scores[i], reverse=True)[:pool]

        hits = [
            Hit(
                chunk=self.chunks[i],
                score=fused_scores[i],
                dense_rank=dense.get(i),
                lexical_rank=lexical.get(i),
                fused_rank=rank,
            )
            for rank, i in enumerate(fused, start=1)
        ]

        if not (rerank and self.reranker and hits):
            return hits[:k]

        results = self.reranker.rerank(query, [h.chunk.text for h in hits], top_n=min(k, len(hits)))
        reranked: list[Hit] = []
        for result in results:
            hit = hits[result.index]
            hit.rerank_score = result.score
            hit.score = result.score
            reranked.append(hit)
        return reranked[:k]
