"""Transport for the extraction LLM: one JSON-schema chat completion.

Any client that returns `LLMResponse` can be passed to the extractor, so tests
and offline runs use a fake one and never need an API key.
"""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol

from timeline_pipeline import config


class ExtractionError(Exception):
    pass


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # None = the provider didn't report a price


class LLMClient(Protocol):
    model: str

    def complete(
        self,
        messages: list[dict[str, str]],
        response_schema: dict,
        schema_name: str,
    ) -> LLMResponse:
        ...


RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER = 10.0


def _default_opener(request: urllib.request.Request, timeout: float) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace")
    except Exception:  # the body is best effort; the status is what matters
        return exc.reason or "no body"
    body = body.strip()
    return body[:500] if body else (exc.reason or "no body")


def _retry_delay(exc: urllib.error.HTTPError) -> float:
    header = exc.headers.get("Retry-After") if exc.headers else None
    if header:
        try:
            return min(max(float(header), 0.0), MAX_RETRY_AFTER)
        except ValueError:
            pass
    return 2.0


class CacheOnlyClient:
    """A client for $0 replays: it has a model name, so the cache key matches a normal run, but it
    never calls a model. A request the cache can't answer fails, so the document shows up as not
    extracted and the run is partial, instead of being paid for."""

    api_key = ""  # nothing to scrub from errors

    def __init__(self, model: str | None = None) -> None:
        self.model = model or config.EXTRACTION_MODEL
        if not self.model or self.model == "unset":
            raise ExtractionError(
                "no extraction model: set TIMELINE_EXTRACTION_MODEL (or pass model=...)"
            )

    def complete(self, messages: list[dict[str, str]], response_schema: dict,
                 schema_name: str) -> LLMResponse:
        raise ExtractionError(
            "--cache-only: no saved answer for this request, so it was not sent to the model"
        )


class OpenRouterClient:
    # Retries once on rate limits and 5xx. Validation retries live in the extractor, so a
    # malformed answer is corrected with the schema error instead of being resent unchanged.

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float = 90.0,
        temperature: float | None = None,
        max_tokens: int | None = None,
        opener: Callable[[urllib.request.Request, float], bytes] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY", "")
        if not self.api_key:
            raise ExtractionError(
                "OPENROUTER_API_KEY is not set; export it, or pass a fake LLMClient for offline runs"
            )

        self.model = model or config.EXTRACTION_MODEL
        if not self.model or self.model == "unset":
            raise ExtractionError(
                "no extraction model: set TIMELINE_EXTRACTION_MODEL (or pass model=...)"
            )

        self.base_url = (base_url or config.OPENROUTER_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.temperature = config.EXTRACTION_TEMPERATURE if temperature is None else temperature
        self.max_tokens = config.MAX_OUTPUT_TOKENS if max_tokens is None else max_tokens
        self._opener = opener or _default_opener
        self._sleep = sleeper

    def complete(
        self,
        messages: list[dict[str, str]],
        response_schema: dict,
        schema_name: str,
    ) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "usage": {"include": True},  # asks OpenRouter to return the call's cost
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": False, "schema": response_schema},
            },
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "X-Title": "claims-timeline-generator",
            },
            method="POST",
        )
        payload = self._post(request)

        choices = payload.get("choices") or []
        if not choices:
            raise ExtractionError("OpenRouter returned no choices")
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, list):  # some providers return content parts
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if not isinstance(content, str) or not content.strip():
            raise ExtractionError("OpenRouter returned an empty message")

        usage = payload.get("usage") or {}
        cost = usage.get("cost")
        return LLMResponse(
            content=content,
            model=payload.get("model") or self.model,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
        )

    def _post(self, request: urllib.request.Request) -> dict:
        for attempt in (1, 2):
            try:
                raw = self._opener(request, self.timeout)
            except urllib.error.HTTPError as exc:
                if attempt == 1 and exc.code in RETRY_STATUS:
                    self._sleep(_retry_delay(exc))
                    continue
                raise ExtractionError(
                    f"OpenRouter HTTP {exc.code}: {_error_detail(exc)}"
                ) from exc
            except urllib.error.URLError as exc:
                raise ExtractionError(f"could not reach OpenRouter: {exc.reason}") from exc
            except TimeoutError as exc:
                raise ExtractionError(f"OpenRouter timed out after {self.timeout:.0f}s") from exc
            except (OSError, http.client.HTTPException) as exc:  # connection dropped or reply cut off
                raise ExtractionError(f"OpenRouter connection failed: {type(exc).__name__}: {exc}") from exc

            try:
                payload = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ExtractionError("OpenRouter returned invalid JSON") from exc
            if not isinstance(payload, dict):
                raise ExtractionError("OpenRouter returned a JSON value that is not an object")
            return payload

        raise ExtractionError("OpenRouter request failed")  # the loop always returns or raises
