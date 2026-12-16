"""Frontend -> backend bridge.

The frontend keeps its sources in ``timelines.json``: pasted text as ``text``,
uploaded files as a ``file`` path to the original, untouched bytes saved under
``frontend/uploads/<timeline id>/`` (gitignored). To run the backend it copies the
included sources into a case folder (``runs/cases/<timeline id>/``, gitignored)
and hands that folder to ``timeline_pipeline``, the same input the CLI takes, so
the backend's own loaders read every format. The frontend never imports
pipeline internals beyond this file.

* If the package exposes ``run_case(case_path)`` (SG-6), it is called and the
  returned ``Timeline`` events come back as plain dicts.
* Until then, only ingestion exists, so the bridge runs ``ingest_case`` and reports
  what the backend read (artifacts, ``needs_ocr``, failed/skipped files). No events.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:  # allow `streamlit run frontend/frontend.py` without an install
    sys.path.insert(0, str(REPO))

from timeline_pipeline.ingest.loaders import LOADERS  # noqa: E402

FRONTEND_DIR = Path(__file__).resolve().parent
UPLOADS_DIR = FRONTEND_DIR / "uploads"
CASES_DIR = REPO / "runs" / "cases"
DEFAULT_SUFFIX = ".txt"
KNOWN_SUFFIXES = set(LOADERS)  # every suffix the backend has a loader for, e.g. ".pdf"
PREVIEW_CHARS = 2000
MAX_ZIP_BYTES = 500 * 2**20  # uncompressed size limit for an uploaded zip


def supported_extensions() -> list[str]:
    """File types the uploader accepts (no dot), straight from the backend's loaders."""
    return sorted(suffix.lstrip(".") for suffix in KNOWN_SUFFIXES)


def _safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "source"
    return name if Path(name).suffix.lower() in KNOWN_SUFFIXES else name + DEFAULT_SUFFIX


def expand_zip(data: bytes) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    """Unpack an uploaded zip (e.g. a whole AO claim packet) into its files.

    Returns ``(files, skipped)``: ``files`` is ``[(relative path, bytes)]`` for every
    file the backend can read; ``skipped`` maps every other file to the reason, the
    same rules ``ingest_case`` uses (ground truth, packet READMEs, OS junk,
    unsupported types). Raises ``ValueError`` for a broken or unsafe zip.
    """
    import io
    import tempfile
    import zipfile

    from timeline_pipeline.ingest.loaders import extract_zip, skip_reason

    try:
        total = sum(info.file_size for info in zipfile.ZipFile(io.BytesIO(data)).infolist())
    except zipfile.BadZipFile as e:
        raise ValueError(f"not a valid zip: {e}") from e
    if total > MAX_ZIP_BYTES:
        raise ValueError(f"unzips to {total // 2**20} MB, over the {MAX_ZIP_BYTES // 2**20} MB limit")

    files, skipped = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "upload.zip"
        archive.write_bytes(data)
        out = root / "files"
        out.mkdir()
        extract_zip(archive, out)  # refuses paths that escape the folder ("zip slip")
        paths = sorted((p for p in out.rglob("*") if p.is_file()), key=lambda p: p.relative_to(out).as_posix())
        for path in paths:
            rel = path.relative_to(out).as_posix()
            reason = skip_reason(path, rel)
            if reason is None and path.suffix.lower() not in KNOWN_SUFFIXES:
                reason = f"unsupported file type '{path.suffix}'"
            if reason:
                skipped[rel] = reason
            else:
                files.append((rel, path.read_bytes()))
    return files, skipped


def _timeline_uploads(timeline_id: str) -> Path:
    return UPLOADS_DIR / _safe_name(timeline_id).removesuffix(DEFAULT_SUFFIX)


