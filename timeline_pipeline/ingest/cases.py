# Turns a case (a folder or a zip of files) into a Case + IngestionReport.
# A zip is extracted to a temp folder and then read exactly like a folder,
# so the same files give the same source_keys and ids either way.

import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import NamedTuple

from timeline_pipeline.ingest.loaders import HEADER_LOADERS, LOADERS, LoaderError, load_pdf, looks_like_pdf
from timeline_pipeline.ingest.report import IngestionReport
from timeline_pipeline.schema import (
    Case,
    make_artifact_id,
    make_case_id,
    normalize_source_key,
    stable_artifact_id,
    stable_case_id,
)

SYSTEM_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}

MAX_ZIP_ENTRIES = 1000
MAX_ZIP_FILE_BYTES = 25 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 200 * 1024 * 1024

# names Windows won't save as given (it would silently write to another name)
WINDOWS_BAD_CHARS = set('<>:"|?*')
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


class CaseInputError(Exception):
    # the whole folder or zip was rejected, not just one file in it
    pass


class InputFile(NamedTuple):
    artifact_id: str
    path: Path
    filename: str
    source_key: str | None = None
    has_header: bool | None = None  # spreadsheets only


def ingest_files(case_id: str, files: list[InputFile]) -> tuple[Case, IngestionReport]:
    report = IngestionReport(case_id=case_id)
    artifacts = []

    def run(loader, suffix: str, f: InputFile):
        if suffix in HEADER_LOADERS:
            return loader(f.path, case_id, f.artifact_id, f.filename, f.source_key, f.has_header)
        return loader(f.path, case_id, f.artifact_id, f.filename, f.source_key)

    for f in files:
        suffix = Path(f.filename).suffix.lower()
        loader = LOADERS.get(suffix)

        if loader is None:
            reason = f"unsupported file type '{Path(f.filename).suffix}'"
            report.add_failure(f.filename, reason, f.artifact_id, f.source_key)
            continue

        try:
            result = run(loader, suffix, f)
        except LoaderError as e:
            if suffix == ".pdf" or not looks_like_pdf(f.path):
                report.add_failure(f.filename, str(e), f.artifact_id, f.source_key)
                continue
            # a packet can name a PDF .docx or .txt (AO Levels 5-6 do); read the bytes as a PDF
            try:
                result = run(load_pdf, ".pdf", f)
            except LoaderError as pdf_error:
                report.add_failure(f.filename, str(pdf_error), f.artifact_id, f.source_key)
                continue
            report.add_warning(f.filename, f"read as a PDF although named '{Path(f.filename).suffix}'",
                               f.artifact_id, f.source_key)

        for artifact in result.artifacts:
            artifacts.append(artifact)
            report.add_artifact(artifact)
        report.warnings += result.warnings

    case = Case(case_id=case_id, artifacts=artifacts)
    return case, report


GROUND_TRUTH_FILENAME = "ground_truth.json"


def is_system_file(source_key: str) -> bool:
    # junk that operating systems and zip tools leave behind, not claim documents
    parts = source_key.split("/")
    name = parts[-1]
    return "__MACOSX" in parts or name in SYSTEM_FILES or name.startswith("._")


def find_case_files(case_dir: Path) -> tuple[list[tuple[str, Path]], list[tuple[str, str]]]:
    # walks case_dir and its subfolders without following links.
    # returns (files, excluded): files are (source_key, path), excluded are (source_key, reason)
    root = case_dir.resolve()
    files = []
    excluded = []
    folders = [case_dir]

    while folders:
        folder = folders.pop()

        for path in folder.iterdir():
            source_key = path.relative_to(case_dir).as_posix()

            # a link could point at a file outside the case, so links are never read
            if path.is_symlink() or path.is_junction():
                excluded.append((source_key, "link, skipped (links can point outside the case)"))
            elif path.is_dir():
                folders.append(path)
            elif not path.resolve().is_relative_to(root):
                excluded.append((source_key, "outside the case folder, skipped"))
            elif is_system_file(source_key):
                excluded.append((source_key, "system file, skipped"))
            elif path.name == GROUND_TRUTH_FILENAME:
                excluded.append((source_key, "ground truth is for evaluation only, never pipeline input"))
            elif path.is_file():
                files.append((source_key, path))

    files.sort(key=lambda f: f[0])
    excluded.sort()
    return files, excluded


