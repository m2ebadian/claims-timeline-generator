import csv
import io
import json
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import NamedTuple

import docx
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from lxml.etree import XMLSyntaxError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

# One loader per file type. Each takes a file and returns its artifacts + warnings.
# Turning a folder or zip into a case is in cases.py

from timeline_pipeline.ingest.ocr import OcrError, get_ocr, handwritten_label
from timeline_pipeline.ingest.report import IngestionWarning
from timeline_pipeline.schema import Artifact, PageRange, make_artifact_id, part_artifact_id

PAGE_SEPARATOR = "\n\n"

# a page with an image and less text than this is probably a scan. only a guess:
# needs_ocr=False doesn't mean everything was extracted (see the tests)
OCR_MIN_CHARS = 20

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# mime type, and the bytes a real file of that type starts with
IMAGE_TYPES = {
    ".jpg": ("image/jpeg", [b"\xff\xd8\xff"]),
    ".jpeg": ("image/jpeg", [b"\xff\xd8\xff"]),
    ".png": ("image/png", [b"\x89PNG\r\n\x1a\n"]),
    ".tif": ("image/tiff", [b"II*\x00", b"MM\x00*"]),
    ".tiff": ("image/tiff", [b"II*\x00", b"MM\x00*"]),
    ".bmp": ("image/bmp", [b"BM"]),
}


class LoaderError(Exception):
    pass


class LoadResult(NamedTuple):
    artifacts: list[Artifact]
    warnings: list[IngestionWarning]


def read_utf8(path: Path, filename: str) -> str:
    # decode the bytes ourselves, read_text() would change \r\n to \n
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise LoaderError(f"{filename} is not valid UTF-8 (byte {e.start})") from e
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e


def read_bytes(path: Path, filename: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e


def ocr_metadata(name: str, pages_label: str, read, numbers: list[int]) -> dict[str, str]:
    # ocr_handwritten: share of the OCR'd text Azure marked handwritten ("0.00".."1.00")
    metadata = {"ocr": name, "ocr_pages": pages_label}
    handwritten = handwritten_label(read, numbers)
    if handwritten is not None:
        metadata["ocr_handwritten"] = handwritten
    return metadata


def one_page(text: str) -> list[PageRange]:
    # for formats without real pages. it's a logical page, not a page number
    return [PageRange(page_number=1, char_start=0, char_end=len(text))]


def join_pages(page_texts: list[str]) -> tuple[str, list[PageRange]]:
    text = ""
    pages = []

    for number, page_text in enumerate(page_texts, start=1):
        if number > 1:
            text += PAGE_SEPARATOR

        start = len(text)
        text += page_text
        pages.append(PageRange(page_number=number, char_start=start, char_end=len(text)))

    return text, pages


def make_warnings(filename: str, artifact_id: str, source_key: str | None,
                  messages: list[str]) -> list[IngestionWarning]:
    warnings = []
    for message in messages:
        warnings.append(IngestionWarning(
            filename=filename, message=message, artifact_id=artifact_id, source_key=source_key,
        ))
    return warnings


def load_txt(path: Path, case_id: str, artifact_id: str | None = None,
             filename: str | None = None, source_key: str | None = None) -> LoadResult:
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    text = read_utf8(path, filename)

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type="text/plain",
        text=text,
        pages=one_page(text),
        loader="txt-v1",
    )
    return LoadResult([artifact], [])


def load_pdf(path: Path, case_id: str, artifact_id: str | None = None,
             filename: str | None = None, source_key: str | None = None) -> LoadResult:
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    page_texts = []
    scanned = []  # page numbers that look like scans

    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise LoaderError(f"{filename} is password protected")

        for number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            page_texts.append(text)

            if len(page.images) > 0 and len(text) < OCR_MIN_CHARS:
                scanned.append(number)

    except PyPdfError as e:
        raise LoaderError(f"couldn't read {filename} as a PDF: {e}") from e
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e

    if not page_texts:
        raise LoaderError(f"{filename} has no pages")

    metadata = {}
    messages = []
    ocr = get_ocr() if scanned else None
    if ocr is not None:
        # only the scanned pages are sent: typed pages keep pypdf's text and aren't billed
        try:
            read = ocr.read_pages(read_bytes(path, filename), scanned)
        except OcrError as e:
            messages.append(f"OCR failed, scanned pages {scanned} have no text: {e}")
        else:
            done = [n for n in scanned if n in read.texts]
            for n in done:
                page_texts[n - 1] = read.texts[n]
            scanned = [n for n in scanned if n not in read.texts]
            if done:
                metadata = ocr_metadata(ocr.name, ",".join(str(n) for n in done), read, done)
            if scanned:
                # the free tier (F0) only reads the first 2 pages of a document
                messages.append(f"OCR returned no result for pages {scanned}, they still need OCR")

    text, pages = join_pages(page_texts)

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type="application/pdf",
        text=text,
        pages=pages,
        needs_ocr=bool(scanned),
        loader="pdf-v1",
        metadata=metadata,
    )
    return LoadResult([artifact], make_warnings(filename, artifact_id, source_key, messages))


