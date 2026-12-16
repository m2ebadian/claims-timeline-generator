# run with: uv run uvicorn backend.api:app --reload

import hmac
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend import jobs, key_store, storage
from backend.models import (
    DEFAULT_TITLE,
    MAX_TITLE_CHARS,
    CaseRecord,
    CaseSummary,
    Review,
    ReviewInput,
    SavedRun,
    StoredFile,
)
from timeline_pipeline import config
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMClient, OpenRouterClient
from timeline_pipeline.ingest import IngestionReport, InputFile, ingest_files
from timeline_pipeline.ingest.cases import CaseInputError, extract_zip, find_case_files
from timeline_pipeline.retrieval.errors import RetrievalError
from timeline_pipeline.run_case import (
    CaseStore,
    OutputSaveError,
    PreparedCase,
    default_case_store,
    execute_case,
    scrub_keys,
    searcher,
    use_database,
)
from timeline_pipeline.run_report import RunReport
from timeline_pipeline.extraction.extract import RunCancelled
from timeline_pipeline.schema import Case, EventType, Timeline

app = FastAPI(title="Claims timeline backend")
log = logging.getLogger("backend.api")

TOKEN_HEADER = "X-API-Token"


def token_ok(sent: str | None) -> bool:
    """API_TOKEN set: every request except /health must send it in X-API-Token. Unset: open (local use)."""
    expected = os.getenv("API_TOKEN")
    if not expected:
        return True
    return sent is not None and hmac.compare_digest(sent.encode(), expected.encode())


@app.middleware("http")
async def require_token(request: Request, call_next):
    # the deployed API is reachable only through the UI, but a token keeps it closed if it isn't
    if request.url.path != "/health" and not token_ok(request.headers.get(TOKEN_HEADER)):
        return JSONResponse(status_code=401, content={"detail": "missing or wrong API token"})
    return await call_next(request)


class CreatedCase(BaseModel):
    case_id: str


class NewCase(BaseModel):
    title: str = Field(default=DEFAULT_TITLE, max_length=MAX_TITLE_CHARS)


class CaseUpdate(BaseModel):
    # fields left out are not changed
    title: str | None = Field(default=None, max_length=MAX_TITLE_CHARS)
    excluded: list[str] | None = None  # artifact ids to leave out of the next run


class RunRequest(BaseModel):
    model: str | None = None  # OpenRouter slug, default TIMELINE_EXTRACTION_MODEL
    # store the case in Pinecone, read it back, and extract from the database copy
    via_pinecone: bool = False
    # RAG: also search Pinecone once per event type and extract only from the passages found
    rag: bool = False
    top_k: int = Field(default=8, ge=1, le=50)
    # SG-5: check doubtful events against passages searched in Pinecone (costs one model call each)
    verify: bool = False


class ImportedRun(BaseModel):
    # a run made outside the API (CLI or the UI's "Add a case from this computer"), saved as a backend case
    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARS)
    case: Case
    timeline: Timeline
    run_report: RunReport | None = None


# tests replace these two
def make_client(model: str | None) -> LLMClient:
    key_store.apply()
    return OpenRouterClient(model=model)


def make_cache() -> ExtractionCache:
    return ExtractionCache()


def make_case_store() -> CaseStore:
    key_store.apply()
    return default_case_store()


def get_record(case_id: str) -> CaseRecord:
    try:
        return storage.load_record(case_id)
    except storage.CaseNotFound:
        raise HTTPException(status_code=404, detail=f"case {case_id} not found")


def clean_title(title: str) -> str:
    return title.strip() or DEFAULT_TITLE


def add_to_record(record: CaseRecord, stored: list[StoredFile], new_case: Case,
                  report: IngestionReport) -> CaseRecord:
    # keyed by id, so re-running a file replaces it instead of adding it twice
    artifacts = {}
    for a in record.case.artifacts + new_case.artifacts:
        artifacts[a.artifact_id] = a

    uploads = {}
    for u in record.uploads + stored:
        uploads[u.artifact_id] = u

    case = Case(case_id=record.case.case_id, artifacts=list(artifacts.values()))
    # model_copy keeps title, created_at and excluded
    return record.model_copy(update={
        "case": case, "uploads": list(uploads.values()), "reports": record.reports + [report],
    })


