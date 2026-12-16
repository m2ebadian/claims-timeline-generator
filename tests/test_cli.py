# Tests for the importable run_case(), the run report, timeline.jsonl and the
# `python -m timeline_pipeline` commands. Every model call goes to a fake client.

import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from timeline_pipeline.__main__ import find_cases, main
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMResponse, OpenRouterClient
from timeline_pipeline.run_case import OutputSaveError, process_case, run_case
from timeline_pipeline.run_report import BatchReport, RunReport
from timeline_pipeline.schema import SCHEMA_VERSION, Flag, Timeline, TimelineEvent, load_timeline, stable_case_id

NOTE_TEXT = "Inspected on March 3, 2026."
SECRET = "sk-or-very-secret-key"
GOOD = json.dumps({
    "artifact_date": "2026-03-10",
    "events": [{
        "summary": "Vehicle inspected.",
        "event_type": "inspection",
        "date_text": "March 3, 2026",
        "event_date": "2026-03-03",
        "date_precision": "day",
        "date_basis": "explicit",
        "excerpt": NOTE_TEXT,
    }],
})


class FakeClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000
    api_key = SECRET

    def __init__(self, answers=None, cost=0.01):
        self.answers = list(answers or [])
        self.cost = cost
        self.calls = 0

    def complete(self, messages, response_schema, schema_name):
        self.calls += 1
        content = self.answers.pop(0) if self.answers else GOOD
        return LLMResponse(content=content, model=self.model, input_tokens=100, output_tokens=20, cost_usd=self.cost)


class CliTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cases = self.root / "Packet A"
        self.cases.mkdir()
        self.out = self.root / "output"
        self.cache = ExtractionCache(self.root / "cache")
        self.client = FakeClient()

    def make_case(self, name="claim", files=None):
        folder = self.cases / name
        folder.mkdir()
        for filename, content in (files or {"note.txt": NOTE_TEXT}).items():
            (folder / filename).write_text(content, encoding="utf-8")
        return folder

    def run_cli(self, *argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch("timeline_pipeline.run_case.OpenRouterClient", return_value=self.client), \
                mock.patch("timeline_pipeline.__main__.OpenRouterClient", return_value=self.client), \
                mock.patch("timeline_pipeline.run_case.ExtractionCache", return_value=self.cache), \
                mock.patch("timeline_pipeline.__main__.ExtractionCache", return_value=self.cache), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main([str(item) for item in argv])
        self.stdout, self.stderr = stdout.getvalue(), stderr.getvalue()
        return code

    def run_report(self, folder):
        return RunReport.model_validate_json((folder / "run_report.json").read_text(encoding="utf-8"))


class ImportableRunCaseTests(CliTestCase):
    def options(self):
        return {"client": self.client, "cache": self.cache}

    def test_returns_a_timeline_from_just_a_path(self):
        timeline = run_case(self.make_case(), **self.options())

        self.assertIsInstance(timeline, Timeline)
        self.assertEqual(len(timeline.events), 1)

    def test_default_ids_are_stable_and_come_from_the_name(self):
        timeline = run_case(self.make_case(), **self.options())
        self.assertEqual(timeline.case_id, stable_case_id("local", "claim"))

    def test_folder_and_zip_default_to_the_same_id(self):
        folder = self.make_case()
        zip_path = self.root / "claim.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.write(folder / "note.txt", "note.txt")

        self.assertEqual(run_case(folder, **self.options()).case_id, run_case(zip_path, **self.options()).case_id)

    def test_nothing_is_saved_without_out_dir(self):
        folder = self.make_case()
        run_case(folder, **self.options())

        self.assertEqual([path.name for path in folder.iterdir()], ["note.txt"])
        self.assertFalse(self.out.exists())

    def test_process_case_returns_the_case_for_the_evidence_view(self):
        run = process_case(self.make_case(), **self.options())
        self.assertEqual(run.case.artifacts[0].text, NOTE_TEXT)

    def test_bad_input_raises_and_never_calls_the_model(self):
        with self.assertRaises(OSError):
            run_case(self.root / "missing", **self.options())
        self.assertEqual(self.client.calls, 0)

    def test_save_failure_raises_output_save_error(self):
        folder = self.make_case()
        with mock.patch("timeline_pipeline.run_case.write_outputs", side_effect=OSError("disk full")):
            with self.assertRaises(OutputSaveError):
                run_case(folder, out_dir=self.out, **self.options())


class JsonlTests(CliTestCase):
    def test_one_valid_event_per_line(self):
        self.make_case(files={"a.txt": NOTE_TEXT, "b.txt": "Paid on April 1, 2026."})
        self.client.answers = [GOOD, json.dumps({"artifact_date": None, "events": [{
            "summary": "Payment issued.", "event_type": "payment", "date_text": "April 1, 2026",
            "event_date": "2026-04-01", "date_precision": "day", "date_basis": "explicit",
            "excerpt": "Paid on April 1, 2026.",
        }]})]

        self.run_cli("run", self.cases / "claim", "--out", self.out)

        lines = (self.out / "timeline.jsonl").read_text(encoding="utf-8").splitlines()
        events = [TimelineEvent.model_validate_json(line) for line in lines]
        self.assertEqual(events, load_timeline(self.out / "timeline.json").events)
        self.assertEqual(len(events), 2)

    def test_timeline_without_events_gives_an_empty_file(self):
        self.make_case()
        self.client.answers = [json.dumps({"artifact_date": None, "events": []})]

        self.run_cli("run", self.cases / "claim", "--out", self.out)

        self.assertEqual((self.out / "timeline.jsonl").read_bytes(), b"")


class RunReportTests(CliTestCase):
    def test_required_fields(self):
        self.make_case()
        self.run_cli("run", self.cases / "claim", "--out", self.out)
        report = self.run_report(self.out)

        self.assertEqual(report.model, "test/model")
        self.assertTrue(report.prompt_version.startswith("extract_"))
        self.assertEqual(report.schema_version, SCHEMA_VERSION)
        self.assertEqual((report.input_tokens, report.output_tokens), (100, 20))
        self.assertAlmostEqual(report.cost_usd, 0.01)
        self.assertGreaterEqual(report.durations.total_seconds, report.durations.extraction_seconds)
        self.assertEqual(report.status, "complete")

    def test_cached_rerun_costs_nothing(self):
        self.make_case()
        self.run_cli("run", self.cases / "claim", "--out", self.out)
        self.run_cli("run", self.cases / "claim", "--out", self.out, "--overwrite")
        report = self.run_report(self.out)

        self.assertEqual(report.documents_cached, 1)
        self.assertEqual((report.llm_calls, report.input_tokens, report.output_tokens), (0, 0, 0))
        self.assertEqual(report.cost_usd, 0.0)

    def test_validation_retry_is_counted(self):
        self.make_case()
        self.client.answers = ["not json", GOOD]
        self.run_cli("run", self.cases / "claim", "--out", self.out)
        report = self.run_report(self.out)

        self.assertEqual((report.llm_calls, report.input_tokens), (2, 200))
        self.assertAlmostEqual(report.cost_usd, 0.02)

    def test_unknown_price_is_null_not_zero(self):
        self.make_case()
        self.client.cost = None
        self.run_cli("run", self.cases / "claim", "--out", self.out)

        self.assertIsNone(self.run_report(self.out).cost_usd)

    def test_skipped_and_unsupported_files_are_listed(self):
        folder = self.make_case()
        (folder / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 not a real photo")
        (folder / "data.xyz").write_text("unsupported", encoding="utf-8")

        self.assertEqual(self.run_cli("run", folder, "--out", self.out), 1)

        report = self.run_report(self.out)
        self.assertEqual(report.status, "partial")
        found = {(item.filename, item.stage, item.status) for item in report.files_not_processed}
        self.assertEqual(found, {("data.xyz", "ingestion", "failed"), ("photo.jpg", "extraction", "skipped")})
        self.assertEqual(next(i for i in report.files_not_processed if i.filename == "photo.jpg").source_key,
                         "photo.jpg")

    def test_ground_truth_is_left_out_without_making_the_run_partial(self):
        folder = self.make_case(files={"note.txt": NOTE_TEXT, "ground_truth.json": "{}"})

        self.assertEqual(self.run_cli("run", folder, "--out", self.out), 0)

        self.assertEqual(self.client.calls, 1)
        self.assertEqual(self.run_report(self.out).documents_loaded, 1)

    def test_secret_never_reaches_the_report(self):
        folder = self.make_case()
        with mock.patch.object(self.client, "complete", side_effect=ExtractionError(f"bad key {SECRET}")):
            self.run_cli("run", folder, "--out", self.out)

        self.assertNotIn(SECRET, (self.out / "run_report.json").read_text(encoding="utf-8"))
        self.assertNotIn(SECRET, self.stdout)


class RunCommandTests(CliTestCase):
    def test_default_output_folder(self):
        folder = self.make_case()
        with mock.patch("timeline_pipeline.run_case.DEFAULT_OUTPUT_ROOT", self.out):
            self.assertEqual(self.run_cli("run", folder), 0)

        self.assertTrue((self.out / "local" / "claim" / "timeline.json").exists())

    def test_missing_case_is_code_2(self):
        self.assertEqual(self.run_cli("run", self.root / "nope", "--out", self.out), 2)


class BatchCommandTests(CliTestCase):
    def batch_report(self):
        return BatchReport.model_validate_json((self.out / "batch_report.json").read_text(encoding="utf-8"))

    def test_every_case_is_saved_under_its_own_name(self):
        self.make_case("one")
        self.make_case("two", files={"other.txt": "Inspected on March 4, 2026."})

        self.assertEqual(self.run_cli("batch", self.cases, "--out", self.out), 0)

        report = self.batch_report()
        self.assertEqual([case.case_key for case in report.cases], ["one", "two"])
        self.assertEqual(report.complete, 2)
        self.assertEqual(report.input_tokens, 200)
        self.assertTrue((self.out / "two" / "timeline.jsonl").exists())

    def test_run_id_keeps_two_runs_of_one_batch_apart(self):
        self.make_case("one")
        output_root = self.root / "runs_output"

        with mock.patch("timeline_pipeline.__main__.DEFAULT_OUTPUT_ROOT", output_root):
            self.assertEqual(self.run_cli("batch", self.cases, "--run-id", "haiku.v3"), 0)
            self.assertEqual(self.run_cli("batch", self.cases, "--run-id", "sonnet.v3"), 0)

        for run_id in ("haiku.v3", "sonnet.v3"):
            self.assertTrue((output_root / "Packet A" / run_id / "one" / "timeline.json").exists())

    def test_unsafe_run_id_stops_before_any_model_call(self):
        self.make_case("one")
        for run_id in ("../escape", "a/b", "..", ""):
            self.assertEqual(self.run_cli("batch", self.cases, "--run-id", run_id), 2, run_id)
        self.assertEqual(self.client.calls, 0)

    def test_run_id_and_out_cannot_be_combined(self):
        self.make_case("one")
        self.assertEqual(self.run_cli("batch", self.cases, "--run-id", "x", "--out", self.out), 2)

    def test_default_batch_key_is_the_folder_name(self):
        self.make_case("one")
        self.run_cli("batch", self.cases, "--out", self.out)

        self.assertEqual(self.batch_report().cases[0].case_id, stable_case_id("Packet A", "one"))

    def test_a_failing_case_does_not_stop_the_others(self):
        self.make_case("broken", files={"only.xyz": "unsupported"})
        self.make_case("works")

        self.assertEqual(self.run_cli("batch", self.cases, "--out", self.out), 1)

        statuses = {case.case_key: case.status for case in self.batch_report().cases}
        self.assertEqual(statuses, {"broken": "failed", "works": "complete"})

    def test_unexpected_error_is_recorded_and_redacted(self):
        self.make_case("one")
        with mock.patch("timeline_pipeline.__main__.process_case", side_effect=RuntimeError(f"boom {SECRET}")):
            self.assertEqual(self.run_cli("batch", self.cases, "--out", self.out), 1)

        case = self.batch_report().cases[0]
        self.assertEqual(case.status, "failed")
        self.assertIn("boom", case.reasons[0])
        self.assertNotIn(SECRET, case.reasons[0])

    def test_one_unknown_price_makes_the_total_unknown(self):
        self.make_case("one")
        self.client.cost = None
        self.run_cli("batch", self.cases, "--out", self.out)

        self.assertIsNone(self.batch_report().cost_usd)

    def test_exclude_applies_only_where_the_file_exists(self):
        self.make_case("one", files={"note.txt": NOTE_TEXT, "README.txt": "Packet rules."})
        self.make_case("two")

        self.assertEqual(self.run_cli("batch", self.cases, "--out", self.out, "--exclude", "README.txt"), 0)

        self.assertEqual(self.client.calls, 1)  # same text in both cases, so the second comes from the cache

    def test_exclude_that_matches_no_case_stops_before_the_model(self):
        self.make_case("one")

        self.assertEqual(self.run_cli("batch", self.cases, "--out", self.out, "--exclude", "READNE.txt"), 2)
        self.assertEqual(self.client.calls, 0)

    def test_existing_report_stops_before_the_model(self):
        self.make_case("one")
        self.run_cli("batch", self.cases, "--out", self.out)
        self.client.calls = 0

        self.assertEqual(self.run_cli("batch", self.cases, "--out", self.out), 2)
        self.assertEqual(self.client.calls, 0)

    def test_output_inside_the_cases_folder_is_rejected(self):
        self.make_case("one")
        self.assertEqual(self.run_cli("batch", self.cases, "--out", self.cases / "output"), 2)

    def test_missing_key_stops_before_any_case(self):
        self.make_case("one")
        with mock.patch("timeline_pipeline.__main__.OpenRouterClient", side_effect=ExtractionError("no key")):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["batch", str(self.cases), "--out", str(self.out)]), 2)

        self.assertFalse(self.out.exists())


