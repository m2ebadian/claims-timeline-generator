# Tests for timeline_pipeline/ingest/cases.py: folders, links and zips

import os
import stat
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from timeline_pipeline.ingest import CaseInputError, ingest_case
from timeline_pipeline.ingest import cases
from timeline_pipeline.schema import stable_artifact_id, stable_case_id

REPO = Path(__file__).resolve().parents[1]
AUTO_1 = REPO / "reference/test_data/level_1/Auto Claim 1"

# a small case with subfolders, used for the folder vs zip tests
FILES = {
    "01_note.txt": b"Loss date: 2026-03-01",
    "insured/notes.txt": b"from the insured",
    "adjuster/notes.txt": b"from the adjuster",
    "adjuster/log.csv": b"Date,Note\n2026-03-02,Called insured\n",
    "photos/scene.jpg": b"\xff\xd8\xff\xe0",
}


def write_files(folder: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def write_zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.case_dir = self.tmp / "case"
        self.case_dir.mkdir()


class ReportPathTests(TempDirTestCase):
    def test_failures_show_the_full_path(self):
        bad = "café".encode("latin-1")
        write_files(self.case_dir, {"insured/notes.txt": bad, "adjuster/notes.txt": bad})

        _, report = ingest_case(self.case_dir, "level_1", "Case A")
        self.assertEqual([f.filename for f in report.failed], ["notes.txt", "notes.txt"])
        self.assertEqual(sorted(f.source_key for f in report.failed), ["adjuster/notes.txt", "insured/notes.txt"])

    def test_loaded_and_coverage_show_the_full_path(self):
        write_files(self.case_dir, {"photos/scene.jpg": b"\xff\xd8\xff\xe0", "letters/a.txt": b"hi"})

        _, report = ingest_case(self.case_dir)
        self.assertEqual(sorted(f.source_key for f in report.loaded), ["letters/a.txt", "photos/scene.jpg"])
        self.assertEqual([g.source_key for g in report.incomplete_coverage], ["photos/scene.jpg"])

    def test_loader_warnings_show_the_full_path(self):
        write_files(self.case_dir, {"logs/log.csv": b"Date\n2026-03-01,extra\n"})

        _, report = ingest_case(self.case_dir, has_header=True)
        self.assertEqual([w.source_key for w in report.warnings], ["logs/log.csv"])


class ExcludeTests(TempDirTestCase):
    def test_excluded_files_are_reported_not_loaded(self):
        write_files(self.case_dir, {"note.txt": b"hi", "README_Level_1_Explicit.txt": b"packet rules"})

        case, report = ingest_case(self.case_dir, exclude={"README_Level_1_Explicit.txt"})
        self.assertEqual([a.source_key for a in case.artifacts], ["note.txt"])
        self.assertEqual([(w.source_key, w.message) for w in report.warnings],
                         [("README_Level_1_Explicit.txt", "excluded, not claim evidence")])

    def test_only_exact_paths_are_excluded(self):
        write_files(self.case_dir, {"README_Level_1_Explicit.txt": b"rules", "letters/README.txt": b"a real letter"})

        case, _ = ingest_case(self.case_dir, exclude={"README_Level_1_Explicit.txt"})
        self.assertEqual([a.source_key for a in case.artifacts], ["letters/README.txt"])

    def test_works_for_zips_too(self):
        archive = write_zip(self.tmp / "case.zip", {"note.txt": b"hi", "README.txt": b"rules"})
        case, _ = ingest_case(archive, exclude={"README.txt"})
        self.assertEqual([a.source_key for a in case.artifacts], ["note.txt"])


class LinkTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.outside = self.tmp / "outside"
        write_files(self.outside, {"secret.txt": b"not part of the case"})
        write_files(self.case_dir, {"note.txt": b"hi"})

    def symlink(self, target: Path, link: Path, is_dir=False):
        try:
            os.symlink(target, link, target_is_directory=is_dir)
        except OSError:
            self.skipTest("this machine doesn't allow creating symlinks")

    def assert_only_note_loaded(self, link_key):
        case, report = ingest_case(self.case_dir)
        self.assertEqual([a.source_key for a in case.artifacts], ["note.txt"])
        self.assertEqual([w.source_key for w in report.warnings], [link_key])
        self.assertIn("link, skipped", report.warnings[0].message)
        for a in case.artifacts:
            self.assertNotIn("not part of the case", a.text)

    def test_file_symlink_skipped(self):
        self.symlink(self.outside / "secret.txt", self.case_dir / "secret.txt")
        self.assert_only_note_loaded("secret.txt")

    def test_folder_symlink_skipped(self):
        self.symlink(self.outside, self.case_dir / "more", is_dir=True)
        self.assert_only_note_loaded("more")

    @unittest.skipUnless(sys.platform == "win32", "junctions are a Windows thing")
    def test_junction_skipped(self):
        import _winapi
        _winapi.CreateJunction(str(self.outside), str(self.case_dir / "more"))
        self.assert_only_note_loaded("more")


class ZipTests(TempDirTestCase):
    def zip_of(self, files, name="case.zip"):
        return write_zip(self.tmp / name, files)

    def test_folder_and_zip_give_the_same_case(self):
        write_files(self.case_dir, FILES)
        archive = self.zip_of(FILES)

        from_folder, folder_report = ingest_case(self.case_dir, "level_2", "Packet 1", has_header=True)
        from_zip, zip_report = ingest_case(archive, "level_2", "Packet 1", has_header=True)

        self.assertEqual(from_folder, from_zip)
        self.assertEqual(folder_report, zip_report)
        self.assertEqual(len(from_zip.artifacts), 5)

        case_id = stable_case_id("level_2", "Packet 1")
        by_key = {a.source_key: a for a in from_zip.artifacts}
        self.assertEqual(by_key["adjuster/notes.txt"].artifact_id, stable_artifact_id(case_id, "adjuster/notes.txt"))
        self.assertEqual(by_key["insured/notes.txt"].text, "from the insured")

    def test_real_ao_case_as_folder_and_zip(self):
        files = {p.name: p.read_bytes() for p in AUTO_1.iterdir() if p.is_file()}
        from_folder, _ = ingest_case(AUTO_1, "level_1", "Auto Claim 1", has_header=True)
        from_zip, _ = ingest_case(self.zip_of(files), "level_1", "Auto Claim 1", has_header=True)
        self.assertEqual(from_folder, from_zip)

    def test_zip_without_keys_gets_random_ids(self):
        archive = self.zip_of(FILES)
        a, _ = ingest_case(archive)
        b, _ = ingest_case(archive)
        self.assertNotEqual(a.case_id, b.case_id)
        self.assertEqual(sorted(x.source_key for x in a.artifacts), sorted(x.source_key for x in b.artifacts))

    def test_directory_entries_are_ignored(self):
        archive = self.tmp / "dirs.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("letters/", b"")
            zf.writestr("letters/a.txt", b"hi")
        case, report = ingest_case(archive)
        self.assertEqual([a.source_key for a in case.artifacts], ["letters/a.txt"])
        self.assertEqual(report.warnings, [])

    def test_unsafe_paths_rejected(self):
        for name in ["../evil.txt", "/abs/evil.txt", "a/../../evil.txt", "C:/evil.txt", "a//evil.txt"]:
            with self.subTest(name):
                archive = self.zip_of({"ok.txt": b"ok", name: b"evil"}, name="unsafe.zip")
                with self.assertRaises(CaseInputError):
                    ingest_case(archive)
                self.assertFalse((self.tmp / "evil.txt").exists())

    def test_duplicate_entries_rejected(self):
        for names in [["a.txt", "a.txt"], ["Report.txt", "report.txt"], ["dir/A.txt", "DIR/a.txt"]]:
            with self.subTest(names):
                archive = self.tmp / "dupes.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    for name in names:
                        zf.writestr(name, b"x")
                with self.assertRaises(CaseInputError) as ctx:
                    ingest_case(archive)
                self.assertIn("more than one entry", str(ctx.exception))

    def test_trailing_dot_cant_overwrite_a_file(self):
        # on Windows "note.txt." is saved as "note.txt" and would replace it
        archive = self.zip_of({"note.txt": b"first", "note.txt.": b"second"})
        with self.assertRaises(CaseInputError):
            ingest_case(archive)

    def test_windows_unsafe_names_rejected(self):
        names = ["note.txt ", "folder./a.txt", "CON.txt", "docs/aux", "lpt1.log",
                 "con.tents.txt", "a/b:c.txt", "bad|name.txt", "tab\tname.txt"]
        for name in names:
            with self.subTest(name):
                archive = self.zip_of({"ok.txt": b"ok", name: b"x"}, name="unsafe.zip")
                with self.assertRaises(CaseInputError):
                    ingest_case(archive)

    def test_names_that_only_look_reserved_are_fine(self):
        archive = self.zip_of({"console.txt": b"a", "CONTRACT.txt": b"b", "comments/com10.txt": b"c"})
        case, _ = ingest_case(archive)
        self.assertEqual(len(case.artifacts), 3)

    def test_folders_count_toward_the_entry_limit(self):
        archive = self.tmp / "folders.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("a/", b"")
            zf.writestr("b/", b"")
            zf.writestr("a/x.txt", b"x")

        with mock.patch.object(cases, "MAX_ZIP_ENTRIES", 2):
            with self.assertRaises(CaseInputError):
                ingest_case(archive)

    def test_unsupported_compression(self):
        archive = self.zip_of({"a.txt": b"hello"})
        data = bytearray(archive.read_bytes())
        # change the compression method to one zipfile doesn't know (99)
        struct.pack_into("<H", data, 8, 99)
        central = data.find(b"PK\x01\x02")
        struct.pack_into("<H", data, central + 10, 99)
        archive.write_bytes(bytes(data))

        with self.assertRaises(CaseInputError):
            ingest_case(archive)

    def test_too_many_entries(self):
        with mock.patch.object(cases, "MAX_ZIP_ENTRIES", 2):
            with self.assertRaises(CaseInputError):
                ingest_case(self.zip_of({"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"}))

    def test_file_too_big(self):
        with mock.patch.object(cases, "MAX_ZIP_FILE_BYTES", 10):
            with self.assertRaises(CaseInputError):
                ingest_case(self.zip_of({"big.txt": b"x" * 11}))

    def test_zip_too_big_unzipped(self):
        with mock.patch.object(cases, "MAX_ZIP_TOTAL_BYTES", 15):
            with self.assertRaises(CaseInputError):
                ingest_case(self.zip_of({"a.txt": b"x" * 10, "b.txt": b"x" * 10}))

    def test_zip_that_lies_about_its_size(self):
        archive = self.zip_of({"a.txt": b"x" * 1000})
        data = bytearray(archive.read_bytes())
        # claim the file is 10 bytes in the local header and the central directory
        struct.pack_into("<I", data, 22, 10)
        central = data.find(b"PK\x01\x02")
        struct.pack_into("<I", data, central + 24, 10)
        archive.write_bytes(bytes(data))

        with self.assertRaises(CaseInputError):
            ingest_case(archive)

    def test_not_a_zip(self):
        fake = self.tmp / "fake.zip"
        fake.write_bytes(b"this isn't a zip")
        with self.assertRaises(CaseInputError):
            ingest_case(fake)

    def test_link_entry_skipped(self):
        archive = self.tmp / "link.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("note.txt", b"hi")
            link = zipfile.ZipInfo("secret.txt")
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(link, "/etc/passwd")

        case, report = ingest_case(archive)
        self.assertEqual([a.source_key for a in case.artifacts], ["note.txt"])
        self.assertEqual([(w.source_key, w.message) for w in report.warnings],
                         [("secret.txt", "link, skipped (links can point outside the case)")])

    def test_password_protected_entry_skipped(self):
        # python's zipfile can't write encrypted entries, so check the entry list directly
        note = zipfile.ZipInfo("note.txt")
        locked = zipfile.ZipInfo("locked.txt")
        locked.flag_bits |= 0x1

        fake_zip = mock.Mock()
        fake_zip.infolist.return_value = [note, locked]

        entries, excluded = cases.zip_entries(fake_zip, None)
        self.assertEqual([key for _, key in entries], ["note.txt"])
        self.assertEqual(excluded, [("locked.txt", "password protected, skipped")])

    def test_system_files_in_zip_skipped(self):
        archive = self.zip_of({"note.txt": b"hi", "__MACOSX/._note.txt": b"junk", ".DS_Store": b"junk"})
        case, report = ingest_case(archive)
        self.assertEqual([a.source_key for a in case.artifacts], ["note.txt"])
        self.assertEqual(sorted(w.source_key for w in report.warnings), [".DS_Store", "__MACOSX/._note.txt"])

    def test_wrapper_folder_kept_unless_asked(self):
        archive = self.zip_of({"Packet 1/a.txt": b"hi", "Packet 1/docs/b.txt": b"there"})

        kept, _ = ingest_case(archive)
        stripped, _ = ingest_case(archive, strip_folder="Packet 1")

        self.assertEqual(sorted(a.source_key for a in kept.artifacts), ["Packet 1/a.txt", "Packet 1/docs/b.txt"])
        self.assertEqual(sorted(a.source_key for a in stripped.artifacts), ["a.txt", "docs/b.txt"])

    def test_stripped_zip_matches_the_inner_folder(self):
        write_files(self.case_dir, FILES)
        archive = self.zip_of({f"Packet 1/{name}": data for name, data in FILES.items()})

        from_folder, _ = ingest_case(self.case_dir, "level_2", "Packet 1", has_header=True)
        from_zip, _ = ingest_case(archive, "level_2", "Packet 1", has_header=True, strip_folder="Packet 1")
        self.assertEqual(from_folder, from_zip)

    def test_entry_outside_the_wrapper_rejected(self):
        archive = self.zip_of({"Packet 1/a.txt": b"hi", "stray.txt": b"x"})
        with self.assertRaises(CaseInputError):
            ingest_case(archive, strip_folder="Packet 1")

    def test_strip_folder_only_for_zips(self):
        with self.assertRaises(ValueError):
            ingest_case(self.case_dir, strip_folder="Packet 1")


if __name__ == "__main__":
    unittest.main()