def combined_report(record: CaseRecord) -> IngestionReport:
    # one report for the whole case, without files that were removed or left out
    known = {a.artifact_id for a in record.case.artifacts} | {u.artifact_id for u in record.uploads}
    allowed = known - set(record.excluded)

    def keep(items):
        return [item for item in items if item.artifact_id is None or item.artifact_id in allowed]

    merged = IngestionReport(case_id=record.case.case_id)
    for report in record.reports:
        merged.loaded += keep(report.loaded)
        merged.failed += keep(report.failed)
        merged.warnings += keep(report.warnings)
        merged.incomplete_coverage += keep(report.incomplete_coverage)
    return merged


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def read_config() -> dict:
    """What the UI needs to know about this backend: the model a run uses when none is picked (#45),
    whether OCR is on (#19) and the reviewer's saved look."""
    model = config.EXTRACTION_MODEL if config.EXTRACTION_MODEL not in ("", "unset") else None
    settings = storage.load_settings()
    return {"default_model": model, "ocr": bool(settings.get("ocr", False)),
            "theme": settings.get("theme") or None}


class ConfigUpdate(BaseModel):
    # each field is written only when it is sent, so saving one choice cannot clear the other
    ocr: bool | None = None
    theme: str | None = None


def ocr_setting() -> bool:
    """Issue #19: off until the reviewer turns it on; the saved choice wins, so it survives a restart."""
    return bool(storage.load_settings().get("ocr", False))


@app.put("/config")
def update_config(body: ConfigUpdate) -> dict:
    storage.save_settings({**storage.load_settings(), **body.model_dump(exclude_none=True)})
    return read_config()


@app.get("/cases")
def list_cases() -> list[CaseSummary]:
    # one small summary.json per case (issue #38), not every document and run
    return storage.list_summaries()


@app.post("/cases", status_code=201)
def create_case(body: NewCase | None = None) -> CreatedCase:
    title = clean_title(body.title) if body else DEFAULT_TITLE
    case = storage.create_case(title)
    return CreatedCase(case_id=case.case_id)


@app.post("/cases/import", status_code=201)
def import_run(body: ImportedRun) -> CreatedCase:
    case_id = body.case.case_id
    if body.timeline.case_id != case_id:
        raise HTTPException(status_code=400, detail="timeline and case are for different cases")
    try:
        folder = storage.case_dir(case_id)
    except storage.CaseNotFound:
        raise HTTPException(status_code=400, detail=f"not a valid case id: {case_id}")

    with storage.case_lock(case_id):
        # importing the same case again replaces it, like re-running it
        try:
            created_at = storage.load_record(case_id).created_at
        except storage.CaseNotFound:
            created_at = datetime.now(timezone.utc)

        folder.mkdir(parents=True, exist_ok=True)
        storage.save_record(CaseRecord(title=clean_title(body.title), created_at=created_at, case=body.case))
        storage.save_run(case_id, SavedRun(
            timeline=body.timeline,
            run_report=body.run_report,
            artifact_ids=[a.artifact_id for a in body.case.artifacts],
        ))
    return CreatedCase(case_id=case_id)


@app.get("/cases/{case_id}")
def read_case(case_id: str) -> CaseRecord:
    return get_record(case_id)


@app.patch("/cases/{case_id}")
def update_case(case_id: str, body: CaseUpdate) -> CaseRecord:
    get_record(case_id)
    with storage.case_lock(case_id):
        record = storage.load_record(case_id)
        update = {}
        if body.title is not None:
            update["title"] = clean_title(body.title)
        if body.excluded is not None:
            ids = {a.artifact_id for a in record.case.artifacts}
            unknown = [i for i in body.excluded if i not in ids]
            if unknown:
                raise HTTPException(status_code=400, detail=f"not sources of this case: {unknown}")
            update["excluded"] = list(dict.fromkeys(body.excluded))
        record = record.model_copy(update=update)
        storage.save_record(record)
    return record


@app.delete("/cases/{case_id}", status_code=204)
def delete_case(case_id: str) -> Response:
    get_record(case_id)
    with storage.case_lock(case_id):
        storage.delete_case(case_id)
    forget_in_pinecone(case_id)
    return Response(status_code=204)


