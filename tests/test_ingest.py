# Tests for timeline_pipeline/ingest

import csv
import io
import logging
import shutil
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

import docx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from timeline_pipeline.ingest import (
    InputFile,
    LoaderError,
    ingest_case,
    ingest_files,
    load_csv,
    load_docx,
    load_image,
    load_pdf,
    load_txt,
)
from timeline_pipeline.schema import TextCoverage, stable_artifact_id, stable_case_id

REPO = Path(__file__).resolve().parents[1]
AUTO_1 = REPO / "reference/test_data/level_1/Auto Claim 1"
POLICE_REPORT = AUTO_1 / "02_Police_Report_Narrative.txt"
FNOL_PDF = AUTO_1 / "01_FNOL_Report.pdf"


def only(result):
    # most loaders give back exactly one artifact
    assert len(result.artifacts) == 1, result.artifacts
    return result.artifacts[0]


def make_pdf(pages) -> bytes:
    # pages is a list of (text or None, has_image)
    writer = PdfWriter()

    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))

    image = DecodedStreamObject()
    image.set_data(b"\x00")
    image.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(1),
        NameObject("/Height"): NumberObject(1),
        NameObject("/ColorSpace"): NameObject("/DeviceGray"),
        NameObject("/BitsPerComponent"): NumberObject(8),
    })
    image = writer._add_object(image)

    for text, has_image in pages:
        page = writer.add_blank_page(612, 792)
        resources = DictionaryObject()
        commands = b""

        if text:
            resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
            commands += b"BT /F1 12 Tf 72 720 Td (" + text.encode() + b") Tj ET\n"
        if has_image:
            resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im1"): image})
            commands += b"q 500 0 0 500 50 50 cm /Im1 Do Q\n"

        content = DecodedStreamObject()
        content.set_data(commands)
        page[NameObject("/Resources")] = resources
        page[NameObject("/Contents")] = writer._add_object(content)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class LoadTxtTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data: bytes):
        path = Path(self.tmp.name) / name
        path.write_bytes(data)
        return path

    def test_real_ao_police_report(self):
        a = only(load_txt(POLICE_REPORT, "case-1"))
        self.assertEqual(a.filename, "02_Police_Report_Narrative.txt")
        self.assertEqual(a.text, POLICE_REPORT.read_bytes().decode("utf-8-sig"))
        self.assertEqual(a.text_coverage, TextCoverage.COMPLETE)
        self.assertFalse(a.needs_ocr)

        self.assertIn("September 8, 2026", a.text)
        self.assertIn("SYN-AUTO-2026-0017", a.text)
        self.assertIn("Capital City Towing", a.text)

    def test_plain_and_unicode_text(self):
        text = "Claimant: José Núñez\nDamage — rear bumper, $1,200 💥\n"
        a = only(load_txt(self.write("note.txt", text.encode("utf-8")), "case-1"))
        self.assertEqual(a.text, text)

    def test_bom_is_removed(self):
        a = only(load_txt(self.write("bom.txt", b"\xef\xbb\xbfLoss date: 2026-03-01"), "case-1"))
        self.assertEqual(a.text, "Loss date: 2026-03-01")

    def test_offsets_match_the_text(self):
        text = "  Line one\r\nLine two\r\n\r\n  "  # crlf + leading/trailing whitespace
        a = only(load_txt(self.write("crlf.txt", text.encode("utf-8")), "case-1"))
        self.assertEqual(a.text, text)  # no strip, no newline conversion
        self.assertEqual(len(a.pages), 1)
        self.assertEqual((a.pages[0].char_start, a.pages[0].char_end), (0, len(text)))
        start = a.text.index("Line two")
        self.assertEqual(a.text[start:start + 8], "Line two")

    def test_empty_file(self):
        a = only(load_txt(self.write("empty.txt", b""), "case-1"))
        self.assertEqual(a.text, "")
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertFalse(a.needs_ocr)  # empty txt isn't an OCR problem

    def test_whitespace_only_file(self):
        a = only(load_txt(self.write("blank.txt", b"  \r\n\t\n"), "case-1"))
        self.assertEqual(a.text, "  \r\n\t\n")
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertFalse(a.needs_ocr)

    def test_reuses_given_artifact_id(self):
        path = self.write("note.txt", b"hello")
        self.assertEqual(only(load_txt(path, "case-1", artifact_id="art-saved")).artifact_id, "art-saved")

    def test_new_id_when_not_given(self):
        path = self.write("note.txt", b"hello")
        self.assertNotEqual(only(load_txt(path, "case-1")).artifact_id, only(load_txt(path, "case-1")).artifact_id)

    def test_invalid_encoding(self):
        path = self.write("latin1.txt", "café".encode("latin-1"))
        with self.assertRaises(LoaderError) as ctx:
            load_txt(path, "case-1")
        self.assertIn("latin1.txt", str(ctx.exception))
        self.assertIn("UTF-8", str(ctx.exception))


    def test_missing_file_is_a_loader_error(self):
        with self.assertRaises(LoaderError):
            load_txt(Path(self.tmp.name) / "gone.txt", "case-1")


class LoadPdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write_pdf(self, pages, name="doc.pdf"):
        path = Path(self.tmp.name) / name
        path.write_bytes(make_pdf(pages))
        return path

    def test_real_ao_fnol(self):
        a = only(load_pdf(FNOL_PDF, "case-1"))
        self.assertEqual(a.mime_type, "application/pdf")
        self.assertEqual(a.loader, "pdf-v1")
        self.assertEqual(len(a.pages), 1)
        self.assertEqual((a.pages[0].char_start, a.pages[0].char_end), (0, len(a.text)))
        self.assertEqual(a.text_coverage, TextCoverage.COMPLETE)
        self.assertFalse(a.needs_ocr)
        self.assertIn("SYN-AUTO-2026-0017", a.text)
        self.assertIn("Date of Loss\nSeptember 8, 2026", a.text)
        self.assertIn("Capital City Towing", a.text)

    def test_multi_page_slices(self):
        path = self.write_pdf([("Page one text", False), ("Second page here", False), ("Third", False)])
        a = only(load_pdf(path, "case-1"))

        self.assertEqual(a.text, "Page one text\n\nSecond page here\n\nThird")
        slices = [a.text[p.char_start:p.char_end] for p in a.pages]
        self.assertEqual(slices, ["Page one text", "Second page here", "Third"])

        self.assertEqual(a.page_for_offset(a.text.index("Second")), 2)
        self.assertIsNone(a.page_for_offset(a.pages[0].char_end))  # in the separator
        self.assertEqual(a.text_coverage, TextCoverage.COMPLETE)

    def test_blank_pdf_is_empty_but_not_ocr(self):
        a = only(load_pdf(self.write_pdf([(None, False)]), "case-1"))
        self.assertEqual(a.text, "")
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertFalse(a.needs_ocr)  # no image, so nothing to OCR

    def test_image_only_pdf_needs_ocr(self):
        a = only(load_pdf(self.write_pdf([(None, True)]), "case-1"))
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertTrue(a.needs_ocr)

    def test_mixed_pdf(self):
        path = self.write_pdf([("Typed first page", False), (None, True), (None, False), ("Last typed page", False)])
        a = only(load_pdf(path, "case-1"))
        self.assertEqual(a.text_coverage, TextCoverage.PARTIAL)
        self.assertEqual(a.empty_pages(), [2, 3])
        self.assertTrue(a.needs_ocr)
        slices = [a.text[p.char_start:p.char_end] for p in a.pages]
        self.assertEqual(slices, ["Typed first page", "", "", "Last typed page"])

    def test_scan_with_text_header_needs_ocr(self):
        a = only(load_pdf(self.write_pdf([("Page 4", True)]), "case-1"))
        self.assertEqual(a.text_coverage, TextCoverage.COMPLETE)
        self.assertTrue(a.needs_ocr)

    def test_known_limit_scan_with_long_header_is_missed(self):
        # the OCR guess misses a scan with a long text header
        a = only(load_pdf(self.write_pdf([("CONFIDENTIAL CLAIM FILE - SCANNED COPY", True)]), "case-1"))
        self.assertFalse(a.needs_ocr)

    def test_page_with_text_and_a_logo_is_fine(self):
        a = only(load_pdf(self.write_pdf([("Claim summary with plenty of typed text on it", True)]), "case-1"))
        self.assertFalse(a.needs_ocr)

    def test_keeps_given_ids(self):
        path = self.write_pdf([("hello there", False)])
        a = only(load_pdf(path, "case-1", "art-saved", "Original Name.pdf", "folder/Original Name.pdf"))
        self.assertEqual(a.artifact_id, "art-saved")
        self.assertEqual(a.filename, "Original Name.pdf")
        self.assertEqual(a.source_key, "folder/Original Name.pdf")

    def test_broken_pdfs(self):
        pypdf_log = logging.getLogger("pypdf")
        old_level = pypdf_log.level
        pypdf_log.setLevel(logging.ERROR)  # pypdf warns loudly about these
        self.addCleanup(pypdf_log.setLevel, old_level)

        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.encrypt("secret")
        encrypted = io.BytesIO()
        writer.write(encrypted)

        real = FNOL_PDF.read_bytes()
        broken = {
            "garbage.pdf": b"not a pdf at all",
            "empty.pdf": b"",
            "truncated.pdf": real[:len(real) // 2],
            "locked.pdf": encrypted.getvalue(),
        }
        for name, data in broken.items():
            with self.subTest(name):
                path = Path(self.tmp.name) / name
                path.write_bytes(data)
                with self.assertRaises(LoaderError) as ctx:
                    load_pdf(path, "case-1")
                self.assertIn(name, str(ctx.exception))

    def test_ingest_files_picks_pdf_loader(self):
        path = self.write_pdf([("hello there", False)], name="original")
        case, report = ingest_files("case-1", [InputFile("art-1", path, "SCAN.PDF")])
        self.assertEqual(case.artifacts[0].mime_type, "application/pdf")
        self.assertEqual(report.failed, [])


def tiny_png() -> bytes:
    # a valid 1x1 grey png, so tests can put a picture in a docx
    def chunk(kind, data):
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00\x00")) + chunk(b"IEND", b"")


def broken_ao_docx(part_name, change) -> bytes:
    # copy a real AO docx but change one file inside the zip
    original = zipfile.ZipFile(AUTO_1 / "04_Insured_Email.docx")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == part_name:
                data = change(data)
            zf.writestr(item, data)
    return out.getvalue()


class LoadDocxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def save(self, document, name="doc.docx"):
        path = Path(self.tmp.name) / name
        document.save(path)
        return path

    def test_real_ao_email(self):
        a = only(load_docx(AUTO_1 / "04_Insured_Email.docx", "case-1"))
        self.assertEqual(a.loader, "docx-v1")
        self.assertIn("wordprocessingml", a.mime_type)
        self.assertEqual(len(a.pages), 1)
        self.assertEqual(a.text_coverage, TextCoverage.COMPLETE)
        self.assertFalse(a.needs_ocr)
        self.assertIn("Sent: September 9, 2026 at 8:14 AM", a.text)
        self.assertIn("rental vehicle from Mid-Michigan Rental on September 9, 2026 at 9:30 AM", a.text)
        self.assertLess(a.text.index("From:"), a.text.index("Sent:"))

    def test_real_ao_table_stays_in_place(self):
        a = only(load_docx(AUTO_1 / "07_Supplemental_Damage_Request.docx", "case-1"))
        title = a.text.index("SUPPLEMENTAL DAMAGE REQUEST")
        table_row = a.text.index("Submitted | September 14, 2026 at 3:55 PM")
        after_table = a.text.index("Additional Damage Identified")
        self.assertLess(title, table_row)
        self.assertLess(table_row, after_table)

    def test_paragraphs_and_tables_in_order(self):
        document = docx.Document()
        document.add_paragraph("Intro")
        document.add_paragraph("")  # empty paragraphs are skipped
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Date"
        table.cell(0, 1).text = "Amount"
        table.cell(1, 0).text = "2026-03-20"
        table.cell(1, 1).text = "$8,450"
        document.add_paragraph("Outro")

        a = only(load_docx(self.save(document), "case-1"))
        self.assertEqual(a.text, "Intro\nDate | Amount\n2026-03-20 | $8,450\nOutro")

    def test_merged_cell_only_once(self):
        document = docx.Document()
        table = document.add_table(rows=1, cols=3)
        merged = table.cell(0, 0).merge(table.cell(0, 1))
        merged.text = "Paid"
        table.cell(0, 2).text = "$100"

        a = only(load_docx(self.save(document), "case-1"))
        self.assertEqual(a.text, "Paid | $100")

    def test_empty_docx(self):
        a = only(load_docx(self.save(docx.Document()), "case-1"))
        self.assertEqual(a.text, "")
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertFalse(a.needs_ocr)

    def test_picture_only_docx_needs_ocr(self):
        image = Path(self.tmp.name) / "scan.png"
        image.write_bytes(tiny_png())
        document = docx.Document()
        document.add_picture(str(image))

        a = only(load_docx(self.save(document), "case-1"))
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertTrue(a.needs_ocr)

    def test_broken_docx(self):
        no_document = io.BytesIO()
        with zipfile.ZipFile(no_document, "w") as zf:
            zf.writestr("hello.txt", "not a word file")

        broken = {
            "garbage.docx": b"not a docx",
            "empty.docx": b"",
            "plain_zip.docx": no_document.getvalue(),
            "really_a_pdf.docx": FNOL_PDF.read_bytes(),
            "bad_xml.docx": broken_ao_docx("word/document.xml", lambda xml: xml[:len(xml) // 2]),
            "not_word.docx": broken_ao_docx("[Content_Types].xml", lambda xml: xml.replace(
                b"wordprocessingml.document.main", b"presentationml.presentation.main")),
        }
        for name, data in broken.items():
            with self.subTest(name):
                path = Path(self.tmp.name) / name
                path.write_bytes(data)
                with self.assertRaises(LoaderError) as ctx:
                    load_docx(path, "case-1")
                self.assertIn(name, str(ctx.exception))

    def test_bad_xml_doesnt_stop_other_files(self):
        bad = Path(self.tmp.name) / "bad.docx"
        bad.write_bytes(broken_ao_docx("word/document.xml", lambda xml: xml[:len(xml) // 2]))

        case, report = ingest_files("case-1", [
            InputFile("art-bad", bad, "bad.docx"),
            InputFile("art-good", AUTO_1 / "04_Insured_Email.docx", "04_Insured_Email.docx"),
        ])
        self.assertEqual([a.artifact_id for a in case.artifacts], ["art-good"])
        self.assertEqual([f.artifact_id for f in report.failed], ["art-bad"])

    def test_header_text_gets_a_warning(self):
        document = docx.Document()
        document.add_paragraph("Body")
        document.sections[0].header.paragraphs[0].text = "Loss date: 2026-03-12"

        result = load_docx(self.save(document), "case-1", "art-1")
        self.assertEqual(only(result).text, "Body")
        self.assertEqual(len(result.warnings), 1)
        self.assertEqual(result.warnings[0].artifact_id, "art-1")
        self.assertIn("header", result.warnings[0].message)

    def test_every_kind_of_header_and_footer(self):
        document = docx.Document()
        document.add_paragraph("Body")
        section = document.sections[0]
        section.different_first_page_header_footer = True
        section.footer.paragraphs[0].text = "footer text"
        section.first_page_header.paragraphs[0].text = "first page header text"
        section.even_page_footer.paragraphs[0].text = "even page footer text"

        messages = [w.message for w in load_docx(self.save(document), "case-1").warnings]
        self.assertEqual(messages, [
            "first page header has text that wasn't extracted",
            "footer has text that wasn't extracted",
            "even page footer has text that wasn't extracted",
        ])

    def test_linked_and_repeated_headers_warn_once(self):
        document = docx.Document()
        document.add_paragraph("Body")
        document.sections[0].header.paragraphs[0].text = "Claim 123"
        document.add_section()  # linked to the first section's header
        third = document.add_section()
        third.header.is_linked_to_previous = False
        third.header.paragraphs[0].text = "Claim 123 continued"

        warnings = load_docx(self.save(document), "case-1").warnings
        self.assertEqual([w.message for w in warnings], ["header has text that wasn't extracted"])

    def test_empty_header_is_fine(self):
        document = docx.Document()
        document.add_paragraph("Body")
        document.sections[0].header.paragraphs[0].text = "   "
        self.assertEqual(load_docx(self.save(document), "case-1").warnings, [])

    def test_nested_table_gets_a_warning(self):
        document = docx.Document()
        outer = document.add_table(rows=1, cols=1)
        outer.cell(0, 0).text = "Outer"
        inner = outer.cell(0, 0).add_table(rows=1, cols=1)
        inner.cell(0, 0).text = "Paid $500 on 2026-03-20"

        result = load_docx(self.save(document), "case-1")
        self.assertNotIn("Paid $500", only(result).text)
        self.assertEqual([w.message for w in result.warnings], ["table inside a table has text that wasn't extracted"])

    def test_ao_email_has_no_warnings(self):
        self.assertEqual(load_docx(AUTO_1 / "04_Insured_Email.docx", "case-1").warnings, [])

    def test_known_limit_vertical_merge_repeats(self):
        # known limit: a cell merged down two rows shows up in both
        document = docx.Document()
        table = document.add_table(rows=2, cols=2)
        merged = table.cell(0, 0).merge(table.cell(1, 0))
        merged.text = "Payments"
        table.cell(0, 1).text = "$100"
        table.cell(1, 1).text = "$200"

        a = only(load_docx(self.save(document), "case-1"))
        self.assertEqual(a.text, "Payments | $100\nPayments | $200")

    def test_warnings_reach_the_report(self):
        document = docx.Document()
        document.add_paragraph("Body")
        document.sections[0].footer.paragraphs[0].text = "Page 1 of 1"
        path = self.save(document, name="original")

        _, report = ingest_files("case-1", [InputFile("art-1", path, "letter.docx")])
        self.assertEqual([(w.filename, w.artifact_id) for w in report.warnings], [("letter.docx", "art-1")])

    def test_keeps_given_ids(self):
        path = self.save(docx.Document(), name="original")
        a = only(load_docx(path, "case-1", "art-saved", "Letter.docx", "letters/Letter.docx"))
        self.assertEqual((a.artifact_id, a.filename, a.source_key),
                         ("art-saved", "Letter.docx", "letters/Letter.docx"))

    def test_ingest_files_picks_docx_loader(self):
        document = docx.Document()
        document.add_paragraph("hello")
        path = self.save(document, name="original")
        case, report = ingest_files("case-1", [InputFile("art-1", path, "LETTER.DOCX")])
        self.assertEqual(case.artifacts[0].loader, "docx-v1")
        self.assertEqual(report.failed, [])

    def test_a_pdf_named_docx_or_txt_is_read_as_a_pdf(self):
        path = Path(self.tmp.name) / "original"
        path.write_bytes(make_pdf([("Payment advice", False)]))
        for name in ("07_Payment_Advice.docx", "05_Insured_Status_Message.txt"):
            with self.subTest(name):
                case, report = ingest_files("case-1", [InputFile("art-1", path, name)])
                self.assertEqual(report.failed, [])
                self.assertEqual(case.artifacts[0].loader, "pdf-v1")
                self.assertEqual(case.artifacts[0].text, "Payment advice")
                self.assertEqual([w.message for w in report.warnings],
                                 [f"read as a PDF although named '{Path(name).suffix}'"])

    def test_a_broken_docx_that_is_not_a_pdf_still_fails(self):
        path = Path(self.tmp.name) / "broken.docx"
        path.write_bytes(b"not a docx")
        case, report = ingest_files("case-1", [InputFile("art-1", path, "broken.docx")])
        self.assertEqual(len(case.artifacts), 0)
        self.assertEqual([f.filename for f in report.failed], ["broken.docx"])


class LoadCsvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, data: bytes, name="data.csv"):
        path = Path(self.tmp.name) / name
        path.write_bytes(data)
        return path

    def load(self, data: bytes, name="data.csv", has_header=True):
        return load_csv(self.write(data, name), "case-1", "art-1", has_header=has_header)

    def test_real_ao_activity_log(self):
        result = load_csv(AUTO_1 / "03_Adjuster_Activity_Log.csv", "case-1", has_header=True)
        a = only(result)
        self.assertEqual(a.loader, "csv-v2")
        self.assertEqual(a.mime_type, "text/csv")
        self.assertEqual(result.warnings, [])
        self.assertEqual(len(a.text.splitlines()), 8)  # one line per data row
        self.assertTrue(a.text.startswith("Entry Timestamp: 2026-09-08 11:05 AM | Author: A. Rivera"))
        self.assertIn("Approved initial repair amount: $6,842.17.", a.text)

    def test_every_ao_cell_is_kept(self):
        # can't catch mixed-up rows, the exact-output tests below do that
        files = sorted((REPO / "reference/test_data/level_1").rglob("*.csv"))
        self.assertEqual(len(files), 20)

        for path in files:
            with self.subTest(path.parent.name):
                result = load_csv(path, "case-1", has_header=True)
                text = only(result).text
                self.assertEqual(result.warnings, [])

                rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"), newline="")))
                for row in rows:
                    for cell in row:
                        if cell.strip():
                            self.assertIn(cell.strip(), text)

    ALICE_BOB = b"Alice,Called insured\nBob,Issued payment\n"

    def test_header_not_specified_keeps_every_row(self):
        result = self.load(self.ALICE_BOB, has_header=None)
        self.assertEqual(only(result).text, "column 1: Alice | column 2: Called insured\n"
                                            "column 1: Bob | column 2: Issued payment")
        self.assertEqual([w.message for w in result.warnings],
                         ["Header setting not specified; all rows were preserved without header labels."])
        self.assertEqual(result.warnings[0].artifact_id, "art-1")

    def test_no_header_keeps_every_row(self):
        result = self.load(self.ALICE_BOB, has_header=False)
        self.assertEqual(only(result).text, "column 1: Alice | column 2: Called insured\n"
                                            "column 1: Bob | column 2: Issued payment")
        self.assertEqual(result.warnings, [])

    def test_has_header_uses_first_row_as_labels(self):
        # the caller said row 1 is a header, so it is, even here
        result = self.load(self.ALICE_BOB, has_header=True)
        self.assertEqual(only(result).text, "Alice: Bob | Called insured: Issued payment")
        self.assertEqual(result.warnings, [])

    def test_header_not_specified_with_a_real_header(self):
        result = self.load(b"Date,Note\n2026-03-01,Called insured\n", has_header=None)
        self.assertEqual(only(result).text, "column 1: Date | column 2: Note\n"
                                            "column 1: 2026-03-01 | column 2: Called insured")

    def test_blank_header_name_gets_a_column_label(self):
        a = only(self.load(b"Date,\n2026-03-01,ok\n"))
        self.assertEqual(a.text, "Date: 2026-03-01 | column 2: ok")

    def test_setting_reaches_the_loader_through_ingest_files(self):
        path = self.write(self.ALICE_BOB, name="original")
        texts = {}
        for setting in (True, False, None):
            case, _ = ingest_files("case-1", [InputFile("art-1", path, "notes.csv", has_header=setting)])
            texts[setting] = case.artifacts[0].text

        self.assertEqual(texts[True], "Alice: Bob | Called insured: Issued payment")
        self.assertEqual(texts[False], "column 1: Alice | column 2: Called insured\n"
                                       "column 1: Bob | column 2: Issued payment")
        self.assertEqual(texts[None], texts[False])

    def test_input_file_defaults_to_not_specified(self):
        path = self.write(self.ALICE_BOB, name="original")
        _, report = ingest_files("case-1", [InputFile("art-1", path, "notes.csv")])
        self.assertIn("Header setting not specified", report.warnings[0].message)

    def test_ingest_case_passes_the_setting(self):
        folder = Path(self.tmp.name) / "case"
        folder.mkdir()
        (folder / "notes.csv").write_bytes(b"Date,Note\n2026-03-01,ok\n")

        labelled, _ = ingest_case(folder, has_header=True)
        unspecified, report = ingest_case(folder)
        self.assertEqual(labelled.artifacts[0].text, "Date: 2026-03-01 | Note: ok")
        self.assertTrue(unspecified.artifacts[0].text.startswith("column 1: Date"))
        self.assertIn("Header setting not specified", report.warnings[0].message)

    def test_quoted_commas(self):
        a = only(self.load(b'Date,Note\n2026-03-01,"Paid $1,200, deductible applied"\n'))
        self.assertEqual(a.text, "Date: 2026-03-01 | Note: Paid $1,200, deductible applied")

    def test_multiline_cell(self):
        a = only(self.load(b'Date,Note\r\n2026-03-01,"Called insured.\r\nLeft voicemail."\r\n2026-03-02,Inspected\r\n'))
        self.assertEqual(a.text, "Date: 2026-03-01 | Note: Called insured.\r\nLeft voicemail.\n"
                                 "Date: 2026-03-02 | Note: Inspected")

    def test_extra_cells_kept_and_reported(self):
        result = self.load(b"Date,Amount\n2026-03-01,$100\n2026-03-02,$200,paid late\n")
        self.assertEqual(only(result).text, "Date: 2026-03-01 | Amount: $100\n"
                                            "Date: 2026-03-02 | Amount: $200 | column 3: paid late")
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("row 3 has more cells", result.warnings[0].message)
        self.assertEqual(result.warnings[0].artifact_id, "art-1")

    def test_several_bad_rows_in_one_warning(self):
        result = self.load(b"A,B\n1,2,3\n4,5\n6,7,8\n")
        self.assertEqual([w.message for w in result.warnings],
                         ["rows 2, 4 have more cells than the header, extra cells are labelled 'column N'"])

    def test_missing_cells_reported(self):
        result = self.load(b"Date,Amount,Note\n2026-03-01\n2026-03-02,$200,ok\n")
        self.assertEqual(only(result).text, "Date: 2026-03-01\nDate: 2026-03-02 | Amount: $200 | Note: ok")
        self.assertEqual([w.message for w in result.warnings], ["row 2 has fewer cells than the header"])

    def test_empty_cells_and_blank_rows_skipped(self):
        a = only(self.load(b"Date,Amount,Note\n2026-03-01,,ok\n,,\n\n"))
        self.assertEqual(a.text, "Date: 2026-03-01 | Note: ok")

    def test_empty_file(self):
        for setting in (True, False, None):
            for data in [b"", b"\n\n", b",,\n , \n"]:
                with self.subTest(setting=setting, data=data):
                    result = self.load(data, has_header=setting)
                    self.assertEqual(only(result).text, "")
                    self.assertEqual(only(result).text_coverage, TextCoverage.EMPTY)
                    self.assertEqual(result.warnings, [])

    def test_header_only(self):
        self.assertEqual(only(self.load(b"Date,Amount\n")).text, "Date | Amount")

    def test_bom_and_crlf(self):
        a = only(self.load(b"\xef\xbb\xbfDate,Note\r\n2026-03-01,ok\r\n"))
        self.assertEqual(a.text, "Date: 2026-03-01 | Note: ok")

    def test_broken_csv(self):
        for name, data in [("unclosed.csv", b'Date,Note\n2026-03-01,"oops\n2026-03-02,ok\n'),
                           ("latin1.csv", "Date,Note\n2026-03-01,café\n".encode("latin-1"))]:
            with self.subTest(name):
                with self.assertRaises(LoaderError) as ctx:
                    self.load(data, name)
                self.assertIn(name, str(ctx.exception))

    def test_keeps_given_ids(self):
        path = self.write(b"Date\n2026-03-01\n", name="original")
        a = only(load_csv(path, "case-1", "art-saved", "Log.csv", "logs/Log.csv"))
        self.assertEqual((a.artifact_id, a.filename, a.source_key), ("art-saved", "Log.csv", "logs/Log.csv"))

    def test_ingest_files_picks_csv_loader_and_keeps_warnings(self):
        path = self.write(b"Date\n2026-03-01,extra\n", name="original")
        case, report = ingest_files("case-1", [InputFile("art-1", path, "LOG.CSV", has_header=True)])
        self.assertEqual(case.artifacts[0].loader, "csv-v2")
        self.assertEqual([w.artifact_id for w in report.warnings], ["art-1"])


class LoadImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data: bytes):
        path = Path(self.tmp.name) / name
        path.write_bytes(data)
        return path

    def test_real_ao_tow_receipt(self):
        a = only(load_image(AUTO_1 / "09_Tow_Receipt.jpg", "case-1"))
        self.assertEqual(a.text, "")
        self.assertEqual([(p.page_number, p.char_start, p.char_end) for p in a.pages], [(1, 0, 0)])
        self.assertEqual(a.text_coverage, TextCoverage.EMPTY)
        self.assertTrue(a.needs_ocr)
        self.assertEqual(a.mime_type, "image/jpeg")
        self.assertEqual(a.loader, "image-v1")

    def test_each_image_type(self):
        files = {
            "scan.png": (tiny_png(), "image/png"),
            "scan.tif": (b"II*\x00rest", "image/tiff"),
            "scan.TIFF": (b"MM\x00*rest", "image/tiff"),
            "scan.bmp": (b"BMrest", "image/bmp"),
            "scan.JPEG": (b"\xff\xd8\xff\xe0rest", "image/jpeg"),
        }
        for name, (data, mime_type) in files.items():
            with self.subTest(name):
                a = only(load_image(self.write(name, data), "case-1"))
                self.assertEqual(a.mime_type, mime_type)
                self.assertTrue(a.needs_ocr)

    def test_wrong_contents_rejected(self):
        broken = {
            "renamed_pdf.jpg": FNOL_PDF.read_bytes(),
            "empty.png": b"",
            "text.bmp": b"hello",
        }
        for name, data in broken.items():
            with self.subTest(name):
                with self.assertRaises(LoaderError) as ctx:
                    load_image(self.write(name, data), "case-1")
                self.assertIn(name, str(ctx.exception))

    def test_keeps_given_ids(self):
        path = self.write("original", b"\xff\xd8\xff\xe0")
        a = only(load_image(path, "case-1", "art-saved", "Receipt.jpg", "photos/Receipt.jpg"))
        self.assertEqual((a.artifact_id, a.filename, a.source_key), ("art-saved", "Receipt.jpg", "photos/Receipt.jpg"))

    def test_report_shows_it_needs_ocr(self):
        path = self.write("original", b"\xff\xd8\xff\xe0")
        case, report = ingest_files("case-1", [InputFile("art-1", path, "RECEIPT.JPG")])
        self.assertEqual(case.artifacts[0].loader, "image-v1")
        self.assertEqual(report.failed, [])
        (gap,) = report.incomplete_coverage
        self.assertEqual((gap.artifact_id, gap.needs_ocr, gap.pages_without_text), ("art-1", True, [1]))


class IngestCaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.case_dir = Path(self.tmp.name)

    def write(self, name, data: bytes):
        path = self.case_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_mixed_folder(self):
        self.write("01_note.txt", b"Loss date: 2026-03-01")
        self.write("02_EMPTY.TXT", b"")
        self.write("03_bad.txt", "café".encode("latin-1"))
        self.write("04_photo.heic", b"ftypheic")

        case, report = ingest_case(self.case_dir)

        # bad files don't stop the good ones from loading
        self.assertEqual([a.filename for a in case.artifacts], ["01_note.txt", "02_EMPTY.TXT"])
        self.assertEqual([f.filename for f in report.loaded], ["01_note.txt", "02_EMPTY.TXT"])
        self.assertEqual([f.filename for f in report.failed], ["03_bad.txt", "04_photo.heic"])
        self.assertIn("UTF-8", report.failed[0].reason)
        self.assertIn("unsupported", report.failed[1].reason)

        # empty file loads but shows up as missing text
        self.assertEqual([g.filename for g in report.incomplete_coverage], ["02_EMPTY.TXT"])

        self.assertEqual(report.case_id, case.case_id)
        for a in case.artifacts:
            self.assertEqual(a.case_id, case.case_id)

    def test_files_in_subfolders_are_found(self):
        self.write("01_note.txt", b"top")
        self.write("photos/scene.jpg", b"\xff\xd8\xff\xe0")
        self.write("letters/2026/march/letter.txt", b"deep")
        (self.case_dir / "empty_folder").mkdir()

        case, report = ingest_case(self.case_dir)
        self.assertEqual([a.source_key for a in case.artifacts],
                         ["01_note.txt", "letters/2026/march/letter.txt", "photos/scene.jpg"])
        self.assertEqual([a.filename for a in case.artifacts], ["01_note.txt", "letter.txt", "scene.jpg"])
        self.assertEqual(report.failed, [])
        self.assertEqual(report.warnings, [])

    def test_same_filename_in_different_folders(self):
        self.write("insured/notes.txt", b"from the insured")
        self.write("adjuster/notes.txt", b"from the adjuster")

        case, _ = ingest_case(self.case_dir, "level_1", "Case A")
        by_key = {a.source_key: a for a in case.artifacts}

        self.assertEqual(sorted(by_key), ["adjuster/notes.txt", "insured/notes.txt"])
        self.assertNotEqual(by_key["adjuster/notes.txt"].artifact_id, by_key["insured/notes.txt"].artifact_id)
        self.assertEqual(by_key["insured/notes.txt"].text, "from the insured")
        self.assertEqual(by_key["adjuster/notes.txt"].text, "from the adjuster")

    def test_nested_stable_ids_use_the_relative_path(self):
        self.write("letters/notes.txt", b"hi")
        case, _ = ingest_case(self.case_dir, "level_1", "Case A")

        case_id = stable_case_id("level_1", "Case A")
        self.assertEqual(case.artifacts[0].artifact_id, stable_artifact_id(case_id, "letters/notes.txt"))

        again, _ = ingest_case(self.case_dir, "level_1", "Case A")
        self.assertEqual(case, again)

    def test_moving_a_file_changes_its_id(self):
        self.write("notes.txt", b"hi")
        before, _ = ingest_case(self.case_dir, "level_1", "Case A")

        (self.case_dir / "moved").mkdir()
        (self.case_dir / "notes.txt").rename(self.case_dir / "moved" / "notes.txt")
        after, _ = ingest_case(self.case_dir, "level_1", "Case A")

        self.assertNotEqual(before.artifacts[0].artifact_id, after.artifacts[0].artifact_id)

    def test_system_files_skipped_with_a_warning(self):
        self.write("note.txt", b"hi")
        self.write(".DS_Store", b"junk")
        self.write("photos/Thumbs.db", b"junk")
        self.write("__MACOSX/._note.txt", b"junk")
        self.write("._note.txt", b"junk")

        case, report = ingest_case(self.case_dir)
        self.assertEqual([a.source_key for a in case.artifacts], ["note.txt"])
        self.assertEqual(report.failed, [])
        self.assertEqual(sorted(w.source_key for w in report.warnings),
                         [".DS_Store", "._note.txt", "__MACOSX/._note.txt", "photos/Thumbs.db"])
        for w in report.warnings:
            self.assertEqual(w.message, "system file, skipped")

    def test_new_case_id_each_run(self):
        self.write("note.txt", b"hi")
        self.assertNotEqual(ingest_case(self.case_dir)[0].case_id, ingest_case(self.case_dir)[0].case_id)

    def test_not_a_folder(self):
        with self.assertRaises(NotADirectoryError):
            ingest_case(self.case_dir / "missing")

    def test_stable_ids_with_batch_and_case_key(self):
        self.write("note.txt", b"hi")
        first, _ = ingest_case(self.case_dir, "level_1", "Case A")
        second, _ = ingest_case(self.case_dir, "level_1", "Case A")
        self.assertEqual(first, second)

        case_id = stable_case_id("level_1", "Case A")
        (artifact,) = first.artifacts
        self.assertEqual(first.case_id, case_id)
        self.assertEqual(artifact.artifact_id, stable_artifact_id(case_id, "note.txt"))
        self.assertEqual(artifact.source_key, "note.txt")

    def test_same_case_name_in_another_batch_gets_other_ids(self):
        self.write("note.txt", b"hi")
        a, _ = ingest_case(self.case_dir, "level_1", "Case A")
        b, _ = ingest_case(self.case_dir, "level_2", "Case A")
        self.assertNotEqual(a.case_id, b.case_id)
        self.assertNotEqual(a.artifacts[0].artifact_id, b.artifacts[0].artifact_id)

    def test_same_ids_from_a_different_folder(self):
        # copying the case somewhere else must not change its ids
        self.write("note.txt", b"hi")
        with tempfile.TemporaryDirectory() as other:
            copy = Path(other) / "somewhere" / "else"
            shutil.copytree(self.case_dir, copy)
            a, _ = ingest_case(self.case_dir, "level_1", "Case A")
            b, _ = ingest_case(copy, "level_1", "Case A")
        self.assertEqual([x.artifact_id for x in a.artifacts], [x.artifact_id for x in b.artifacts])
        self.assertEqual(a.case_id, b.case_id)

    def test_batch_key_needs_case_key(self):
        self.write("note.txt", b"hi")
        with self.assertRaises(ValueError):
            ingest_case(self.case_dir, batch_key="level_1")

    def test_real_ao_case(self):
        case, report = ingest_case(POLICE_REPORT.parent)
        txt_files = [a.filename for a in case.artifacts]
        self.assertIn("02_Police_Report_Narrative.txt", txt_files)
        # every file is either loaded or listed as failed
        self.assertEqual(len(report.loaded) + len(report.failed), len(list(POLICE_REPORT.parent.iterdir())))


if __name__ == "__main__":
    unittest.main()
