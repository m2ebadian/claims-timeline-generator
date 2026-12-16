# Tests for the single-case command. Every model call goes to a fake client.

import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from timeline_pipeline.assembly.report import AssemblyReport
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMResponse
from timeline_pipeline.ingest.report import IngestionReport
from timeline_pipeline.run_case import OUTPUT_FILES, main
from timeline_pipeline.schema import Case, Flag, load_timeline, stable_artifact_id, stable_case_id

NOTE_TEXT = "Inspected on March 3, 2026."
SECRET = "sk-or-very-secret-key"


def good_answer(excerpt=NOTE_TEXT):
    return json.dumps({
        "artifact_date": "2026-03-10",
        "events": [{
            "summary": "Vehicle inspected.",
            "event_type": "inspection",
            "date_text": "March 3, 2026",
            "event_date": "2026-03-03",
            "date_precision": "day",
            "date_basis": "explicit",
            "excerpt": excerpt,
        }],
    })


class FakeClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000
    api_key = SECRET

    def __init__(self, answers=None, fail_with=None):
        self.answers = answers or {}
        self.fail_with = fail_with or {}
        self.called_for = []

    def complete(self, messages, response_schema, schema_name):
        filename = messages[1]["content"].split("\n")[0][len("DOCUMENT: "):]
        self.called_for.append(filename)

        if filename in self.fail_with:
            raise ExtractionError(self.fail_with[filename])

        return LLMResponse(content=self.answers.get(filename, good_answer()), model=self.model)


class RunCaseTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.case_dir = self.root / "claim"
        self.case_dir.mkdir()
        self.out = self.root / "output"
        self.cache = ExtractionCache(self.root / "cache")
        self.client = FakeClient()
        self.write_doc("note.txt", NOTE_TEXT)

    def write_doc(self, name, content):
        path = self.case_dir / name
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)

    def base_args(self):
        return [str(self.case_dir), "--batch-key", "batch", "--case-key", "claim_1", "--out", str(self.out)]

    def run_main(self, extra=(), args=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        argv = (args if args is not None else self.base_args()) + list(extra)

        with mock.patch("timeline_pipeline.run_case.OpenRouterClient", return_value=self.client) as client_class:
            with mock.patch("timeline_pipeline.run_case.ExtractionCache", return_value=self.cache):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = main(argv)

        self.client_class = client_class
        self.stdout = stdout.getvalue()
        self.stderr = stderr.getvalue()
        return code

    def read_json(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def saved_files(self):
        return sorted(path.name for path in self.out.iterdir()) if self.out.exists() else []


class SavedOutputTests(RunCaseTestCase):
    def test_complete_path_saves_every_file(self):
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.saved_files(), sorted(OUTPUT_FILES))
        self.assertIn("All documents were processed", self.stdout)
        self.assertIn("does not mean the timeline is correct", self.stdout)

    def test_case_json_has_text_and_pages(self):
        self.run_main()
        case = Case.model_validate_json((self.out / "case.json").read_text(encoding="utf-8"))

        self.assertEqual(case.artifacts[0].text, NOTE_TEXT)
        self.assertEqual(case.artifacts[0].pages[0].char_end, len(NOTE_TEXT))

    def test_reports_load_back(self):
        self.run_main()
        IngestionReport.model_validate_json((self.out / "ingestion_report.json").read_text(encoding="utf-8"))
        report = AssemblyReport.model_validate_json((self.out / "assembly_report.json").read_text(encoding="utf-8"))
        timeline = load_timeline(self.out / "timeline.json")

        self.assertEqual(len(timeline.events), 1)
        self.assertEqual(report.event_links[0].event_id, timeline.events[0].event_id)
        self.assertEqual(timeline.model, "test/model")

    def test_extraction_json_has_report_and_extractions(self):
        self.run_main()
        payload = self.read_json("extraction.json")
        artifact_id = stable_artifact_id(stable_case_id("batch", "claim_1"), "note.txt")

        self.assertEqual(payload["report"]["results"][0]["status"], "extracted")
        self.assertEqual(payload["extractions"][artifact_id]["events"][0]["summary"], "Vehicle inspected.")

    def test_counts_are_printed(self):
        self.client.answers["note.txt"] = good_answer("Not in the document.")
        self.write_doc("second.txt", "Nothing dated here.")
        self.client.answers["second.txt"] = json.dumps({"artifact_date": None, "events": [{
            "summary": "A thing happened.",
            "event_type": "other",
            "date_text": None,
            "event_date": None,
            "date_precision": "unknown",
            "date_basis": "unknown",
            "excerpt": "Nothing dated here.",
        }]})
        self.run_main()

        self.assertIn("ingestion failures: 0", self.stdout)
        self.assertIn("extraction failures: 0", self.stdout)
        self.assertIn("extraction skips: 0", self.stdout)
        self.assertIn("final events: 2", self.stdout)
        self.assertIn("ungrounded events: 1", self.stdout)
        self.assertIn("unresolved dates: 1", self.stdout)

    def test_model_option_reaches_the_client(self):
        self.run_main(["--model", "some/model"])
        self.client_class.assert_called_once_with(model="some/model")

    def test_second_run_uses_the_cache(self):
        self.run_main()
        self.client.called_for.clear()

        self.run_main(["--overwrite"])

        self.assertEqual(self.client.called_for, [])
        self.assertEqual(self.read_json("extraction.json")["report"]["results"][0]["status"], "cached")


class DeterministicIdTests(RunCaseTestCase):
    def test_ids_come_from_the_keys(self):
        self.run_main()
        case = Case.model_validate_json((self.out / "case.json").read_text(encoding="utf-8"))
        case_id = stable_case_id("batch", "claim_1")

        self.assertEqual(case.case_id, case_id)
        self.assertEqual(case.artifacts[0].artifact_id, stable_artifact_id(case_id, "note.txt"))

    def test_rerun_gives_the_same_ids_and_events(self):
        self.run_main()
        first = load_timeline(self.out / "timeline.json")

        self.run_main(["--overwrite"])
        second = load_timeline(self.out / "timeline.json")

        self.assertEqual(first.case_id, second.case_id)
        self.assertEqual(first.events, second.events)

    def test_zip_gives_the_same_ids_as_the_folder(self):
        self.run_main()
        folder_case = (self.out / "case.json").read_text(encoding="utf-8")

        zip_path = self.root / "claim.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.write(self.case_dir / "note.txt", "wrapper/note.txt")

        args = [str(zip_path), "--batch-key", "batch", "--case-key", "claim_1", "--out", str(self.root / "zip_out")]
        self.assertEqual(self.run_main(["--strip-folder", "wrapper"], args=args), 0)

        zip_case = (self.root / "zip_out" / "case.json").read_text(encoding="utf-8")
        self.assertEqual(Case.model_validate_json(zip_case), Case.model_validate_json(folder_case))

    def test_both_keys_are_required(self):
        with self.assertRaises(SystemExit) as raised:
            self.run_main(args=[str(self.case_dir), "--batch-key", "batch", "--out", str(self.out)])

        self.assertEqual(raised.exception.code, 2)


class ExclusionTests(RunCaseTestCase):
    def test_excluded_file_is_not_read_or_sent(self):
        self.write_doc("README.txt", "Packet rules.")

        self.assertEqual(self.run_main(["--exclude", "README.txt"]), 0)

        case = Case.model_validate_json((self.out / "case.json").read_text(encoding="utf-8"))
        self.assertEqual([artifact.filename for artifact in case.artifacts], ["note.txt"])
        self.assertEqual(self.client.called_for, ["note.txt"])

    def test_exclude_that_matches_nothing_stops_before_the_model(self):
        self.write_doc("README.txt", "Packet rules.")

        self.assertEqual(self.run_main(["--exclude", "READNE.txt"]), 2)

        self.assertIn("READNE.txt", self.stderr)
        self.assertEqual(self.client.called_for, [])
        self.client_class.assert_not_called()
        self.assertEqual(self.saved_files(), [])


class FailureTests(RunCaseTestCase):
    def test_ingestion_failure_is_partial_and_saved(self):
        self.write_doc("data.xyz", "unsupported")

        self.assertEqual(self.run_main(), 1)

        self.assertIn("PARTIAL OUTPUT", self.stdout)
        self.assertIn("ingestion failures: 1", self.stdout)
        self.assertIn("data.xyz", self.stdout)
        self.assertNotIn("All documents were processed", self.stdout)
        self.assertEqual(self.read_json("ingestion_report.json")["failed"][0]["filename"], "data.xyz")
        self.assertEqual(self.saved_files(), sorted(OUTPUT_FILES))

    def test_extraction_failure_is_partial_and_saved(self):
        self.write_doc("bad.txt", "Something.")
        self.client.fail_with["bad.txt"] = "the model fell over"

        self.assertEqual(self.run_main(), 1)

        self.assertIn("extraction failures: 1", self.stdout)
        self.assertIn("the model fell over", self.stdout)
        self.assertEqual(self.read_json("assembly_report.json")["artifact_issues"][0]["status"], "failed")

    def test_image_is_skipped_and_partial(self):
        self.write_doc("photo.jpg", b"\xff\xd8\xff\xe0 not a real photo")

        self.assertEqual(self.run_main(), 1)

        self.assertIn("extraction skips: 1", self.stdout)
        self.assertIn("PARTIAL OUTPUT", self.stdout)
        self.assertNotIn("photo.jpg", self.client.called_for)
        self.assertEqual(self.read_json("assembly_report.json")["artifact_issues"][0]["status"], "skipped")

    def test_csv_without_header_setting_is_partial(self):
        self.write_doc("log.csv", "Date,Note\n2026-03-03,Inspected\n")
        self.assertEqual(self.run_main(), 1)
        self.assertIn("1 ingestion warning", self.stdout)
        self.assertNotIn("1 ingestion warnings", self.stdout)

    def test_csv_with_header_option_is_not_partial(self):
        self.write_doc("log.csv", "Date,Note\n2026-03-03,Inspected\n")

        self.assertEqual(self.run_main(["--has-header"]), 0)

        case = Case.model_validate_json((self.out / "case.json").read_text(encoding="utf-8"))
        self.assertIn("Date: 2026-03-03", case.artifacts[0].text)

    def test_every_document_failing_is_still_not_success(self):
        self.client.fail_with["note.txt"] = "no"

        self.assertEqual(self.run_main(), 1)

        self.assertIn("final events: 0", self.stdout)
        self.assertNotIn("All documents were processed", self.stdout)


class InputValidationTests(RunCaseTestCase):
    def assert_stopped_before_the_model(self, code):
        self.assertEqual(code, 2)
        self.assertEqual(self.client.called_for, [])
        self.client_class.assert_not_called()
        self.assertEqual(self.saved_files(), [])

    def test_missing_case_folder(self):
        args = [str(self.root / "nope"), "--batch-key", "b", "--case-key", "c", "--out", str(self.out)]
        self.assert_stopped_before_the_model(self.run_main(args=args))

    def test_empty_case_folder(self):
        (self.case_dir / "note.txt").unlink()
        self.assert_stopped_before_the_model(self.run_main())
        self.assertIn("no documents", self.stderr)

    def test_strip_folder_on_a_folder(self):
        self.assert_stopped_before_the_model(self.run_main(["--strip-folder", "x"]))

    def test_bad_zip(self):
        zip_path = self.root / "bad.zip"
        zip_path.write_bytes(b"not a zip")
        args = [str(zip_path), "--batch-key", "b", "--case-key", "c", "--out", str(self.out)]

        self.assert_stopped_before_the_model(self.run_main(args=args))

    def test_output_inside_the_case_folder_is_rejected(self):
        self.out = self.case_dir / "output"
        self.assert_stopped_before_the_model(self.run_main())

    def test_output_path_that_is_a_file(self):
        self.out.write_text("a file", encoding="utf-8")

        self.assertEqual(self.run_main(), 2)

        self.assertEqual(self.client.called_for, [])
        self.assertEqual(self.out.read_text(encoding="utf-8"), "a file")


class OverwriteTests(RunCaseTestCase):
    def test_existing_file_stops_before_ingestion_and_the_model(self):
        self.out.mkdir()
        (self.out / "extraction.json").write_text("keep me", encoding="utf-8")

        with mock.patch("timeline_pipeline.run_case.ingest_case") as ingest:
            code = self.run_main()

        self.assertEqual(code, 2)
        ingest.assert_not_called()
        self.client_class.assert_not_called()
        self.assertEqual(self.saved_files(), ["extraction.json"])
        self.assertEqual((self.out / "extraction.json").read_text(encoding="utf-8"), "keep me")

    def test_second_run_is_refused_without_overwrite(self):
        self.run_main()
        (self.out / "timeline.json").write_text("keep me", encoding="utf-8")

        self.assertEqual(self.run_main(), 2)

        self.assertEqual((self.out / "timeline.json").read_text(encoding="utf-8"), "keep me")

    def test_overwrite_replaces_files(self):
        self.run_main()
        (self.out / "timeline.json").write_text("old", encoding="utf-8")

        self.assertEqual(self.run_main(["--overwrite"]), 0)

        load_timeline(self.out / "timeline.json")

    def test_file_that_appears_during_the_run_is_not_replaced(self):
        original = self.client.complete

        def create_file_then_answer(*args):
            self.out.mkdir()
            (self.out / "timeline.json").write_text("appeared", encoding="utf-8")
            return original(*args)

        self.client.complete = create_file_then_answer

        self.assertEqual(self.run_main(), 3)
        self.assertIn("already ran", self.stderr)
        self.assertEqual((self.out / "timeline.json").read_text(encoding="utf-8"), "appeared")
        self.assertEqual(self.saved_files(), ["timeline.json"])


class SaveFailureTests(RunCaseTestCase):
    def run_with_failing_save(self, message="disk full"):
        with mock.patch("timeline_pipeline.run_case.write_outputs", side_effect=OSError(message)):
            return self.run_main()

    def test_save_failure_says_processing_already_happened(self):
        code = self.run_with_failing_save()

        self.assertEqual(code, 3)
        self.assertEqual(self.client.called_for, ["note.txt"])
        self.assertIn("disk full", self.stderr)
        self.assertIn("processing already happened", self.stderr)
        self.assertIn("API charges may have occurred", self.stderr)
        self.assertIn("may be missing or incomplete", self.stderr)
        self.assertNotIn("nothing", self.stderr.lower())

    def test_save_failure_is_not_reported_as_a_finished_run(self):
        self.run_with_failing_save()

        self.assertNotIn("All documents were processed", self.stdout)
        self.assertNotIn("PARTIAL OUTPUT", self.stdout)

    def test_real_failure_partway_through_writing(self):
        original = Path.write_text

        def fail_on_timeline(path, *args, **kwargs):
            if path.name == "timeline.json":
                raise OSError("disk full")
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, "write_text", fail_on_timeline):
            code = self.run_main()

        self.assertEqual(code, 3)
        self.assertIn("may be missing or incomplete", self.stderr)
        self.assertTrue((self.out / "case.json").exists())
        self.assertFalse((self.out / "timeline.json").exists())

    def test_key_in_a_save_error_is_redacted(self):
        self.run_with_failing_save(f"bad path {SECRET}")

        self.assertNotIn(SECRET, self.stderr)

    def test_stopping_before_the_model_is_still_code_2(self):
        self.out.mkdir()
        (self.out / "timeline.json").write_text("keep me", encoding="utf-8")

        self.assertEqual(self.run_main(), 2)
        self.assertEqual(self.client.called_for, [])
        self.assertNotIn("charges", self.stderr)