def save_upload(timeline_id: str, source_id: str, filename: str, data: bytes) -> str:
    """Save an uploaded file's original bytes. Returns the path to store in the
    source's ``file`` field (relative to ``frontend/``)."""
    folder = _timeline_uploads(timeline_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{source_id}{Path(filename).suffix.lower()}"  # source_id keeps names unique
    path.write_bytes(data)
    return path.relative_to(FRONTEND_DIR).as_posix()


def upload_path(source: dict) -> Path:
    return FRONTEND_DIR / source["file"]


def delete_upload(source: dict) -> None:
    if source.get("file"):
        upload_path(source).unlink(missing_ok=True)


def delete_timeline_uploads(timeline_id: str) -> None:
    shutil.rmtree(_timeline_uploads(timeline_id), ignore_errors=True)


def preview_upload(source: dict) -> dict:
    """What the backend reads from one uploaded file, for the sidebar preview:
    ``{"text": str, "needs_ocr": bool, "error": str | None}``."""
    from timeline_pipeline.ingest import InputFile, ingest_files

    path = upload_path(source)
    case, report = ingest_files("case-preview", [InputFile("art-preview", path, source["name"])])
    if report.failed:
        return {"text": "", "needs_ocr": False, "error": report.failed[0].reason}
    text = "\n\n".join(a.text for a in case.artifacts)  # several artifacts only for multi-sheet xlsx
    return {
        "text": text[:PREVIEW_CHARS],
        "needs_ocr": any(a.needs_ocr for a in case.artifacts),
        "error": None,
    }


def materialize_case(timeline: dict) -> Path:
    """Write the included sources to a fresh case folder; folder name = case_id."""
    case_dir = CASES_DIR / _safe_name(timeline["id"]).removesuffix(DEFAULT_SUFFIX)
    if case_dir.exists():
        shutil.rmtree(case_dir)
    case_dir.mkdir(parents=True)
    used: set[str] = set()
    for source in timeline.get("sources", []):
        if not source.get("included", True):
            continue
        name = _safe_name(source["name"])
        stem, suffix, n = Path(name).stem, Path(name).suffix, 1
        candidate = stem
        while candidate.lower() in used:  # the UI matches sources by stem, so keep stems unique
            n += 1
            candidate = f"{stem}_{n}"
        used.add(candidate.lower())
        name = candidate + suffix
        if source.get("file"):  # uploaded file: hand the backend the original bytes
            original = upload_path(source)
            if not original.is_file():
                raise FileNotFoundError(f"the saved upload for {source['name']} is missing ({original})")
            shutil.copyfile(original, case_dir / name)
        else:  # pasted text
            (case_dir / name).write_text(source.get("text", ""), encoding="utf-8")
    return case_dir


def run_backend(timeline: dict) -> dict:
    """Send the timeline's included sources to the backend.

    Returns ``{"status": "ok" | "ingest_only", "events": list | None, "run": dict,
    "artifacts": list, "skipped": dict}``. Raises on backend errors; the caller shows them.
    """
    import timeline_pipeline
    from timeline_pipeline.ingest import ingest_case

    case_dir = materialize_case(timeline)
    run_case = getattr(timeline_pipeline, "run_case", None)
    if run_case is not None:
        result = run_case(case_dir)
        run = result.model_dump(mode="json", exclude={"events"})
        return {
            "status": "ok",
            "events": [e.model_dump(mode="json") for e in result.events],
            "run": run,
            "artifacts": [],
            "skipped": {},
        }

    case, report = ingest_case(case_dir)
    skipped = {f.filename: f.reason for f in report.failed}
    skipped.update({s.filename: s.reason for s in report.skipped})
    return {
        "status": "ingest_only",
        "events": None,
        "run": {"case_id": case.case_id},
        "artifacts": [
            {
                "artifact_id": a.artifact_id,
                "filename": a.filename,
                "characters": len(a.text),
                "needs_ocr": a.needs_ocr,
            }
            for a in case.artifacts
        ],
        "skipped": skipped,
    }
