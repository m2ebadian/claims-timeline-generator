# SG-5 optional reranker: OpenRouter /rerank (Cohere-style: query + documents -> index + score).
# Model from TIMELINE_RERANK_MODEL, e.g. mongodb/rerank-2.5-lite (Voyage's rerank-2.5-lite, which
# OpenRouter lists under MongoDB). Standard library only, so verification runs without LlamaIndex.

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol

from timeline_pipeline import config
from timeline_pipeline.retrieval.errors import RetrievalError

Opener = Callable[[urllib.request.Request, float], bytes]


@dataclass(frozen=True)
class RerankResult:
    index: int  # position in the documents that were sent
    score: float


class Reranker(Protocol):
    model: str

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankResult]:
        ...


def default_opener(request: urllib.request.Request, timeout: float) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class OpenRouterReranker:
    def __init__(self, model: str | None = None, api_key: str | None = None, base_url: str | None = None,
                 timeout: float = 60.0, opener: Opener | None = None) -> None:
        self.model = model or config.RERANK_MODEL
        if not self.model or self.model == "unset":
            raise RetrievalError("no rerank model: set TIMELINE_RERANK_MODEL (e.g. mongodb/rerank-2.5-lite)")
        self.api_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY", "")
        if not self.api_key:
            raise RetrievalError("OPENROUTER_API_KEY is not set")
        self.base_url = (base_url or config.OPENROUTER_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.opener = opener or default_opener

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankResult]:
        if not documents:
            return []
        body = json.dumps({"model": self.model, "query": query, "documents": documents, "top_n": top_n}).encode()
        request = urllib.request.Request(f"{self.base_url}/rerank", data=body, method="POST", headers={
            "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        try:
            payload = json.loads(self.opener(request, self.timeout))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300] if exc.fp else ""
            raise RetrievalError(f"OpenRouter /rerank HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise RetrievalError(f"OpenRouter /rerank failed: {exc}") from exc

        items = payload.get("results") or payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise RetrievalError(f"OpenRouter /rerank returned no results list: {str(payload)[:200]}")
        results = []
        for item in items:
            index = item.get("index") if isinstance(item, dict) else None
            score = item.get("relevance_score", item.get("score")) if isinstance(item, dict) else None
            if not isinstance(index, int) or not 0 <= index < len(documents) or score is None:
                raise RetrievalError(f"OpenRouter /rerank returned a malformed result: {item!r}"[:300])
            results.append(RerankResult(index=index, score=float(score)))
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_n]
