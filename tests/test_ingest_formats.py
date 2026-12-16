# Tests for the XLSX, JSON, EML and MD loaders and the ground-truth guard.

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from timeline_pipeline.ingest import ingest_case, ingest_files, InputFile
from timeline_pipeline.ingest.loaders import LOADERS, LoaderError, load_eml, load_json, load_xlsx
from timeline_pipeline.schema import part_artifact_id


class FormatTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name, data):
        path = self.dir / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def workbook(self, sheets):
        wb = Workbook()
        wb.remove(wb.active)
        for name, rows in sheets.items():
            ws = wb.create_sheet(name)
            for row in rows:
                ws.append(row)
        path = self.dir / "book.xlsx"
        wb.save(path)
        return path

    def test_registered(self):
        for suffix in (".xlsx", ".json", ".eml", ".md"):
            self.assertIn(suffix, LOADERS)

    def test_xlsx_one_sheet_keeps_artifact_id(self):
        path = self.workbook({"Pay": [["Payment Date", "Amount"], ["2026-03-20", 8450]]})
        result = load_xlsx(path, "case-1", "art-1", has_header=True)
        self.assertEqual(len(result.artifacts), 1)
        art = result.artifacts[0]
        self.assertEqual(art.artifact_id, "art-1")
        self.assertIn("Payment Date: 2026-03-20", art.text)
        self.assertEqual(art.metadata["sheet"], "Pay")

    def test_xlsx_sheets_get_derived_ids_and_empty_sheet_is_dropped(self):
        path = self.workbook({"A": [["x"], ["1"]], "B": [["y"], ["2"]], "Empty": []})
        result = load_xlsx(path, "case-1", "art-1", has_header=True)
        self.assertEqual([a.metadata["sheet"] for a in result.artifacts], ["A", "B"])
        self.assertEqual(result.artifacts[0].artifact_id, part_artifact_id("art-1", "A"))

    def test_xlsx_without_header_setting_warns(self):
        path = self.workbook({"A": [["x"], ["1"]]})
        result = load_xlsx(path, "case-1", "art-1")
        self.assertTrue(result.warnings)

    def test_xlsx_corrupt_is_loader_error(self):
        path = self.write("bad.xlsx", b"not a workbook")
        with self.assertRaises(LoaderError):
            load_xlsx(path, "case-1")

    def test_json_pretty_printed(self):
        path = self.write("a.json", '{"claim": {"paid": 100}}')
        art = load_json(path, "case-1").artifacts[0]
        self.assertIn('"paid": 100', art.text)

    def test_json_invalid(self):
        with self.assertRaises(LoaderError):
            load_json(self.write("a.json", "{nope"), "case-1")

    def test_eml_headers_body_and_date_hint(self):
        raw = ("From: a@x.com\nTo: b@x.com\nDate: Mon, 02 Mar 2026 10:00:00 +0000\n"
               "Subject: Loss\n\nThe car was hit on Friday.\n")
        art = load_eml(self.write("m.eml", raw), "case-1").artifacts[0]
        self.assertIn("Subject: Loss", art.text)
        self.assertIn("The car was hit on Friday.", art.text)
        self.assertEqual(art.metadata["email_date_header"], "Mon, 02 Mar 2026 10:00:00 +0000")

    def test_md_loads_as_text(self):
        case, report = ingest_files("case-1", [InputFile("art-1", self.write("n.md", "# Note\nhello"), "n.md")])
        self.assertEqual(report.failed, [])
        self.assertIn("hello", case.artifacts[0].text)

    def test_ground_truth_is_never_ingested(self):
        self.write("note.txt", "claim note")
        self.write("ground_truth.json", json.dumps({"events": []}))
        case, report = ingest_case(self.dir)
        self.assertEqual([a.filename for a in case.artifacts], ["note.txt"])
        self.assertTrue(any("ground truth" in w.message for w in report.warnings))


if __name__ == "__main__":
    unittest.main()
