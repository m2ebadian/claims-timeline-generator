"""The API keys a reviewer types in the UI, kept in Streamlit's secrets.toml.

Streamlit reads ./.streamlit/secrets.toml from its working directory, so the frontend writes
there and the API reads the same file (both run from /app in Docker and share a volume).
shortcut: a file only reaches both containers under compose (the `secrets` volume); the Azure
deployment passes keys as Container Apps secrets instead, so the panel needs a shared Azure
Files mount for /app/secrets before it works there.
"""
import json
import os
import tomllib
from pathlib import Path

# TIMELINE_SECRETS_FILE points tests (or another layout) elsewhere
SECRETS_FILE = Path(os.getenv("TIMELINE_SECRETS_FILE", ".streamlit/secrets.toml"))
KEYS = ("OPENROUTER_API_KEY", "AZURE_DOCINTEL_ENDPOINT", "AZURE_DOCINTEL_KEY", "PINECONE_API_KEY")


def load() -> dict[str, str]:
    """The saved keys; "" when the file or a key is missing."""
    data = _read_all()
    return {name: str(data.get(name) or "") for name in KEYS}


def save(values: dict[str, str]) -> None:
    """Save our keys, leaving any other secrets in the file untouched."""
    data = _read_all()
    for name in KEYS:
        if values.get(name):
            data[name] = values[name]
        else:
            data.pop(name, None)
    SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRETS_FILE.with_name(SECRETS_FILE.name + ".tmp")
    tmp.write_text(_dump(data), encoding="utf-8")
    os.replace(tmp, SECRETS_FILE)


def apply() -> None:
    """Let a saved key win over .env for the next model, Pinecone or OCR call."""
    # shortcut: an emptied key only takes effect after a restart; upgrade if clearing keys in-app matters
    for name, value in load().items():
        if value:
            os.environ[name] = value


def _read_all() -> dict:
    try:
        return tomllib.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _dump(data: dict) -> str:
    lines: list[str] = []
    _write_table(data, "", lines)
    return "\n".join(lines).strip() + "\n"


def _write_table(table: dict, prefix: str, lines: list[str]) -> None:
    for key, value in table.items():
        if not isinstance(value, dict):
            lines.append(f"{key} = {_value(value)}")
    for key, value in table.items():
        if isinstance(value, dict):
            lines.append(f"\n[{prefix}{key}]")
            _write_table(value, f"{prefix}{key}.", lines)


def _value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    return json.dumps(str(value))