def table_lines(table: Table) -> list[str]:
    lines = []

    for row in table.rows:
        cells = []
        prev_cell = None

        for cell in row.cells:
            # a cell merged across columns repeats once per column, keep it once.
            # cells merged down across rows still repeat in each row
            if prev_cell is not None and cell._tc is prev_cell._tc:
                continue
            cells.append(cell.text.strip())
            prev_cell = cell

        lines.append(" | ".join(cells))

    return lines


def has_text(paragraphs, tables) -> bool:
    for p in paragraphs:
        if p.text.strip():
            return True

    for table in tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    return True

    return False


def skipped_docx_parts(document) -> list[str]:
    # parts load_docx doesn't extract yet. not every Word feature is checked
    # (text boxes, footnotes and comments aren't)
    skipped = []
    seen = set()

    for section in document.sections:
        headers_and_footers = [
            ("header", section.header),
            ("first page header", section.first_page_header),
            ("even page header", section.even_page_header),
            ("footer", section.footer),
            ("first page footer", section.first_page_footer),
            ("even page footer", section.even_page_footer),
        ]

        for name, part in headers_and_footers:
            # a linked one is the previous section's, so it was already checked
            if part.is_linked_to_previous or part.part.partname in seen:
                continue
            seen.add(part.part.partname)

            if has_text(part.paragraphs, part.tables) and name not in skipped:
                skipped.append(name)

    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                if has_text([], cell.tables) and "table inside a table" not in skipped:
                    skipped.append("table inside a table")

    return skipped


# picture types Azure's Read model accepts; others (EMF, WMF, GIF...) are reported, not sent
OCR_PICTURE_TYPES = {"image/jpeg", "image/png", "image/tiff", "image/bmp"}


def docx_pictures(document) -> list:
    """The document's picture parts, each once, in a stable order (by part name)."""
    parts = {}
    for rel in document.part.rels.values():
        if rel.reltype.endswith("/image") and not rel.is_external:
            parts[str(rel.target_part.partname)] = rel.target_part
    return [parts[name] for name in sorted(parts)]


def read_docx_pictures(pictures: list) -> tuple[list[str], dict[str, str], list[str]]:
    """OCR each picture (issue #15). Returns (text blocks, metadata, warning messages). The blocks go
    after the document text, so the body's offsets don't change. Off unless TIMELINE_OCR=1."""
    if not pictures:
        return [], {}, []
    ocr = get_ocr()
    if ocr is None:
        return [], {}, [f"{len(pictures)} picture(s) weren't read (OCR is off)"]
    blocks, read_numbers, messages = [], [], []
    for number, part in enumerate(pictures, 1):
        name = str(part.partname).rsplit("/", 1)[-1]
        if part.content_type not in OCR_PICTURE_TYPES:
            messages.append(f"picture {number} ({name}) is {part.content_type}, which OCR can't read")
            continue
        try:
            read = ocr.read_pages(part.blob)
        except OcrError as e:
            messages.append(f"OCR failed on picture {number} ({name}): {e}")
            continue
        text = "\n".join(read.texts[n] for n in sorted(read.texts)).strip()
        if not text:
            messages.append(f"OCR found no text in picture {number} ({name})")
            continue
        blocks.append(f"[Picture {number}: {name}]\n{text}")
        read_numbers.append(str(number))
    metadata = {"ocr": ocr.name, "ocr_pictures": ",".join(read_numbers)} if read_numbers else {}
    return blocks, metadata, messages


