"""OCR for images and scanned PDF pages (SG-12, D4): Azure Document Intelligence, Read model.

Off unless TIMELINE_OCR=1, so no run sends files to Azure (or uses its page quota) just
because the keys are in .env. The endpoint and key come from AZURE_DOCINTEL_ENDPOINT and
AZURE_DOCINTEL_KEY (scripts/setup_azure_ocr.ps1 writes them).

Results are cached by the file's bytes, the pages asked for and the model: Artifact.text has to
stay the same on every run (evidence offsets, the extraction cache and the Pinecone manifest
all depend on it), and Azure isn't guaranteed to return identical text twice. A cached file
costs nothing and works without the keys.
"""
import hashlib
import json
import os
import time
from pathlib import Path
from typing import NamedTuple, Protocol

import requests

API_VERSION = "2024-11-30"
MODEL = "prebuilt-read"
OCR_NAME = f"azure-docintel/{MODEL}/{API_VERSION}"  # saved in Artifact.metadata["ocr"]


class OcrError(Exception):
    pass


class OcrRead(NamedTuple):
    texts: dict[int, str]  # page number (1-based) -> text
    # page number -> share of that page's characters Azure marked as handwritten (0..1)
    handwritten: dict[int, float] = {}


class OcrClient(Protocol):
    name: str

    def read_pages(self, data: bytes, pages: list[int] | None = None) -> OcrRead:
        """pages=None reads the whole file."""
        ...


def enabled() -> bool:
    return os.getenv("TIMELINE_OCR", "0") == "1"


def cache_dir() -> Path:
    return Path(os.getenv("TIMELINE_OCR_CACHE_DIR", ".cache/ocr"))


def page_spec(pages: list[int] | None) -> str:
    return "all" if pages is None else ",".join(str(p) for p in sorted(set(pages)))


class AzureReadClient:
    name = OCR_NAME

    def __init__(self, endpoint: str, key: str, session: requests.Session | None = None,
                 poll_seconds: float = 1.0, timeout_seconds: float = 180.0):
        self.endpoint = endpoint.rstrip("/")
        self.key = key
        self.session = session or requests.Session()
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds

    def read_pages(self, data: bytes, pages: list[int] | None = None) -> OcrRead:
        url = f"{self.endpoint}/documentintelligence/documentModels/{MODEL}:analyze"
        params = {"api-version": API_VERSION}
        if pages is not None:
            params["pages"] = page_spec(pages)
        headers = {"Ocp-Apim-Subscription-Key": self.key, "Content-Type": "application/octet-stream"}

        deadline = time.monotonic() + self.timeout_seconds
        while True:
            try:
                response = self.session.post(url, params=params, data=data, headers=headers, timeout=60)
            except requests.RequestException as e:
                raise OcrError(f"couldn't reach Azure: {e}") from e
            # the free tier allows about 20 requests a minute: wait as told and send again
            if response.status_code != 429 or time.monotonic() > deadline:
                break
            time.sleep(retry_after(response))
        if response.status_code != 202:
            raise OcrError(describe(response))

        operation = response.headers.get("Operation-Location")
        if not operation:
            raise OcrError("Azure accepted the file but gave no Operation-Location to poll")
        wait = self.poll_seconds
        while True:
            time.sleep(wait)
            wait = self.poll_seconds
            try:
                poll = self.session.get(operation, headers={"Ocp-Apim-Subscription-Key": self.key}, timeout=60)
            except requests.RequestException as e:
                raise OcrError(f"couldn't reach Azure: {e}") from e

            if poll.status_code == 429:  # free tier rate limit: wait and ask again
                wait = retry_after(poll)
            elif poll.status_code != 200:
                raise OcrError(describe(poll))
            else:
                body = poll.json()
                status = body.get("status")
                if status == "succeeded":
                    result = body.get("analyzeResult") or {}
                    return OcrRead(page_texts(result), handwritten_shares(result))
                if status == "failed":
                    raise OcrError(f"Azure couldn't read the file: {body.get('error')}")

            if time.monotonic() > deadline:
                raise OcrError(f"Azure didn't finish within {self.timeout_seconds:.0f}s")


def retry_after(response: requests.Response) -> float:
    try:
        return min(max(float(response.headers.get("Retry-After", 2)), 1.0), 60.0)
    except ValueError:
        return 2.0