def is_link(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def is_windows_safe(source_key: str) -> bool:
    # e.g. "note.txt." is saved as "note.txt" on Windows and overwrites it
    for part in source_key.split("/"):
        if part.endswith(".") or part.endswith(" "):
            return False
        if any(ch in WINDOWS_BAD_CHARS or ord(ch) < 32 for ch in part):
            return False
        if part.split(".")[0].upper() in WINDOWS_RESERVED:
            return False
    return True


def zip_entries(zf: zipfile.ZipFile, strip_folder: str | None) -> tuple[list, list[tuple[str, str]]]:
    # checks every entry before anything is written.
    # returns (entries to extract as (info, source_key), excluded as (source_key, reason))
    all_infos = zf.infolist()
    if len(all_infos) > MAX_ZIP_ENTRIES:
        raise CaseInputError(f"zip has {len(all_infos)} entries, the limit is {MAX_ZIP_ENTRIES}")

    infos = [info for info in all_infos if not info.is_dir()]

    entries = []
    excluded = []
    seen = set()
    total = 0

    for info in infos:
        name = info.filename

        # a wrapper folder is only removed when the caller asks for it
        if strip_folder is not None:
            prefix = strip_folder.strip("/") + "/"
            if not name.startswith(prefix):
                raise CaseInputError(f"{name!r} isn't inside the folder {strip_folder!r}")
            name = name[len(prefix):]

        try:
            source_key = normalize_source_key(name)
        except ValueError:
            raise CaseInputError(f"unsafe path in zip: {info.filename!r}")

        if not is_windows_safe(source_key):
            raise CaseInputError(f"name can't be saved safely on Windows: {info.filename!r}")

        if is_link(info):
            excluded.append((source_key, "link, skipped (links can point outside the case)"))
            continue
        if info.flag_bits & 0x1:
            excluded.append((source_key, "password protected, skipped"))
            continue

        # Windows and macOS treat Report.txt and report.txt as the same file
        if source_key.lower() in seen:
            raise CaseInputError(f"zip has more than one entry for {source_key!r}")
        seen.add(source_key.lower())

        if info.file_size > MAX_ZIP_FILE_BYTES:
            raise CaseInputError(f"{source_key!r} is over {MAX_ZIP_FILE_BYTES // (1024 * 1024)} MB")
        total += info.file_size
        if total > MAX_ZIP_TOTAL_BYTES:
            raise CaseInputError(f"zip is over {MAX_ZIP_TOTAL_BYTES // (1024 * 1024)} MB unzipped")

        entries.append((info, source_key))

    return entries, excluded


def copy_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path) -> None:
    # zipfile never reads past the size the zip declares, and a zip that lies
    # about it fails the CRC check (BadZipFile), so the size checks above hold
    with zf.open(info) as src, target.open("wb") as out:
        shutil.copyfileobj(src, out)


def extract_zip(zip_path: Path, out_dir: Path, strip_folder: str | None = None,
                display_name: str | None = None) -> list[tuple[str, str]]:
    # returns what was excluded, as (source_key, reason)
    # display_name is the file the person chose; the on-disk name may be a server temporary one
    name = display_name or zip_path.name
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as e:
        raise CaseInputError(f"couldn't open {name} as a zip: {e}") from e

    with zf:
        entries, excluded = zip_entries(zf, strip_folder)

        for info, source_key in entries:
            target = out_dir / source_key
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_entry(zf, info, target)
            except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
                raise CaseInputError(f"couldn't extract {source_key!r}: {e}") from e

    return excluded


def ingest_folder(case_dir: Path, case_id: str, use_stable_ids: bool, has_header: bool | None,
                  exclude: set[str]) -> tuple[Case, IngestionReport]:
    found, excluded = find_case_files(case_dir)

    files = []
    for source_key, path in found:
        if source_key in exclude:
            excluded.append((source_key, "excluded, not claim evidence"))
            continue

        if use_stable_ids:
            artifact_id = stable_artifact_id(case_id, source_key)
        else:
            artifact_id = make_artifact_id()
        files.append(InputFile(artifact_id, path, path.name, source_key, has_header))

    case, report = ingest_files(case_id, files)

    for source_key, reason in excluded:
        report.add_warning(Path(source_key).name, reason, source_key=source_key)

    return case, report


def ingest_case(case_path: Path, batch_key: str | None = None, case_key: str | None = None,
                has_header: bool | None = None, strip_folder: str | None = None,
                exclude: set[str] | None = None) -> tuple[Case, IngestionReport]:
    # case_path is a folder or a .zip. with batch_key + case_key the ids are the
    # same every run (and the same for a folder and its zip), otherwise random.
    # strip_folder removes a wrapper folder inside a zip, only if you pass it.
    # exclude lists exact source_keys to leave out, like a packet's README
    exclude = set(exclude or [])
    use_stable_ids = batch_key is not None
    if use_stable_ids != (case_key is not None):
        raise ValueError("pass both batch_key and case_key, or neither")

    if use_stable_ids:
        case_id = stable_case_id(batch_key, case_key)
    else:
        case_id = make_case_id()

    is_zip = case_path.is_file() and case_path.suffix.lower() == ".zip"

    if not is_zip:
        if strip_folder is not None:
            raise ValueError("strip_folder only works for zips")
        if not case_path.is_dir():
            raise NotADirectoryError(f"{case_path} is not a folder or a zip")
        return ingest_folder(case_path, case_id, use_stable_ids, has_header, exclude)

    with tempfile.TemporaryDirectory() as tmp:
        excluded = extract_zip(case_path, Path(tmp), strip_folder)
        case, report = ingest_folder(Path(tmp), case_id, use_stable_ids, has_header, exclude)

    for source_key, reason in excluded:
        report.add_warning(Path(source_key).name, reason, source_key=source_key)

    return case, report