class FindCasesTests(CliTestCase):
    def test_folders_and_zips_but_not_loose_or_hidden_entries(self):
        self.make_case("folder")
        (self.cases / "packet.zip").write_bytes(b"")
        (self.cases / "notes.txt").write_text("x", encoding="utf-8")
        (self.cases / "__MACOSX").mkdir()
        (self.cases / ".git").mkdir()

        self.assertEqual([path.name for path in find_cases(self.cases)], ["folder", "packet.zip"])

    def test_folder_and_zip_with_the_same_name_is_refused(self):
        self.make_case("same")
        (self.cases / "same.zip").write_bytes(b"")

        with self.assertRaises(ValueError):
            find_cases(self.cases)


class CostParsingTests(unittest.TestCase):
    def complete_with(self, usage):
        body = {"choices": [{"message": {"content": "{}"}}], "usage": usage}
        self.sent = None

        def opener(request, timeout):
            self.sent = json.loads(request.data)
            return json.dumps(body).encode("utf-8")

        return OpenRouterClient(api_key="k", model="m", opener=opener).complete([], {}, "s")

    def test_cost_is_read_and_requested(self):
        response = self.complete_with({"prompt_tokens": 1, "completion_tokens": 2, "cost": 0.0042})

        self.assertEqual(response.cost_usd, 0.0042)
        self.assertEqual(self.sent["usage"], {"include": True})

    def test_missing_cost_is_none(self):
        self.assertIsNone(self.complete_with({"prompt_tokens": 1}).cost_usd)


class FlagTests(CliTestCase):
    def test_flags_survive_into_jsonl(self):
        self.make_case()
        self.client.answers = [GOOD.replace(NOTE_TEXT, "Not in the document.")]
        self.run_cli("run", self.cases / "claim", "--out", self.out)

        line = (self.out / "timeline.jsonl").read_text(encoding="utf-8").strip()
        self.assertIn(Flag.UNGROUNDED, TimelineEvent.model_validate_json(line).flags)


if __name__ == "__main__":
    unittest.main()
