# Tests for eval/import_ao_packets.py (the AO packet + ground-truth importer).
# run from the repo root: uv run python -m unittest discover tests
#
# Each case here is a defect found by probing the importer: a bad packet used to
# kill the whole run, a failed case used to leave a ground_truth.json behind, and
# so on. The batches are synthetic so the assertions don't depend on data/v1.

import contextlib
import csv
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from eval import import_ao_packets as imp

L2_HEADER = ["Claim ID", "Event Date", "Event", "Date Extraction Type",
             "Source Document(s)", "Source Document Date(s)", "Policy Type"]
L4_HEADER = ["Claim ID", "Event Date", "Event", "Primary Source", "Source Document Date",
             "Extraction Type", "Required Source Documents", "Dependency Chain"]
L5_HEADER = ["Event ID", "Event", "Expected event date", "Expected status", "Source documents",
             "Evidence / reasoning", "Resolution policy"]

BATCH = "Level%202%20Claim%20Packet%20A"
NOTE = "Payment issued 2026-03-08.\r\n"


def l2_row(claim="SYN-1", date="2026-03-08", event="payment issued",
           basis="Referenced", sources="01_Note.txt", dates="2026-03-08"):
    return [claim, date, event, basis, sources, dates, "Personal Auto"]


def l5_row(event="Repair estimate completed", date="2026-02-17", status="confirmed",
           sources="01_Note.txt"):
    return ["E01", event, date, status, sources, "stated in the source", "Include in timeline"]


class ImporterTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "out"

    def tearDown(self):
        self._tmp.cleanup()

    # ---- fixture builders ----

    def write_csv(self, path: Path, header, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(header)
        writer.writerows(rows)
        path.write_bytes(b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8"))

    def make_zip(self, path: Path, files: dict[str, str], raw: bytes | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        if raw is not None:
            path.write_bytes(raw)
            return
        with zipfile.ZipFile(path, "w") as zf:
            for name, text in files.items():
                zf.writestr(name, text)

    def add_packet(self, root: Path, name: str, header, rows,
                   files: dict[str, str] | None = None, raw_zip: bytes | None = None):
        batch = root / BATCH
        self.write_csv(batch / f"{name} Ground Truth.csv", header, rows)
        self.make_zip(batch / f"{name}.zip",
                      {"01_Note.txt": NOTE} if files is None else files, raw=raw_zip)

    # ---- running the importer ----

    def run_import(self, root=None, out=None, **kwargs):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            code = imp.import_packets(root or self.tmp / "src",
                                      out or self.out, **kwargs)
        return code, captured.getvalue()

    def ground_truths(self, out=None):
        return sorted((out or self.out).rglob("ground_truth.json"))

    def read_gt(self, case="Level 2 Claim Packet 1", batch="level_2_packet_a"):
        path = self.out / batch / case / "ground_truth.json"
        return json.loads(path.read_text(encoding="utf-8"))


class BadPacketTests(ImporterTestCase):
    """One damaged packet is one failed line: no traceback, no ground truth."""

    def assert_one_failure(self, code, output, needle):
        self.assertEqual(code, 1)
        self.assertIn(needle, output)
        self.assertEqual(self.ground_truths(), [], "a failed case must not be written")

    def test_unmapped_extraction_label_is_named_not_a_keyerror(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row(basis="Derived")])
        self.assert_one_failure(*self.run_import(), needle="unknown extraction type 'Derived'")

    def test_unmapped_event_label_is_named_not_a_keyerror(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row(event="teleported to the moon")])
        self.assert_one_failure(*self.run_import(), needle="unmapped ground-truth event label")

    def test_missing_column_is_reported_by_name(self):
        header = [column for column in L2_HEADER if column != "Event"]
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", header,
                        [[value for i, value in enumerate(l2_row()) if i != 2]])
        self.assert_one_failure(*self.run_import(), needle="missing required column(s) ['Event']")

    def test_blank_source_is_a_value_error_not_an_index_error(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row(sources="", dates="")])
        self.assert_one_failure(*self.run_import(), needle="no source document listed")

    def test_blank_primary_source_in_level_4(self):
        row = ["SYN-1", "2026-03-08", "payment issued", "", "2026-03-08",
               "Explicit", "", ""]
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L4_HEADER,
                        [row], files={"01_Note.txt": NOTE})
        self.assert_one_failure(*self.run_import(), needle="no primary source listed")

    def test_corrupt_zip_fails_one_case_instead_of_aborting(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row()], raw_zip=b"PK\x03\x04 this is not a real zip")
        self.assert_one_failure(*self.run_import(), needle="as a zip")

    def test_a_bad_case_does_not_stop_the_next_case(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row(basis="Derived")])
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 2", L2_HEADER, [l2_row()])

        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("Packet 1", output)
        self.assertEqual([p.parent.name for p in self.ground_truths()],
                         ["Level 2 Claim Packet 2"])


