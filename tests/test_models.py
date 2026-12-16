# Tests for the Artifact / Case models and the ingestion report

import unittest

from pydantic import ValidationError

from timeline_pipeline.ingest import IngestionReport
from timeline_pipeline.schema import Artifact, Case, PageRange, TextCoverage


def page(n, start, end):
    return PageRange(page_number=n, char_start=start, char_end=end)


def one_page(text, case_id="case-1", filename="notes.txt", needs_ocr=False):
    return Artifact(case_id=case_id, filename=filename, text=text,
                    pages=[page(1, 0, len(text))], needs_ocr=needs_ocr)


class ArtifactTests(unittest.TestCase):
    def test_same_filename_gets_different_ids(self):
        a = one_page("hello")
        b = one_page("hello")
        self.assertNotEqual(a.artifact_id, b.artifact_id)

    def test_coverage(self):
        partial = Artifact(case_id="case-1", filename="scan.pdf", text="page one\n\n",
                           pages=[page(1, 0, 8), page(2, 10, 10)])
        self.assertEqual(one_page("hello").text_coverage, TextCoverage.COMPLETE)
        self.assertEqual(partial.text_coverage, TextCoverage.PARTIAL)
        self.assertEqual(partial.empty_pages(), [2])
        self.assertEqual(one_page("").text_coverage, TextCoverage.EMPTY)

    def test_whitespace_is_not_text(self):
        blank = one_page("   \n\t")
        self.assertEqual(blank.text_coverage, TextCoverage.EMPTY)
        self.assertFalse(blank.needs_ocr)  # empty txt isn't an OCR problem

    def test_whitespace_separator_between_pages_is_ok(self):
        a = Artifact(case_id="case-1", filename="a.pdf", text="one\n\ntwo",
                     pages=[page(1, 0, 3), page(2, 5, 8)])
        self.assertEqual(len(a.pages), 2)

    def test_bad_page_ranges(self):
        bad = {
            "past the end": ("hello", [page(1, 0, 99)]),
            "doesn't start at 0": ("hello", [page(1, 1, 5)]),
            "text after last page": ("hello", [page(1, 0, 3)]),
            "wrong page number": ("hello", [page(2, 0, 5)]),
            "end before start": ("hello", [page(1, 0, 0), page(2, 5, 3)]),
            "overlapping": ("abcdef", [page(1, 0, 4), page(2, 2, 6)]),
            "text hidden in gap": ("ab XX cd", [page(1, 0, 2), page(2, 6, 8)]),
        }
        for name, (text, pages) in bad.items():
            with self.subTest(name):
                with self.assertRaises(ValidationError):
                    Artifact(case_id="case-1", filename="x.txt", text=text, pages=pages)

    def test_page_for_offset(self):
        a = Artifact(case_id="case-1", filename="a.pdf", text="one\n\ntwo",
                     pages=[page(1, 0, 3), page(2, 5, 8)])
        self.assertEqual(a.page_for_offset(0), 1)
        self.assertEqual(a.page_for_offset(2), 1)
        self.assertEqual(a.page_for_offset(5), 2)
        self.assertIsNone(a.page_for_offset(3))  # separator gap
        self.assertIsNone(a.page_for_offset(4))
        self.assertIsNone(a.page_for_offset(8))  # past the end
        self.assertIsNone(a.page_for_offset(-1))

    def test_page_for_offset_skips_empty_pages(self):
        a = Artifact(case_id="case-1", filename="a.pdf", text="one",
                     pages=[page(1, 0, 0), page(2, 0, 3)])
        self.assertEqual(a.page_for_offset(0), 2)

    def test_needs_at_least_one_page(self):
        with self.assertRaises(ValidationError):
            Artifact(case_id="case-1", filename="x.txt", text="", pages=[])

    def test_cant_change_after_creating(self):
        a = one_page("hello")
        with self.assertRaises(ValidationError):
            a.text = "x"
        with self.assertRaises(ValidationError):
            a.pages[0].char_end = 1


class CaseTests(unittest.TestCase):
    def test_duplicate_artifact_ids_rejected(self):
        a = one_page("hello")
        with self.assertRaises(ValidationError):
            Case(case_id="case-1", artifacts=[a, a])

    def test_artifact_from_other_case_rejected(self):
        with self.assertRaises(ValidationError):
            Case(case_id="case-2", artifacts=[one_page("hello")])

    def test_cant_append_to_case(self):
        case = Case(case_id="case-1", artifacts=[one_page("a")])
        with self.assertRaises(AttributeError):
            case.artifacts.append(one_page("b"))  # tuple, have to build a new Case

    def test_json_round_trip(self):
        case = Case(case_id="case-1", artifacts=[one_page("hello"), one_page("")])
        self.assertEqual(Case.model_validate_json(case.model_dump_json()), case)


class ReportTests(unittest.TestCase):
    def test_loaded_and_coverage(self):
        report = IngestionReport(case_id="case-1")
        report.add_artifact(one_page("hello"))
        report.add_artifact(one_page("", filename="tow.jpg", needs_ocr=True))
        self.assertEqual(len(report.loaded), 2)
        self.assertEqual([g.filename for g in report.incomplete_coverage], ["tow.jpg"])
        self.assertEqual(report.incomplete_coverage[0].pages_without_text, [1])

    def test_scan_with_text_header_still_reported(self):
        # a scan with only "Page 1" as text is COMPLETE but still needs OCR
        scan = one_page("Page 1", filename="scan.pdf", needs_ocr=True)
        self.assertEqual(scan.text_coverage, TextCoverage.COMPLETE)
        report = IngestionReport(case_id="case-1")
        report.add_artifact(scan)
        self.assertEqual(len(report.incomplete_coverage), 1)
        gap = report.incomplete_coverage[0]
        self.assertTrue(gap.needs_ocr)
        self.assertEqual(gap.pages_without_text, [])

    def test_artifact_from_other_case_rejected(self):
        report = IngestionReport(case_id="case-2")
        with self.assertRaises(ValueError):
            report.add_artifact(one_page("hello"))

    def test_failures_and_warnings(self):
        report = IngestionReport(case_id="case-1")
        report.add_failure("x.exe", "unsupported file type")
        report.add_warning("blank.txt", "file is empty")
        self.assertEqual(report.failed[0].reason, "unsupported file type")
        self.assertIsNone(report.warnings[0].artifact_id)


if __name__ == "__main__":
    unittest.main()