def load_docx(path: Path, case_id: str, artifact_id: str | None = None,
              filename: str | None = None, source_key: str | None = None) -> LoadResult:
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    try:
        document = docx.Document(path)
    except (zipfile.BadZipFile, KeyError, PackageNotFoundError, XMLSyntaxError, ValueError) as e:
        raise LoaderError(f"couldn't read {filename} as a Word document: {e}") from e
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e

    # paragraphs and tables in document order
    lines = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            lines += table_lines(block)
        elif block.text.strip():
            lines.append(block.text)

    pictures = docx_pictures(document)
    picture_blocks, metadata, picture_messages = read_docx_pictures(pictures)
    text = "\n".join(lines)
    if picture_blocks:
        text = "\n\n".join(([text] if text else []) + picture_blocks)
    has_images = len(document.inline_shapes) > 0 or bool(pictures)

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type=DOCX_MIME,
        text=text,
        pages=one_page(text),
        needs_ocr=has_images and len(text.strip()) < OCR_MIN_CHARS,
        loader="docx-v1",
        metadata=metadata,
    )

    messages = list(picture_messages)
    for part in skipped_docx_parts(document):
        messages.append(f"{part} has text that wasn't extracted")

    return LoadResult([artifact], make_warnings(filename, artifact_id, source_key, messages))


def rows_have(numbers: list[int]) -> str:
    if len(numbers) == 1:
        return f"row {numbers[0]} has"
    return "rows " + ", ".join(str(n) for n in numbers) + " have"


def render_rows(rows: list[tuple[int, list[str]]], has_header: bool | None) -> tuple[list[str], list[str]]:
    # rows are (row number, cells). each row becomes "label: value | label: value".
    # labels are the header names only if has_header is True, otherwise
    # "column 1", "column 2"... so a data row never gets used as labels.
    # returns (lines, warning messages)
    lines = []
    messages = []

    if not rows:
        return lines, messages

    header = []
    if has_header:
        header = [name.strip() for name in rows[0][1]]
        rows = rows[1:]
        if not rows:
            lines.append(" | ".join(header))
    elif has_header is None:
        messages.append("Header setting not specified; all rows were preserved without header labels.")

    longer = []
    shorter = []

    for number, row in rows:
        if has_header and len(row) > len(header):
            longer.append(number)
        if has_header and len(row) < len(header):
            shorter.append(number)

        pairs = []
        for i, value in enumerate(row):
            value = value.strip()
            if value == "":
                continue

            if i < len(header) and header[i]:
                label = header[i]
            else:
                label = f"column {i + 1}"
            pairs.append(f"{label}: {value}")

        lines.append(" | ".join(pairs))

    if longer:
        messages.append(f"{rows_have(longer)} more cells than the header, extra cells are labelled 'column N'")
    if shorter:
        messages.append(f"{rows_have(shorter)} fewer cells than the header")

    return lines, messages


def load_csv(path: Path, case_id: str, artifact_id: str | None = None,
             filename: str | None = None, source_key: str | None = None,
             has_header: bool | None = None) -> LoadResult:
    # has_header: True = row 1 is the header, False = no header, None = not specified
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    raw = read_utf8(path, filename)

    # strict, so an unclosed quote is an error instead of swallowing the rest of the file
    rows = []
    try:
        reader = csv.reader(io.StringIO(raw, newline=""), strict=True)
        for number, row in enumerate(reader, start=1):
            if any(cell.strip() for cell in row):
                rows.append((number, row))
    except csv.Error as e:
        raise LoaderError(f"couldn't read {filename} as CSV: {e}") from e

    lines, messages = render_rows(rows, has_header)

    # the text is a readable version of the rows, so offsets point into it, not the raw file
    text = "\n".join(lines)

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type="text/csv",
        text=text,
        pages=one_page(text),
        loader="csv-v2",
    )
    return LoadResult([artifact], make_warnings(filename, artifact_id, source_key, messages))


def load_xlsx(path: Path, case_id: str, artifact_id: str | None = None,
              filename: str | None = None, source_key: str | None = None,
              has_header: bool | None = None) -> LoadResult:
    # one artifact per non-empty sheet, rendered like a csv. one sheet keeps
    # artifact_id, several get ids derived from it and the sheet name
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    sheets = []
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in workbook.worksheets:
                rows = []
                for number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                    cells = ["" if cell is None else str(cell) for cell in row]
                    if any(cell.strip() for cell in cells):
                        rows.append((number, cells))
                if rows:
                    sheets.append((sheet.title, rows))
        finally:
            workbook.close()
    except (InvalidFileException, zipfile.BadZipFile, KeyError, ValueError) as e:
        raise LoaderError(f"couldn't read {filename} as a workbook: {e}") from e
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e

    if not sheets:
        raise LoaderError(f"{filename} has no sheets with text")

    artifacts = []
    warnings = []
    for name, rows in sheets:
        sheet_id = artifact_id if len(sheets) == 1 else part_artifact_id(artifact_id, name)
        lines, messages = render_rows(rows, has_header)
        text = "\n".join(lines)

        artifacts.append(Artifact(
            artifact_id=sheet_id,
            case_id=case_id,
            filename=filename,
            source_key=source_key,
            mime_type=XLSX_MIME,
            text=text,
            pages=one_page(text),
            loader="xlsx-v1",
            metadata={"sheet": name},
        ))
        warnings += make_warnings(filename, sheet_id, source_key, [f"sheet {name!r}: {m}" for m in messages])

    return LoadResult(artifacts, warnings)