class UndatedTests(ImporterTestCase):
    """An unreadable date is unknown + `undated`, never `day` with no flag."""

    def test_level_2_unparseable_date(self):
        for raw in ("TBD", "8 March 2026", "2026-03-08T00:00:00", ""):
            with self.subTest(raw=raw):
                self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                                [l2_row(date=raw)])
                code, _ = self.run_import()
                self.assertEqual(code, 0)
                event = self.read_gt()["events"][0]
                self.assertIsNone(event["event_date"])
                self.assertEqual(event["date_precision"], "unknown")
                self.assertIn("undated", event["flags"])

    def test_level_4_unparseable_date(self):
        row = ["SYN-1", "13/08/2026", "payment issued", "01_Note.txt", "2026-03-08",
               "Explicit", "", ""]
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L4_HEADER,
                        [row], files={"01_Note.txt": NOTE})

        code, _ = self.run_import()

        self.assertEqual(code, 0)
        event = self.read_gt(batch="level_2_packet_a")["events"][0]
        self.assertIsNone(event["event_date"])
        self.assertEqual(event["date_precision"], "unknown")
        self.assertEqual(event["flags"], ["undated"])

    def test_a_parseable_date_is_still_day_and_unflagged(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER, [l2_row()])
        self.run_import()
        event = self.read_gt()["events"][0]
        self.assertEqual(event["event_date"], "2026-03-08")
        self.assertEqual(event["flags"], [])


class FailedCaseOutputTests(ImporterTestCase):
    """A case that fails the cross-check must not look imported."""

    def test_missing_cited_file_writes_nothing_and_is_not_counted(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row()], files={"02_Other.txt": "unrelated"})

        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("not in the packet", output)
        self.assertEqual(self.ground_truths(), [])
        self.assertIn("imported 0 cases", output)

    def test_unreadable_artifact_is_not_reported_as_missing(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row(sources="01_Note.pdf", dates="2026-03-08")],
                        files={"01_Note.pdf": "%PDF-1.4\nnot really a pdf"})

        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("could not be read", output)
        self.assertIn("01_Note.pdf", output)
        self.assertNotIn("not in the packet", output)
        self.assertEqual(self.ground_truths(), [])


class RootTests(ImporterTestCase):
    """A typo'd path must not look like an empty import."""

    def test_nonexistent_root_errors(self):
        code, output = self.run_import(root=self.tmp / "does_not_exist")
        self.assertEqual(code, 1)
        self.assertIn("is not a directory", output)

    def test_root_that_is_a_file_errors(self):
        path = self.tmp / "afile.txt"
        path.write_text("x", encoding="utf-8")
        code, output = self.run_import(root=path)
        self.assertEqual(code, 1)
        self.assertIn("is not a directory", output)

    def test_root_without_ground_truth_csvs_errors(self):
        (self.tmp / "src" / BATCH).mkdir(parents=True)
        code, output = self.run_import()
        self.assertEqual(code, 1)
        self.assertIn("no '*Ground Truth.csv' files", output)

    def test_out_pointing_at_a_file_errors_without_writing(self):
        target = self.tmp / "existing.txt"
        target.write_text("x", encoding="utf-8")
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER, [l2_row()])

        code, output = self.run_import(out=target)

        self.assertEqual(code, 1)
        self.assertIn("is not a directory", output)
        self.assertEqual(target.read_text(encoding="utf-8"), "x")