def describe(response: requests.Response) -> str:
    try:
        error = response.json().get("error") or {}
        detail = f"{error.get('code')}: {error.get('message')}"
    except ValueError:
        detail = response.text[:200]
    return f"Azure answered {response.status_code} ({detail})"


def page_texts(analyze_result: dict) -> dict[int, str]:
    # one line per OCR line; Read already returns lines in reading order
    texts = {}
    for page in analyze_result.get("pages") or []:
        lines = [line.get("content", "") for line in page.get("lines") or []]
        texts[int(page["pageNumber"])] = "\n".join(lines).strip()
    return texts


def overlap(start: int, end: int, spans: list[dict]) -> int:
    total = 0
    for span in spans:
        s, e = span.get("offset", 0), span.get("offset", 0) + span.get("length", 0)
        total += max(0, min(end, e) - max(start, s))
    return total


def handwritten_shares(analyze_result: dict) -> dict[int, float]:
    # Read tags spans of analyzeResult.content with styles[].isHandwritten; pages[].spans say
    # which part of content each page is. share = handwritten characters / page characters
    handwritten = []
    for style in analyze_result.get("styles") or []:
        if style.get("isHandwritten"):
            handwritten += style.get("spans") or []

    shares = {}
    for page in analyze_result.get("pages") or []:
        page_chars = hand_chars = 0
        for span in page.get("spans") or []:
            start = span.get("offset", 0)
            end = start + span.get("length", 0)
            page_chars += end - start
            hand_chars += overlap(start, end, handwritten)
        shares[int(page["pageNumber"])] = round(hand_chars / page_chars, 3) if page_chars else 0.0
    return shares


class MissingKeysClient:
    # TIMELINE_OCR=1 without keys: cached files still load, anything new fails with this message
    name = OCR_NAME

    def read_pages(self, data: bytes, pages: list[int] | None = None) -> OcrRead:
        raise OcrError("TIMELINE_OCR=1 but AZURE_DOCINTEL_ENDPOINT / AZURE_DOCINTEL_KEY aren't set")


def make_client() -> OcrClient:
    # tests swap this for a fake
    endpoint = os.getenv("AZURE_DOCINTEL_ENDPOINT", "").strip()
    key = os.getenv("AZURE_DOCINTEL_KEY", "").strip()
    if not endpoint or not key:
        return MissingKeysClient()
    return AzureReadClient(endpoint, key)


class OcrCache:
    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def path(self, name: str, data: bytes, pages: list[int] | None) -> Path:
        digest = hashlib.sha256()
        digest.update(f"{name}\0{page_spec(pages)}\0".encode())
        digest.update(data)
        return self.directory / f"{digest.hexdigest()}.json"

    def get(self, name: str, data: bytes, pages: list[int] | None) -> OcrRead | None:
        path = self.path(name, data, pages)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        texts = {int(number): text for number, text in saved["pages"].items()}
        # entries saved before handwriting was recorded have no "handwritten"
        handwritten = {int(number): share for number, share in (saved.get("handwritten") or {}).items()}
        return OcrRead(texts, handwritten)

    def put(self, name: str, data: bytes, pages: list[int] | None, read: OcrRead) -> None:
        path = self.path(name, data, pages)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        saved = {"ocr": name, "pages_requested": page_spec(pages),
                 "pages": {str(n): t for n, t in sorted(read.texts.items())},
                 "handwritten": {str(n): s for n, s in sorted(read.handwritten.items())}}
        tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)


class Ocr:
    def __init__(self, client: OcrClient, cache: OcrCache):
        self.client = client
        self.cache = cache

    @property
    def name(self) -> str:
        return self.client.name

    def read_pages(self, data: bytes, pages: list[int] | None = None) -> OcrRead:
        cached = self.cache.get(self.name, data, pages)
        if cached is not None:
            return cached
        read = self.client.read_pages(data, pages)
        self.cache.put(self.name, data, pages, read)
        return read


def handwritten_label(read: OcrRead, pages: list[int]) -> str | None:
    # share of the OCR'd characters (over the given pages) that Azure marked handwritten.
    # None when the result predates handwriting detection
    if not read.handwritten:
        return None
    chars = sum(len(read.texts.get(n, "")) for n in pages)
    if chars == 0:
        return "0.00"
    hand = sum(len(read.texts.get(n, "")) * read.handwritten.get(n, 0.0) for n in pages)
    return f"{hand / chars:.2f}"


def get_ocr() -> Ocr | None:
    if not enabled():
        return None
    return Ocr(make_client(), OcrCache(cache_dir()))
