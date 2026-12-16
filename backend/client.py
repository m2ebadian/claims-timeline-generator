# Small HTTP client for backend/api.py. The Streamlit UI talks to the backend only through this.
# Responses are plain JSON dicts, the same shapes the API returns.

import os

import requests
from pydantic import BaseModel

DEFAULT_API_URL = "http://127.0.0.1:8000"
TIMEOUT = 60  # seconds, for everything except a pipeline run
RUN_TIMEOUT = 60 * 30  # a run makes one model call per document, so allow a long time


class ApiError(Exception):
    """The backend refused the request or couldn't be reached. The message is safe to show."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ApiClient:
    def __init__(self, base_url: str | None = None, session=None):
        # session: anything with a requests-style .request(); tests pass FastAPI's TestClient
        self.base_url = (base_url if base_url is not None else os.getenv("API_URL", DEFAULT_API_URL)).rstrip("/")
        self._uses_requests = session is None
        self.session = session if session is not None else requests.Session()
        # API_TOKEN: sent with every request when the backend requires one (deployed app)
        self.token = os.getenv("API_TOKEN") or None

    def _request(self, method: str, path: str, *, timeout: float = TIMEOUT, **kwargs):
        if self._uses_requests:
            kwargs["timeout"] = timeout
        if self.token:
            kwargs["headers"] = {**kwargs.get("headers", {}), "X-API-Token": self.token}
        try:
            response = self.session.request(method, self.base_url + path, **kwargs)
        except requests.RequestException as e:
            raise ApiError(f"can't reach the backend at {self.base_url} ({type(e).__name__}). "
                           "Is `uv run uvicorn backend.api:app` running?") from e

        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ApiError(f"{detail}" if isinstance(detail, str) else str(detail), response.status_code)

        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def health(self) -> bool:
        try:
            return self._request("GET", "/health", timeout=3) == {"status": "ok"}
        except ApiError:
            return False

    def list_cases(self) -> list[dict]:
        return self._request("GET", "/cases")

    def create_case(self, title: str) -> str:
        return self._request("POST", "/cases", json={"title": title})["case_id"]

    def get_case(self, case_id: str) -> dict:
        return self._request("GET", f"/cases/{case_id}")

    def rename_case(self, case_id: str, title: str) -> dict:
        return self._request("PATCH", f"/cases/{case_id}", json={"title": title})

    def set_excluded(self, case_id: str, artifact_ids: list[str]) -> dict:
        return self._request("PATCH", f"/cases/{case_id}", json={"excluded": artifact_ids})

    def delete_case(self, case_id: str) -> None:
        self._request("DELETE", f"/cases/{case_id}")

    def upload(self, case_id: str, files: list[tuple[str, bytes]], has_header: bool | None = None) -> dict:
        """files: (filename, content) pairs. has_header: a CSV's first row is column names
        (None: not said). Returns the ingestion report."""
        parts = [("files", (name, data)) for name, data in files]
        data = {} if has_header is None else {"has_header": "true" if has_header else "false"}
        return self._request("POST", f"/cases/{case_id}/artifacts", files=parts, data=data)

    def remove_source(self, case_id: str, artifact_id: str) -> dict:
        return self._request("DELETE", f"/cases/{case_id}/artifacts/{artifact_id}")

    def run(self, case_id: str, model: str | None = None, verify: bool = False) -> dict:
        # verify: SG-5, check doubtful events against passages searched in Pinecone (extra model calls)
        body = {"model": model or None}
        if verify:
            body["verify"] = True
        return self._request("POST", f"/cases/{case_id}/run", json=body, timeout=RUN_TIMEOUT)

    def start_run(self, case_id: str, model: str | None = None, verify: bool = False) -> dict:
        """Issue #39: start a run in the background; returns the job status."""
        body = {"model": model or None}
        if verify:
            body["verify"] = True
        return self._request("POST", f"/cases/{case_id}/run/start", json=body)

    def run_status(self, case_id: str) -> dict:
        """state: idle | running | done | failed | cancelled, with done / total documents."""
        return self._request("GET", f"/cases/{case_id}/run/status", timeout=10)

    def cancel_run(self, case_id: str) -> dict:
        return self._request("POST", f"/cases/{case_id}/run/cancel")

    def config(self) -> dict:
        """The backend's settings the UI shows, e.g. default_model (#45)."""
        return self._request("GET", "/config")

    def set_ocr(self, enabled: bool) -> dict:
        """Issue #19: turn OCR on or off; the backend saves it, so it survives a restart."""
        return self._request("PUT", "/config", json={"ocr": enabled})

    def set_theme(self, theme: str) -> dict:
        """The chosen look; the backend saves it, so it survives a restart."""
        return self._request("PUT", "/config", json={"theme": theme})

    def reviews(self, case_id: str) -> dict:
        """Issue #49: event_id -> the reviewer's decision (confirmed / edited / rejected)."""
        return self._request("GET", f"/cases/{case_id}/reviews")

    def save_review(self, case_id: str, event_id: str, decision: str, by: str,
                    edits: dict | None = None, note: str = "") -> dict:
        body = {"decision": decision, "by": by, "edits": edits or {}, "note": note}
        return self._request("PUT", f"/cases/{case_id}/reviews/{event_id}", json=body)

    def undo_review(self, case_id: str, event_id: str) -> None:
        self._request("DELETE", f"/cases/{case_id}/reviews/{event_id}")

    def ask(self, case_id: str, question: str, model: str | None = None) -> dict:
        """Issue #16: answer a question from the case's documents (one model call)."""
        return self._request("POST", f"/cases/{case_id}/ask", json={"question": question, "model": model or None},
                             timeout=RUN_TIMEOUT)

    def questions(self, case_id: str) -> list[dict]:
        """SG-14: the questions asked about a case, oldest first, with answers and costs."""
        return self._request("GET", f"/cases/{case_id}/questions")

    def get_run(self, case_id: str) -> dict | None:
        try:
            return self._request("GET", f"/cases/{case_id}/run")
        except ApiError as e:
            if e.status == 404:
                return None
            raise

    def import_run(self, title: str, case: BaseModel, timeline: BaseModel, run_report: BaseModel | None) -> str:
        body = {
            "title": title,
            "case": case.model_dump(mode="json"),
            "timeline": timeline.model_dump(mode="json"),
            "run_report": run_report.model_dump(mode="json") if run_report is not None else None,
        }
        return self._request("POST", "/cases/import", json=body)["case_id"]