class ReimportProtectionTests(ImporterTestCase):
    """Re-importing replaces a case folder, so it must not delete unknown files."""

    def setUp(self):
        super().setUp()
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER, [l2_row()])
        self.run_import()
        self.case_dir = self.out / "level_2_packet_a" / "Level 2 Claim Packet 1"

    def test_clean_reimport_needs_no_flag(self):
        code, _ = self.run_import()
        self.assertEqual(code, 0)
        self.assertTrue((self.case_dir / "ground_truth.json").is_file())

    def test_hand_added_file_stops_the_reimport(self):
        hand = self.case_dir / "HAND_EDITED.json"
        hand.write_text("do not lose me", encoding="utf-8")

        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("--force", output)
        self.assertTrue(hand.is_file())

    def test_nested_hand_added_file_also_stops_it(self):
        nested = self.case_dir / "notes" / "review.md"
        nested.parent.mkdir()
        nested.write_text("mine", encoding="utf-8")

        code, _ = self.run_import()

        self.assertEqual(code, 1)
        self.assertTrue(nested.is_file())

    def test_force_replaces_the_case_folder(self):
        hand = self.case_dir / "HAND_EDITED.json"
        hand.write_text("do not lose me", encoding="utf-8")

        code, _ = self.run_import(force=True)

        self.assertEqual(code, 0)
        self.assertFalse(hand.exists())
        self.assertTrue((self.case_dir / "ground_truth.json").is_file())


class ConversionTests(ImporterTestCase):
    """The parts of a row that were silently accepted now fail loudly or are kept."""

    def test_sources_and_dates_count_mismatch(self):
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER,
                        [l2_row(sources="01_Note.txt; 02_Note.txt", dates="2026-03-08")])
        code, output = self.run_import()
        self.assertEqual(code, 1)
        self.assertIn("2 sources but 1 dates", output)

    def test_level_3_relative_row_is_left_undated_when_repairing(self):
        header = ["Packet", "Claim ID", "Policy Type", "Scenario", "Event", "Event Date",
                  "Source Document", "Source Document Date", "Extraction Type",
                  "Relative Expression", "Anchor Date", "Relative Unit", "Status"]
        row = ["6", "SYN-L3-006", "Commercial Property", "roof leak", "roof leak discovered",
               "March 8, 2026", "01_Note.txt", "February 24, 2026", "Relative",
               "some time back", "February 22, 2026", "day", "Completed"]
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", header, [row])

        self.run_import(repair_l3=True)

        event = self.read_gt()["events"][0]
        self.assertIsNone(event["event_date"])
        self.assertIn("undated", event["flags"])
        self.assertIn("unrepaired", event["dependency_chain"])

    def test_level_3_relative_row_is_derived_from_the_anchor(self):
        header = ["Packet", "Claim ID", "Policy Type", "Scenario", "Event", "Event Date",
                  "Source Document", "Source Document Date", "Extraction Type",
                  "Relative Expression", "Anchor Date", "Relative Unit", "Status"]
        row = ["6", "SYN-L3-006", "Commercial Property", "roof leak", "roof leak discovered",
               "March 8, 2026", "01_Note.txt", "February 24, 2026", "Relative",
               "two days ago", "February 22, 2026", "day", "Completed"]
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", header, [row])

        self.run_import(repair_l3=True)

        event = self.read_gt()["events"][0]
        self.assertEqual(event["event_date"], "2026-02-20")
        self.assertIn("derived from anchor", event["dependency_chain"])

    def test_line_of_business_comes_from_the_batch_index(self):
        batch = self.tmp / "src" / "Level%204%20Claim%20Packet%20A"
        self.write_csv(batch / "Level 4 Claim Packet Index.csv",
                       ["Claim ID", "Policy Line"], [["SYN-1", "Commercial Auto"]])
        row = ["SYN-1", "2026-03-08", "payment issued", "01_Note.txt", "2026-03-08",
               "Explicit", "", ""]
        self.write_csv(batch / "Level 4 Claim Packet 1 Ground Truth.csv", L4_HEADER, [row])
        self.make_zip(batch / "Level 4 Claim Packet 1.zip", {"01_Note.txt": NOTE})

        self.run_import()

        gt = self.read_gt(case="Level 4 Claim Packet 1", batch="level_4_packet_a")
        self.assertEqual(gt["line_of_business"], "Commercial Auto")

    def test_aggregate_and_manifest_csvs_are_skipped_not_imported(self):
        batch = self.tmp / "src" / BATCH
        self.write_csv(batch / "Level 2 Master Ground Truth.csv", L2_HEADER, [l2_row()])
        self.write_csv(batch / "Level 2 Claim Packet Index Ground Truth.csv", L2_HEADER, [l2_row()])
        self.add_packet(self.tmp / "src", "Level 2 Claim Packet 1", L2_HEADER, [l2_row()])

        code, output = self.run_import()

        self.assertEqual(code, 0)
        self.assertIn("skipped 2", output)
        self.assertEqual(len(self.ground_truths()), 1)


