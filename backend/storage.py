# storage/<case_id>/case.json
# storage/<case_id>/run.json                      (latest pipeline run, if any)
# storage/<case_id>/summary.json                  (small list entry, rebuilt on every save: issue #38)
# storage/<case_id>/reviews.json                  (reviewer decisions per event_id: issue #49)
# storage/<case_id>/artifacts/<artifact_id>/original
# storage/settings.json                           (the reviewer's choices, e.g. OCR: issue #19)

import hashlib
import json
import os
import re
import shutil
import threading
from pathlib import Path

from backend.models import DEFAULT_TITLE, CaseRecord, CaseSummary, Review, SavedRun, StoredFile
from timeline_pipeline.schema import Case, make_artifact_id

REPO = Path(__file__).resolve().parents[1]
STORAGE_DIR = Path(os.environ.get("CASES_DIR", REPO / "storage"))

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES = 50
CHUNK_SIZE = 1024 * 1024

CASE_ID_PATTERN = re.compile(r"case-[0-9a-f]{32}")

# one lock per case (only works with a single server process)
_locks = {}
_locks_guard = threading.Lock()


class CaseNotFound(Exception):
    pass


class FileTooLarge(Exception):
    pass


def case_lock(case_id: str) -> threading.Lock:
    with _locks_guard:
        if case_id not in _locks:
            _locks[case_id] = threading.Lock()
        return _locks[case_id]


def case_dir(case_id: str) -> Path:
    # case_id comes from the url, so check it before using it as a folder name
    if not CASE_ID_PATTERN.fullmatch(case_id):
        raise CaseNotFound(case_id)
    return STORAGE_DIR / case_id


def artifact_dir(case_id: str, artifact_id: str) -> Path:
    return case_dir(case_id) / "artifacts" / artifact_id