def load_json(path: Path, case_id: str, artifact_id: str | None = None,
              filename: str | None = None, source_key: str | None = None) -> LoadResult:
    # pretty-printed, so the keys stay in the text as labels
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    raw = read_utf8(path, filename)
    try:
        text = json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except json.JSONDecodeError as e:
        raise LoaderError(f"couldn't read {filename} as JSON: {e}") from e

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type="application/json",
        text=text,
        pages=one_page(text),
        loader="json-v1",
    )
    return LoadResult([artifact], [])


def load_eml(path: Path, case_id: str, artifact_id: str | None = None,
             filename: str | None = None, source_key: str | None = None) -> LoadResult:
    # headers + body. the Date header is saved as a hint for the artifact date, nothing more
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    try:
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        headers = {}
        for name in ("From", "To", "Cc", "Date", "Subject"):
            if message[name]:
                headers[name] = str(message[name])
        body = message.get_body(preferencelist=("plain", "html"))
        body_text = body.get_content().strip() if body else ""
    except (LookupError, ValueError) as e:
        raise LoaderError(f"couldn't read {filename} as an email: {e}") from e
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e

    head = "\n".join(f"{name}: {value}" for name, value in headers.items())
    text = f"{head}\n\n{body_text}".strip()

    metadata = {}
    if "Date" in headers:
        metadata["email_date_header"] = headers["Date"]

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type="message/rfc822",
        text=text,
        pages=one_page(text),
        loader="eml-v1",
        metadata=metadata,
    )
    return LoadResult([artifact], [])


def load_image(path: Path, case_id: str, artifact_id: str | None = None,
               filename: str | None = None, source_key: str | None = None) -> LoadResult:
    # with OCR on (ocr.py), the image's text is read by Azure. otherwise, or if OCR fails,
    # it becomes an empty artifact marked needs_ocr. only the first bytes are checked here,
    # the image itself isn't decoded
    if filename is None:
        filename = path.name
    if artifact_id is None:
        artifact_id = make_artifact_id()

    suffix = Path(filename).suffix.lower()
    mime_type, signatures = IMAGE_TYPES[suffix]

    try:
        with path.open("rb") as f:
            start = f.read(8)
    except OSError as e:
        raise LoaderError(f"couldn't read {filename}: {e.strerror}") from e

    if not any(start.startswith(sig) for sig in signatures):
        raise LoaderError(f"{filename} doesn't look like a {suffix} image")

    text, pages = "", one_page("")
    needs_ocr = True
    metadata = {}
    messages = []

    ocr = get_ocr()
    if ocr is not None:
        try:
            read = ocr.read_pages(read_bytes(path, filename))
        except OcrError as e:
            messages.append(f"OCR failed, no text was read: {e}")
        else:
            numbers = sorted(read.texts)
            if numbers:  # a multi-page TIFF gives several pages
                text, pages = join_pages([read.texts[n] for n in numbers])
            needs_ocr = False
            metadata = ocr_metadata(ocr.name, "all", read, numbers)
            if not text.strip():
                messages.append("OCR found no text in this image")

    artifact = Artifact(
        artifact_id=artifact_id,
        case_id=case_id,
        filename=filename,
        source_key=source_key,
        mime_type=mime_type,
        text=text,
        pages=pages,
        needs_ocr=needs_ocr,
        loader="image-v1",
        metadata=metadata,
    )
    return LoadResult([artifact], make_warnings(filename, artifact_id, source_key, messages))


def looks_like_pdf(path: Path) -> bool:
    """True when the bytes are a PDF whatever the name says (AO Levels 5-6 name PDFs .docx/.txt)."""
    try:
        with path.open("rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


LOADERS = {
    ".txt": load_txt,
    ".pdf": load_pdf,
    ".docx": load_docx,
    ".csv": load_csv,
    ".md": load_txt,
    ".xlsx": load_xlsx,
    ".json": load_json,
    ".eml": load_eml,
}
for image_suffix in IMAGE_TYPES:
    LOADERS[image_suffix] = load_image

HEADER_LOADERS = {".csv", ".xlsx"}  # loaders that take has_header