if __name__ == "__main__":
    unittest.main()


class BackendLayoutTests(unittest.TestCase):
    # backend stores batches as reference/test_data/level_<N>/<Batch>/{Packets, Ground Truth}/
    def test_batch_without_a_level_in_its_name_gets_it_from_the_packet(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "level_2" / "Packet A"
            (root / "Packets").mkdir(parents=True)
            (root / "Ground Truth").mkdir()
            name = "Level 2 Claim Packet 1"
            with zipfile.ZipFile(root / "Packets" / f"{name}.zip", "w") as zf:
                zf.writestr("01_FNOL.txt", "Claim reported on January 5, 2026.")
            (root / "Ground Truth" / f"{name} Ground Truth.csv").write_text(
                "Claim ID,Event Date,Event,Date Extraction Type,Source Document(s),Source Document Date(s),Policy Type\n"
                "SYN-1,2026-01-05,claim reported,Explicit,01_FNOL.txt,2026-01-05,Homeowners\n", encoding="utf-8")
            out = Path(folder) / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                code = imp.import_packets(Path(folder), out)
            self.assertEqual(code, 0)
            self.assertTrue((out / "level_2_packet_a" / name / "ground_truth.json").is_file())

    def test_data_team_labels_are_mapped(self):
        # Mint Menakanit's event types for AO's Level 3 packet 20-29 labels
        self.assertEqual(imp.LABEL_TO_TYPE["backup discovered"], imp.EventType.LOSS)
        self.assertEqual(imp.LABEL_TO_TYPE["settlement agreement"], imp.EventType.DECISION)
        self.assertGreaterEqual(len(imp.DATA_TEAM_L3_LABELS), 60)


class Level5Tests(ImporterTestCase):
    """Levels 5-6: the status column is the trap, and the packets sit in a sibling folder."""

    def add_l5_packet(self, rows, name="Level 5 Claim Packet 1"):
        batch = self.tmp / "src" / "level_5"
        self.write_csv(batch / "ground_truth_ao" / f"{name} Ground Truth.csv", L5_HEADER, rows)
        self.make_zip(batch / "packets" / f"{name}.zip", {"01_Note.txt": NOTE})

    def imported_events(self, rows):
        self.add_l5_packet(rows)
        code, output = self.run_import()
        self.assertEqual(code, 0, output)
        return self.read_gt(case="Level 5 Claim Packet 1", batch="level_5")["events"]

    def test_the_packet_zip_is_found_in_the_sibling_packets_folder(self):
        events = self.imported_events([l5_row()])

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["summary"], "Repair estimate completed")
        self.assertEqual(events[0]["event_type"], "estimate")
        self.assertEqual(events[0]["event_date"], "2026-02-17")
        self.assertEqual(events[0]["date_basis"], "explicit")
        self.assertEqual(events[0]["evidence"][0]["artifact_id"],
                         imp.stable_artifact_id(self.case_id(), "01_Note.txt"))

    def case_id(self):
        return imp.stable_case_id("level_5", "Level 5 Claim Packet 1")

    def test_the_status_becomes_the_flag_the_scorer_measures(self):
        events = self.imported_events([
            l5_row(),
            l5_row(date="", status="conflicting"),
            l5_row(date="", status="unverified / incomplete"),
        ])

        self.assertEqual([e["flags"] for e in events], [[], ["contradiction"], ["gap"]])
        self.assertEqual([e["event_date"] for e in events], ["2026-02-17", None, None])
        self.assertEqual([e["date_precision"] for e in events], ["day", "unknown", "unknown"])

    def test_a_cross_artifact_status_sets_the_basis(self):
        events = self.imported_events([l5_row(status="confirmed (cross-artifact relative)")])
        self.assertEqual(events[0]["date_basis"], "cross_artifact")

    def test_a_confirmed_row_without_a_date_fails_the_packet(self):
        self.add_l5_packet([l5_row(date="")])
        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("confirmed event with an unreadable date", output)
        self.assertEqual(self.ground_truths(), [])

    def test_an_unknown_status_is_named(self):
        self.add_l5_packet([l5_row(status="probably")])
        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("unknown expected status 'probably'", output)

    def test_an_unmapped_level_5_label_is_named(self):
        self.add_l5_packet([l5_row(event="teleported to the moon")])
        code, output = self.run_import()

        self.assertEqual(code, 1)
        self.assertIn("unmapped ground-truth event label", output)