def write_atomic(path: Path, text: str) -> None:
    # write a temp file then swap it in, so a crash can't leave half a file
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load_settings() -> dict:
    """The reviewer's choices that outlive a restart (issue #19); {} before anything is saved."""
    try:
        return json.loads((STORAGE_DIR / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    write_atomic(STORAGE_DIR / "settings.json", json.dumps(settings, ensure_ascii=False, indent=1))


def create_case(title: str = DEFAULT_TITLE) -> Case:
    case = Case()
    case_dir(case.case_id).mkdir(parents=True)
    save_record(CaseRecord(case=case, title=title))
    return case


def list_records() -> list[CaseRecord]:
    if not STORAGE_DIR.exists():
        return []

    records = []
    for folder in sorted(STORAGE_DIR.iterdir()):
        if not (folder.is_dir() and CASE_ID_PATTERN.fullmatch(folder.name)):
            continue
        try:
            records.append(load_record(folder.name))
        except (CaseNotFound, ValueError):
            continue  # half-created or unreadable case: skip it rather than break the list
    return sorted(records, key=lambda r: r.created_at)


def delete_case(case_id: str) -> None:
    folder = case_dir(case_id)
    if not (folder / "case.json").exists():
        raise CaseNotFound(case_id)
    shutil.rmtree(folder)
    with _locks_guard:
        _locks.pop(case_id, None)


def save_run(case_id: str, run: SavedRun) -> None:
    write_atomic(case_dir(case_id) / "run.json", run.model_dump_json(indent=2))
    refresh_summary(case_id)


def load_run(case_id: str) -> SavedRun | None:
    path = case_dir(case_id) / "run.json"
    if not path.exists():
        return None
    return SavedRun.model_validate_json(path.read_text(encoding="utf-8"))


def append_question(case_id: str, line: str) -> None:
    # SG-14: one JSON line per question asked (answer, evidence, cost), oldest first
    with (case_dir(case_id) / "questions.jsonl").open("a", encoding="utf-8") as f:
        f.write(line.rstrip("\n") + "\n")


def load_questions(case_id: str) -> list[str]:
    path = case_dir(case_id) / "questions.jsonl"
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save_record(record: CaseRecord) -> None:
    path = case_dir(record.case.case_id) / "case.json"
    write_atomic(path, record.model_dump_json(indent=2))
    refresh_summary(record.case.case_id, record)


def load_record(case_id: str) -> CaseRecord:
    path = case_dir(case_id) / "case.json"
    if not path.exists():
        raise CaseNotFound(case_id)
    return CaseRecord.model_validate_json(path.read_text(encoding="utf-8"))


def save_upload(case_id: str, filename: str, file) -> tuple[StoredFile, Path]:
    artifact_id = make_artifact_id()
    folder = artifact_dir(case_id, artifact_id)
    folder.mkdir(parents=True)
    path = folder / "original"

    sha = hashlib.sha256()
    size = 0

    try:
        with path.open("wb") as out:
            while True:
                chunk = file.read(CHUNK_SIZE)
                if not chunk:
                    break

                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    max_mb = MAX_FILE_BYTES // (1024 * 1024)
                    raise FileTooLarge(f"{filename} is over {max_mb} MB")

                sha.update(chunk)
                out.write(chunk)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise

    stored = StoredFile(
        artifact_id=artifact_id,
        filename=filename,
        size_bytes=size,
        sha256=sha.hexdigest(),
    )
    return stored, path


def delete_uploads(case_id: str, artifact_ids: list[str]) -> None:
    for artifact_id in artifact_ids:
        shutil.rmtree(artifact_dir(case_id, artifact_id), ignore_errors=True)


# ---------------------------------------------------------------------------
# Reviewer decisions (issue #49)
# ---------------------------------------------------------------------------
def load_reviews(case_id: str) -> dict[str, Review]:
    path = case_dir(case_id) / "reviews.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {event_id: Review.model_validate(value) for event_id, value in data.items()}


def save_reviews(case_id: str, reviews: dict[str, Review]) -> None:
    data = {event_id: review.model_dump(mode="json") for event_id, review in reviews.items()}
    write_atomic(case_dir(case_id) / "reviews.json", json.dumps(data, indent=2))
    refresh_summary(case_id)


# ---------------------------------------------------------------------------
# Case list summaries (issue #38): GET /cases reads one small file per case
# ---------------------------------------------------------------------------
LOW_CONFIDENCE = 0.5  # same limit as the UI (frontend/review.py)


def event_needs_review(event: dict, verdict: str | None = None) -> bool:
    """Same rule as the UI's needs_review: a disagreement, a gap, an ungrounded quote, low confidence,
    a verifier that corrected or couldn't confirm it, no date, or a date that was worked out."""
    flags = set(event.get("flags") or [])
    if flags & {"contradiction", "gap", "ungrounded"} or event.get("conflicts"):
        return True
    if (event.get("confidence") or 0.0) < LOW_CONFIDENCE or verdict in ("corrected", "unsupported"):
        return True
    return not event.get("event_date") or (event.get("date_basis") or "explicit") != "explicit"


def build_summary(record: CaseRecord, run: SavedRun | None, reviews: dict[str, Review]) -> CaseSummary:
    to_review, reviewed = None, 0
    if run is not None:
        report = run.run_report.model_dump(mode="json") if run.run_report else {}
        verdicts = {e.get("event_id"): e.get("verdict")
                    for e in ((report.get("verification") or {}).get("entries") or [])
                    if e.get("status") == "checked"}
        events = [e.model_dump(mode="json") for e in run.timeline.events]
        reviewed = sum(e["event_id"] in reviews for e in events)
        to_review = sum(event_needs_review(e, verdicts.get(e["event_id"])) and e["event_id"] not in reviews
                        for e in events)
    return CaseSummary(
        case_id=record.case.case_id, title=record.title, created_at=record.created_at,
        sources=len(record.case.artifacts),
        events=len(run.timeline.events) if run else None,
        last_run_at=run.timeline.generated_at if run else None,
        to_review=to_review, reviewed=reviewed,
    )


def refresh_summary(case_id: str, record: CaseRecord | None = None) -> CaseSummary | None:
    try:
        record = record or load_record(case_id)
    except CaseNotFound:
        return None
    summary = build_summary(record, load_run(case_id), load_reviews(case_id))
    write_atomic(case_dir(case_id) / "summary.json", summary.model_dump_json(indent=2))
    return summary


def load_summary(case_id: str) -> CaseSummary | None:
    """The saved summary, rebuilt when it is missing or older than the files it sums up
    (cases saved before summaries existed, or files changed by hand)."""
    folder = case_dir(case_id)
    path = folder / "summary.json"
    try:
        newest = max((folder / name).stat().st_mtime for name in ("case.json", "run.json", "reviews.json")
                     if (folder / name).exists())
    except ValueError:  # no case.json: half-created case
        return None
    if path.exists() and path.stat().st_mtime >= newest:
        try:
            return CaseSummary.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    try:
        return refresh_summary(case_id)
    except ValueError:  # unreadable case: skip it rather than break the list
        return None


def list_summaries() -> list[CaseSummary]:
    if not STORAGE_DIR.exists():
        return []
    summaries = []
    for folder in STORAGE_DIR.iterdir():
        if folder.is_dir() and CASE_ID_PATTERN.fullmatch(folder.name):
            summary = load_summary(folder.name)
            if summary is not None:
                summaries.append(summary)
    return sorted(summaries, key=lambda s: s.created_at)