def forget_in_pinecone(case_id: str) -> None:
    """Free the deleted case's Pinecone namespaces (docs/PINECONE_CAPACITY.md). Best effort: the local
    delete already happened, so a Pinecone error is only logged. No key: nothing to do."""
    if not os.getenv("PINECONE_API_KEY"):
        return
    try:
        make_case_store().drop(case_id)
    except Exception as e:
        log.warning(scrub_keys(f"couldn't delete case {case_id} from Pinecone: {type(e).__name__}: {e}"))


def unpack_zip(upload: UploadFile, workdir: Path) -> tuple[list[tuple[str, Path]], list[tuple[str, str]]]:
    """An uploaded zip, unpacked with the same checks the CLI uses (unsafe paths, links, duplicates,
    size and entry limits). Returns (files, skipped) as (path inside the zip, file) and
    (path inside the zip, reason)."""
    zip_path = workdir / "upload.zip"  # server-side name; never show it to the reviewer
    size = 0
    with zip_path.open("wb") as out:
        while chunk := upload.file.read(storage.CHUNK_SIZE):
            size += len(chunk)
            if size > storage.MAX_FILE_BYTES:
                max_mb = storage.MAX_FILE_BYTES // (1024 * 1024)
                raise storage.FileTooLarge(f"{upload.filename} is over {max_mb} MB")
            out.write(chunk)
    folder = workdir / "files"
    folder.mkdir()
    skipped = extract_zip(zip_path, folder, display_name=upload.filename or "upload.zip")
    files, more_skipped = find_case_files(folder)
    return files, skipped + more_skipped


@app.post("/cases/{case_id}/artifacts")
def upload_artifacts(case_id: str, files: list[UploadFile],
                     has_header: Annotated[bool | None, Form()] = None) -> IngestionReport:
    # has_header: whether a CSV's first row is column names (None: not said, rows kept with a warning).
    # Saved with each upload so reprocessing the file gives the same text.
    # A .zip becomes one source per document inside it, named by its path in the zip.
    if len(files) > storage.MAX_FILES:
        raise HTTPException(status_code=400, detail=f"too many files (max {storage.MAX_FILES})")

    get_record(case_id)  # 404 early if the case doesn't exist

    with storage.case_lock(case_id), tempfile.TemporaryDirectory() as work:
        record = storage.load_record(case_id)
        saved = []  # (stored file, path on disk, path inside a zip or None)
        skipped = []  # (path inside a zip, reason)
        # issue #40: a document with the same bytes as one already in the case (or earlier in this
        # upload) is not added again
        in_case = {a.artifact_id for a in record.case.artifacts}
        seen = {u.sha256: u.filename for u in record.uploads if u.artifact_id in in_case}
        duplicates = []  # (name, name of the copy already kept)

        # if anything goes wrong, delete every file this upload saved
        def clean_up():
            storage.delete_uploads(case_id, [stored.artifact_id for stored, _, _ in saved])

        def keep(stored: StoredFile, path: Path, source_key: str | None) -> None:
            name = source_key or stored.filename
            if stored.sha256 in seen:
                storage.delete_uploads(case_id, [stored.artifact_id])
                duplicates.append((name, seen[stored.sha256]))
                return
            seen[stored.sha256] = name
            saved.append((stored.model_copy(update={"has_header": has_header}), path, source_key))
            if len(saved) > storage.MAX_FILES:
                raise CaseInputError(f"too many files (max {storage.MAX_FILES}, counting the files inside zips)")

        try:
            for number, f in enumerate(files):
                name = f.filename or "upload"
                if not name.lower().endswith(".zip"):
                    keep(*storage.save_upload(case_id, name, f.file), None)
                    continue
                workdir = Path(work) / str(number)
                workdir.mkdir()
                members, zip_skipped = unpack_zip(f, workdir)
                skipped += [(f"{name}/{key}", reason) for key, reason in zip_skipped]
                if not members:
                    raise CaseInputError(f"{name} has no documents in it")
                for source_key, member in members:
                    with member.open("rb") as handle:
                        keep(*storage.save_upload(case_id, source_key, handle), source_key)

            inputs = [InputFile(stored.artifact_id, path, Path(source_key).name if source_key else stored.filename,
                                source_key=source_key, has_header=stored.has_header)
                      for stored, path, source_key in saved]
            # issue #19: the loaders read TIMELINE_OCR, so mirror the reviewer's saved choice into it
            # shortcut: process-wide and only applied here; a CLI run still follows its own environment
            key_store.apply()
            os.environ["TIMELINE_OCR"] = "1" if ocr_setting() else "0"
            new_case, report = ingest_files(case_id, inputs)
            for source_key, reason in skipped:
                report.add_warning(Path(source_key).name, reason, source_key=source_key)
            for name, kept in duplicates:
                report.add_warning(Path(name).name, f"same content as {kept}, which is already in the case, "
                                   "so it was not added again", source_key=name)
            for artifact in new_case.artifacts:  # issue #41: a file that gave no text
                if not artifact.needs_ocr and not artifact.text.strip():
                    report.add_warning(artifact.filename, "no text was read from this file (it is empty), "
                                       "so it adds nothing to the timeline",
                                       artifact_id=artifact.artifact_id, source_key=artifact.source_key)

            stored_files = [stored for stored, _, _ in saved]
            storage.save_record(add_to_record(record, stored_files, new_case, report))

        except storage.FileTooLarge as e:
            clean_up()
            raise HTTPException(status_code=413, detail=str(e))
        except CaseInputError as e:
            clean_up()
            raise HTTPException(status_code=400, detail=str(e))
        except OSError:
            clean_up()
            raise HTTPException(status_code=500, detail="couldn't save the upload, nothing was kept")
        except Exception:
            clean_up()
            raise

    return report


