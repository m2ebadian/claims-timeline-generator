"""Transport for retrieval: OpenRouter embeddings and rerank, stdlib only.

Both clients sit behind small protocols so the retriever runs offline in tests
with fakes, the same way the extractor takes any `LLMClient`.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol

from timeline_pipeline import config
from timeline_pipeline.extraction.client import (
    RETRY_STATUS,
    _default_opener,
    _error_detail,
    _retry_delay,
)

Opener = Callable[[urllib.request.Request, float], bytes]


class RetrievalError(Exception):
    """An embedding or rerank call could not produce a usable answer."""


@dataclass(frozen=True)
class RerankResult:
    index: int  # position in the documents list that was sent
    score: float


class EmbeddingClient(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class RerankClient(Protocol):
    model: str

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankResult]:
        ...


class _OpenRouterTransport:
    def __init__(
        self,
        api_key: str | None,
        base_url: str | None,
        timeout: float,
        opener: Opener | None,
        sleeper: Callable[[float], None],
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY", "")
        if not self.api_key:
            raise RetrievalError("OPENROUTER_API_KEY is not set")
        self.base_url = (base_url or config.OPENROUTER_BASE_URL).rstrip("/")
        self.timeout = timeout
        self._opener = opener or _default_opener
        self._sleep = sleeper

    def post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(
            f"{self.base_url}/{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "X-Title": "claims-timeline-generator",
            },
            method="POST",
        )
        for attempt in (1, 2):
            try:
                raw = self._opener(request, self.timeout)
            except urllib.error.HTTPError as exc:
                if attempt == 1 and exc.code in RETRY_STATUS:
                    self._sleep(_retry_delay(exc))
                    continue
                raise RetrievalError(f"OpenRouter /{path} HTTP {exc.code}: {_error_detail(exc)}") from exc
            except urllib.error.URLError as exc:
                raise RetrievalError(f"could not reach OpenRouter: {exc.reason}") from exc
            except TimeoutError as exc:
                raise RetrievalError(f"OpenRouter /{path} timed out after {self.timeout:.0f}s") from exc
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise RetrievalError(f"OpenRouter /{path} returned invalid JSON") from exc
            if not isinstance(payload, dict):
                raise RetrievalError(f"OpenRouter /{path} returned a non-object")
            if "error" in payload and not payload.get("data") and not payload.get("results"):
                raise RetrievalError(f"OpenRouter /{path} error: {str(payload['error'])[:500]}")
            return payload
        raise RetrievalError("OpenRouter request failed")  # unreachable


def _require_model(model: str | None, default: str, env: str) -> str:
    chosen = model or default
    if not chosen or chosen == "unset":
        raise RetrievalError(f"no model: set {env} (or pass model=...)")
    return chosen


class OpenRouterEmbeddingClient:
    """POST /embeddings (OpenAI-compatible). Batches inputs, keeps input order."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float = 60.0,
        batch_size: int = 64,
        opener: Opener | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = _require_model(model, config.EMBEDDING_MODEL, "TIMELINE_EMBEDDING_MODEL")
        self.batch_size = batch_size
        self._transport = _OpenRouterTransport(api_key, base_url, timeout, opener, sleeper)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            payload = self._transport.post("embeddings", {"model": self.model, "input": batch})
            data = payload.get("data")
            if not isinstance(data, list) or len(data) != len(batch):
                got = len(data) if isinstance(data, list) else 0
                raise RetrievalError(f"expected {len(batch)} embeddings, got {got}")
            ordered = sorted(data, key=lambda item: int(item.get("index", 0)))
            for item in ordered:
                vector = item.get("embedding")
                if not isinstance(vector, list) or not vector:
                    raise RetrievalError("OpenRouter returned an empty embedding")
                vectors.append([float(x) for x in vector])
        return vectors


class OpenRouterRerankClient:
    """POST /rerank (Cohere-style: query + documents -> index/relevance_score)."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float = 60.0,
        opener: Opener | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = _require_model(model, config.RERANK_MODEL, "TIMELINE_RERANK_MODEL")
        self._transport = _OpenRouterTransport(api_key, base_url, timeout, opener, sleeper)

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankResult]:
        if not documents:
            return []
        payload = self._transport.post(
            "rerank",
            {"model": self.model, "query": query, "documents": documents, "top_n": top_n},
        )
        items = payload.get("results") or payload.get("data")
        if not isinstance(items, list):
            raise RetrievalError("OpenRouter /rerank returned no results list")
        results: list[RerankResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            index = item.get("index")
            score = item.get("relevance_score", item.get("score"))
            if not isinstance(index, int) or not 0 <= index < len(documents) or score is None:
                raise RetrievalError(f"OpenRouter /rerank returned a malformed result: {item!r}"[:300])
            results.append(RerankResult(index=index, score=float(score)))
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_n]