class SecretTests(RunCaseTestCase):
    def test_key_in_an_error_is_never_saved_or_printed(self):
        self.client.fail_with["note.txt"] = f"HTTP 401: bad key {SECRET}"

        self.run_main()

        self.assertNotIn(SECRET, self.stdout)
        self.assertNotIn(SECRET, self.stderr)
        self.assertIn("[redacted]", self.read_json("extraction.json")["report"]["results"][0]["error"])
        for name in OUTPUT_FILES:
            self.assertNotIn(SECRET, (self.out / name).read_text(encoding="utf-8"))

    def test_missing_key_stops_with_nothing_saved(self):
        with mock.patch(
            "timeline_pipeline.run_case.OpenRouterClient",
            side_effect=ExtractionError("OPENROUTER_API_KEY is not set"),
        ):
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                code = main(self.base_args())

        self.assertEqual(code, 2)
        self.assertIn("OPENROUTER_API_KEY", stderr.getvalue())
        self.assertEqual(self.saved_files(), [])


class FlagCountTests(RunCaseTestCase):
    def test_saved_timeline_marks_ungrounded(self):
        self.client.answers["note.txt"] = good_answer("Not in the document.")
        self.run_main()
        event = load_timeline(self.out / "timeline.json").events[0]

        self.assertIn(Flag.UNGROUNDED, event.flags)
        self.assertIn(Flag.UNVERIFIED, event.flags)


if __name__ == "__main__":
    unittest.main()
