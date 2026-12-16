"""Versioned extraction prompt, rendered with the taxonomy from schema.py.

Keeping the taxonomy in code and injecting it here means the prompt, the
validators and the eval cannot drift apart.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from timeline_pipeline import config
from timeline_pipeline.schema import Artifact, taxonomy_markdown

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
TAXONOMY_PLACEHOLDER = "{{TAXONOMY}}"


class PromptNotFound(FileNotFoundError):
    pass


@lru_cache(maxsize=None)
def load_prompt_text(version: str = config.PROMPT_VERSION) -> str:
    path = PROMPTS_DIR / f"{version}.md"
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise PromptNotFound(
            f"prompt {version!r} not found at {path}; prompts live in {PROMPTS_DIR}"
        ) from exc


@lru_cache(maxsize=None)
def system_prompt(version: str = config.PROMPT_VERSION) -> str:
    text = load_prompt_text(version)
    taxonomy = taxonomy_markdown()
    if TAXONOMY_PLACEHOLDER in text:
        return text.replace(TAXONOMY_PLACEHOLDER, taxonomy)
    return f"{text}\n\n## Event types\n\n{taxonomy}"


def user_prompt(artifact: Artifact) -> str:
    lines = [
        f"DOCUMENT: {artifact.filename}",
        f"TYPE: {artifact.mime_type}",
    ]
    if artifact.metadata:
        hints = ", ".join(f"{key}={value}" for key, value in sorted(artifact.metadata.items()))
        lines.append(f"DOCUMENT METADATA (hints only, verify against the text): {hints}")
    lines.extend([
        "",
        "<document>",
        artifact.text,
        "</document>",
        "",
        "Return the ArtifactExtraction JSON for this document.",
    ])
    return "\n".join(lines)


def build_messages(artifact: Artifact, version: str = config.PROMPT_VERSION) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": system_prompt(version)},
        {"role": "user", "content": user_prompt(artifact)},
    ]
