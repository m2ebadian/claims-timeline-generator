"""Caches extraction responses using the prompt, schema and model settings."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from timeline_pipeline import config
from timeline_pipeline.extraction.client import LLMResponse
from timeline_pipeline.schema import SCHEMA_VERSION


class ExtractionCache:
    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory) if directory is not None else config.CACHE_DIR

    def key(
        self,
        messages: list[dict[str, str]],
        schema: dict,
        schema_name: str,
        model: str,
        prompt_version: str = config.PROMPT_VERSION,
        temperature: float = config.EXTRACTION_TEMPERATURE,
        max_tokens: int = config.MAX_OUTPUT_TOKENS,
    ) -> str:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "prompt_version": prompt_version,
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
            "response_schema": schema,
            "schema_name": schema_name,
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def keys(self, messages: list[dict[str, str]], key_messages: list[dict[str, str]] | None = None,
             **settings) -> list[str]:
        """Keys to try, best first: the prompt with a fixed passage order, then the prompt as sent when it
        differs, so answers cached before the order was fixed (Pinecone's own order) still hit."""
        key = self.key(messages=key_messages or messages, **settings)
        if key_messages is None or key_messages == messages:
            return [key]
        return [key, self.key(messages=messages, **settings)]

    def path_for(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, key: str) -> LLMResponse | None:
        path = self.path_for(key)
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None  # a damaged cache entry is a miss, never an error
        content = entry.get("content")
        if not isinstance(content, str) or not content.strip():
            return None
        return LLMResponse(
            content=content,
            model=str(entry.get("model", "")),
            input_tokens=int(entry.get("input_tokens") or 0),
            output_tokens=int(entry.get("output_tokens") or 0),
        )

    def put(
        self,
        key: str,
        response: LLMResponse,
        prompt_version: str = config.PROMPT_VERSION,
    ) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        entry = {
            "schema_version": SCHEMA_VERSION,
            "prompt_version": prompt_version,
            "model": response.model,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "content": response.content,
        }
        path = self.path_for(key)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