@app.delete("/cases/{case_id}/artifacts/{artifact_id}")
def remove_artifact(case_id: str, artifact_id: str) -> CaseRecord:
    get_record(case_id)
    with storage.case_lock(case_id):
        record = storage.load_record(case_id)
        in_case = any(a.artifact_id == artifact_id for a in record.case.artifacts)
        in_uploads = any(u.artifact_id == artifact_id for u in record.uploads)
        if not (in_case or in_uploads):
            raise HTTPException(status_code=404, detail=f"source {artifact_id} not found")

        case = Case(case_id=case_id,
                    artifacts=[a for a in record.case.artifacts if a.artifact_id != artifact_id])
        record = record.model_copy(update={
            "case": case,
            "uploads": [u for u in record.uploads if u.artifact_id != artifact_id],
            "excluded": [i for i in record.excluded if i != artifact_id],
        })
        storage.save_record(record)
        storage.delete_uploads(case_id, [artifact_id])
    return record


def check_run(case_id: str, body: RunRequest | None) -> tuple[CaseRecord, list, LLMClient]:
    # the quick checks, so a bad request fails before any work starts
    record = get_record(case_id)
    excluded = set(record.excluded)
    artifacts = [a for a in record.case.artifacts if a.artifact_id not in excluded]
    if not artifacts:
        raise HTTPException(status_code=400, detail="the case has no included sources that could be loaded")
    try:
        client = make_client(body.model if body else None)
    except (ExtractionError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    return record, artifacts, client


def pinecone_error(error: Exception) -> str:
    # our own RetrievalError messages already say what failed; anything else gets its type name
    if isinstance(error, RetrievalError):
        return f"Pinecone: {error}"
    return f"Pinecone: {type(error).__name__}: {error}"


def finish_run(case_id: str, body: RunRequest | None, record: CaseRecord, artifacts: list, client: LLMClient,
               job: jobs.Job | None = None) -> SavedRun:
    # extraction and assembly; job (background runs) gets progress and can stop the run
    started_at = datetime.now(timezone.utc)
    case = Case(case_id=case_id, artifacts=artifacts)
    database = {}
    if body is not None and (body.via_pinecone or body.rag or body.verify):
        with storage.case_lock(case_id):
            get_record(case_id)  # deleted while starting: don't index a case that is gone
            needs_database = body.via_pinecone or body.rag  # the text itself comes from Pinecone
            try:
                store = make_case_store()
                if needs_database:
                    database = use_database(store, case, save=True, rag=body.rag, top_k=body.top_k)
                else:
                    store.save(case)  # verify only: index the case so it can be searched
                if body.verify:
                    database["verify_search"] = searcher(store, case_id)
            except Exception as e:  # RetrievalError, or network / Pinecone errors from store.save
                detail = scrub_keys(pinecone_error(e))
                if needs_database:
                    raise HTTPException(status_code=502, detail=detail)
                # verify is an extra check: build the timeline without it and say why in partial_reasons
                log.warning("case %s: verification skipped, %s", case_id, detail)
                database = {"verify_skipped": detail}

    prepared = PreparedCase(
        case=database.pop("case", case),
        ingestion=combined_report(record),
        client=client,
        cache=make_cache(),
        excludes=[],
        out_dir=None,
        overwrite=False,
        started_at=started_at,
        ingestion_seconds=0.0,  # ingestion happened at upload time
        progress=job.progress if job is not None else None,
        **database,
    )
    try:
        run = execute_case(prepared)
    except (ExtractionError, OutputSaveError) as e:
        raise HTTPException(status_code=502, detail=str(e))

    saved = SavedRun(timeline=run.timeline, run_report=run.run_report,
                     artifact_ids=[a.artifact_id for a in artifacts])
    if job is not None:
        if job.cancel.is_set():  # cancelled during assembly or verification: keep the old timeline
            raise RunCancelled("cancelled by the reviewer")
        job.stage = "saving"
    with storage.case_lock(case_id):
        get_record(case_id)  # deleted while running: don't recreate its folder
        storage.save_run(case_id, saved)
    return saved


@app.post("/cases/{case_id}/run")
def run_pipeline(case_id: str, body: RunRequest | None = None) -> SavedRun:
    # blocks until extraction and assembly finish, which can take minutes (the UI uses /run/start)
    record, artifacts, client = check_run(case_id, body)
    return finish_run(case_id, body, record, artifacts, client)


# tests set this to False so a background run finishes before the request returns
RUN_IN_THREAD = True


@app.post("/cases/{case_id}/run/start", status_code=202)
def start_run(case_id: str, body: RunRequest | None = None) -> dict:
    """Issue #39: start a run in the background. Poll GET /cases/{id}/run/status for progress
    (documents done / total); POST /cases/{id}/run/cancel stops it before the next model call.
    A cancelled or failed run keeps the saved timeline."""
    record, artifacts, client = check_run(case_id, body)
    try:
        job = jobs.start(case_id, lambda job: finish_run(case_id, body, record, artifacts, client, job),
                         run_in_thread=RUN_IN_THREAD)
    except jobs.JobRunning:
        raise HTTPException(status_code=409, detail="a run is already going for this case")
    return job.status()


@app.get("/cases/{case_id}/run/status")
def run_status(case_id: str) -> dict:
    get_record(case_id)
    job = jobs.get(case_id)
    return job.status() if job is not None else {"case_id": case_id, "state": "idle"}


@app.post("/cases/{case_id}/run/cancel")
def cancel_run(case_id: str) -> dict:
    get_record(case_id)
    job = jobs.cancel(case_id)
    if job is None or job.state != "running":
        raise HTTPException(status_code=409, detail="no run is going for this case")
    return job.status()


@app.get("/cases/{case_id}/run")
def read_run(case_id: str) -> SavedRun:
    get_record(case_id)
    run = storage.load_run(case_id)
    if run is None:
        raise HTTPException(status_code=404, detail="this case has not been run yet")
    return run


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    model: str | None = None


def index_sleeper(seconds: float) -> None:  # tests swap it so they don't wait
    time.sleep(seconds)


@app.post("/cases/{case_id}/ask")
def ask_question(case_id: str, body: Question):
    """Issue #16 / SG-14: answer a question from the case's own documents, with a checked quote.
    One model call (about $0.005). The case is indexed in Pinecone the first time it is asked about,
    and again whenever its documents change. Every question is logged with its cost."""
    from timeline_pipeline.verification.answer import (
        answer_question, case_fingerprint, retry_when_empty, wait_until_indexed,
    )

    record = get_record(case_id)
    excluded = set(record.excluded)
    artifacts = [a for a in record.case.artifacts if a.artifact_id not in excluded and a.text.strip()]
    if not artifacts:
        raise HTTPException(status_code=400, detail="the case has no included sources with text")
    case = Case(case_id=case_id, artifacts=artifacts)
    try:
        client = make_client(body.model)
    except (ExtractionError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        store = make_case_store()
        fingerprint = case_fingerprint(case)
        search = searcher(store, case_id)
        if record.indexed_fingerprint != fingerprint:  # never indexed, or documents changed since
            store.save(case)
            # Pinecone is eventually consistent: wait for the new copy, and retry an empty search once or twice
            indexed = wait_until_indexed(store.load, case_id, fingerprint, sleeper=index_sleeper)
            search = retry_when_empty(search, sleeper=index_sleeper)
            if indexed:  # a copy that never matched (e.g. stale chunks left behind) is indexed again next time
                with storage.case_lock(case_id):
                    fresh = storage.load_record(case_id)
                    storage.save_record(fresh.model_copy(update={"indexed_fingerprint": fingerprint}))
        result = answer_question(case, body.question, search, client, make_cache())
        with storage.case_lock(case_id):  # two questions at once must not interleave their log lines
            storage.append_question(case_id, result.model_dump_json())
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ExtractionError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except RetrievalError as e:
        raise HTTPException(status_code=502, detail=scrub_keys(f"Pinecone: {e}"))
    except Exception as e:  # network / Pinecone errors
        raise HTTPException(status_code=502, detail=scrub_keys(f"Pinecone: {type(e).__name__}: {e}"))


@app.get("/cases/{case_id}/questions")
def list_questions(case_id: str) -> list[dict]:
    """SG-14: every question asked about the case, oldest first, with its answer and cost."""
    import json

    get_record(case_id)
    return [json.loads(line) for line in storage.load_questions(case_id)]


# ---------------------------------------------------------------------------
# Reviewer decisions (issue #49): confirm, edit or reject an event. The model's event stays in
# run.json unchanged; each decision is saved with who made it and when.
# ---------------------------------------------------------------------------
@app.get("/cases/{case_id}/reviews")
def list_reviews(case_id: str) -> dict[str, Review]:
    get_record(case_id)
    return storage.load_reviews(case_id)


@app.put("/cases/{case_id}/reviews/{event_id}")
def save_review(case_id: str, event_id: str, body: ReviewInput) -> Review:
    get_record(case_id)
    run = storage.load_run(case_id)
    if run is None or not any(e.event_id == event_id for e in run.timeline.events):
        raise HTTPException(status_code=404, detail=f"event {event_id} is not in the saved timeline")
    if not body.by.strip():
        raise HTTPException(status_code=400, detail="say who made the decision (reviewer name)")
    edits = body.edits
    if body.decision == "edited":
        if edits.event_type is not None and edits.event_type not in {t.value for t in EventType}:
            raise HTTPException(status_code=400, detail=f"unknown event type: {edits.event_type}")
        if edits.event_date is not None:
            try:
                datetime.strptime(edits.event_date, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(status_code=400, detail="event_date must be a date like 2025-01-31")
        if edits.summary is not None and not edits.summary.strip():
            raise HTTPException(status_code=400, detail="the summary can't be empty")
        if edits.event_date is None and edits.event_type is None and edits.summary is None:
            raise HTTPException(status_code=400, detail="an edit must change the date, type or summary")
    else:
        body = body.model_copy(update={"edits": edits.model_copy(update={
            "event_date": None, "event_type": None, "summary": None})})
    review = Review(decision=body.decision, edits=body.edits, note=body.note.strip(), by=body.by.strip())
    with storage.case_lock(case_id):
        reviews = storage.load_reviews(case_id)
        reviews[event_id] = review
        storage.save_reviews(case_id, reviews)
    return review


@app.delete("/cases/{case_id}/reviews/{event_id}", status_code=204)
def undo_review(case_id: str, event_id: str) -> Response:
    get_record(case_id)
    with storage.case_lock(case_id):
        reviews = storage.load_reviews(case_id)
        if reviews.pop(event_id, None) is None:
            raise HTTPException(status_code=404, detail=f"event {event_id} has no reviewer decision")
        storage.save_reviews(case_id, reviews)
    return Response(status_code=204)
