# SG-6 acceptance tests, one group per line of the sub-goal. They drive the real CLI entry
# point and the real Streamlit app. The model is faked and the app talks to the real backend
# in-process with temp storage, so these cost nothing and never touch storage/.

import contextlib
import inspect
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import streamlit as st
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from backend import api as backend_api
from backend import client as backend_client
from backend import storage
from frontend.seed_demo import STORE_PATH, seed
from timeline_pipeline.__main__ import main as cli_main
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import LLMResponse
from timeline_pipeline.run_case import run_case
from timeline_pipeline.run_report import BatchReport, RunReport
from timeline_pipeline.schema import SCHEMA_VERSION, Timeline, TimelineEvent, load_timeline

REPO = Path(__file__).resolve().parent.parent
FRONTEND = REPO / "frontend"
TILE_MARKER = 'class="event-summary"'  # one per rendered event card
DAY_MARKER = 'class="day-name"'

DATED_TEXT = "Inspected on March 3, 2026."
UNDATED_TEXT = "The adjuster phoned the insured."


def event(summary, event_type, date_text, event_date, precision, basis, excerpt):
    return {
        "summary": summary, "event_type": event_type, "date_text": date_text, "event_date": event_date,
        "date_precision": precision, "date_basis": basis, "excerpt": excerpt,
    }


ANSWERS = {
    "dated.txt": {"artifact_date": "2026-03-10", "events": [
        event("Vehicle inspected.", "inspection", "March 3, 2026", "2026-03-03", "day", "explicit", DATED_TEXT),
    ]},
    "undated.txt": {"artifact_date": None, "events": [
        event("Adjuster phoned insured.", "contact", None, None, "unknown", "unknown", UNDATED_TEXT),
    ]},
}


class FakeClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000
    api_key = "fake-key"

    def complete(self, messages, response_schema, schema_name):
        filename = messages[1]["content"].split("\n")[0][len("DOCUMENT: "):]
        return LLMResponse(json.dumps(ANSWERS[filename]), self.model, 100, 20, 0.01)


class Sg6TestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cases = self.root / "batch_a"
        self.case_dir = self.make_case("claim_1")
        self.out = self.root / "out"

        self.client = FakeClient()
        self.cache = ExtractionCache(self.root / "cache")
        for target in ("timeline_pipeline.run_case", "timeline_pipeline.__main__"):
            for name, value in (("OpenRouterClient", self.client), ("ExtractionCache", self.cache)):
                patcher = mock.patch(f"{target}.{name}", return_value=value)
                patcher.start()
                self.addCleanup(patcher.stop)

    def make_case(self, name):
        folder = self.cases / name
        folder.mkdir(parents=True)
        (folder / "dated.txt").write_text(DATED_TEXT, encoding="utf-8")
        (folder / "undated.txt").write_text(UNDATED_TEXT, encoding="utf-8")
        return folder

    def cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli_main([str(item) for item in argv])


class EntryPointTests(Sg6TestCase):
    def test_signature_needs_only_a_path(self):
        parameters = list(inspect.signature(run_case).parameters.values())

        self.assertEqual(parameters[0].name, "case_path")
        self.assertEqual(parameters[0].default, inspect.Parameter.empty)
        self.assertEqual(inspect.signature(run_case).return_annotation, Timeline)

    def test_returns_a_timeline(self):
        timeline = run_case(self.case_dir)

        self.assertIsInstance(timeline, Timeline)
        self.assertEqual([item.summary for item in timeline.events],
                         ["Vehicle inspected.", "Adjuster phoned insured."])

    def test_streamlit_imports_the_package_directly(self):
        source = "".join(path.read_text(encoding="utf-8") for path in FRONTEND.glob("*.py"))

        self.assertIn("from timeline_pipeline.run_case import", source)
        self.assertNotIn("fastapi", source.lower())
        self.assertNotIn("requests.", source)


class CommandLineTests(Sg6TestCase):
    def real_process(self, *argv):
        env = {key: value for key, value in os.environ.items()
               if key not in ("OPENROUTER_API_KEY", "TIMELINE_EXTRACTION_MODEL")}
        return subprocess.run(
            [sys.executable, "-m", "timeline_pipeline", *[str(item) for item in argv]],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=self.root, timeout=120, check=False,
        )

    def test_module_exposes_run_and_batch(self):
        result = self.real_process("--help")

        self.assertEqual(result.returncode, 0)
        self.assertIn("run", result.stdout)
        self.assertIn("batch", result.stdout)

    def test_real_process_without_a_key_stops_before_the_model(self):
        for command, target in (("run", self.case_dir), ("batch", self.cases)):
            with self.subTest(command=command):
                result = self.real_process(command, target, "--out", self.out)

                self.assertEqual(result.returncode, 2)
                self.assertIn("OPENROUTER_API_KEY", result.stderr)
                self.assertFalse(self.out.exists())

    def test_batch_runs_every_case_for_evaluation(self):
        self.make_case("claim_2")

        self.assertEqual(self.cli("batch", self.cases, "--out", self.out), 0)

        report = BatchReport.model_validate_json((self.out / "batch_report.json").read_text(encoding="utf-8"))
        self.assertEqual([case.case_key for case in report.cases], ["claim_1", "claim_2"])
        for case in ("claim_1", "claim_2"):
            self.assertTrue((self.out / case / "timeline.json").exists())


class OutputFileTests(Sg6TestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.cli("run", self.case_dir, "--out", self.out), 0)

    def test_timeline_json_loads_against_the_schema(self):
        self.assertEqual(len(load_timeline(self.out / "timeline.json").events), 2)

    def test_jsonl_is_the_same_events_one_per_line(self):
        lines = (self.out / "timeline.jsonl").read_text(encoding="utf-8").splitlines()

        self.assertEqual([TimelineEvent.model_validate_json(line) for line in lines],
                         load_timeline(self.out / "timeline.json").events)

    def test_run_report_has_everything_sg6_lists(self):
        report = RunReport.model_validate_json((self.out / "run_report.json").read_text(encoding="utf-8"))

        self.assertEqual(report.model, "test/model")
        self.assertTrue(report.prompt_version)
        self.assertEqual(report.schema_version, SCHEMA_VERSION)
        self.assertEqual((report.input_tokens, report.output_tokens), (200, 40))
        self.assertAlmostEqual(report.cost_usd, 0.02)
        self.assertEqual(report.files_not_processed, [])
        self.assertGreater(report.durations.total_seconds, 0)


class FrontendTestCase(Sg6TestCase):
    def setUp(self):
        super().setUp()
        # the app's ApiClient talks to the real backend in-process, with temp storage
        self.real_api_client = backend_client.ApiClient
        self.backend = backend_client.ApiClient(base_url="", session=TestClient(app=backend_api.app))
        patches = [
            mock.patch.object(storage, "STORAGE_DIR", self.root / "storage"),
            mock.patch.object(backend_client, "ApiClient", side_effect=lambda *a, **k: self.backend),
            mock.patch.object(backend_api, "make_client", return_value=self.client),
            mock.patch.object(backend_api, "make_cache", return_value=self.cache),
            # "Generate" starts a background run (#39); here it finishes before the request returns
            mock.patch.object(backend_api, "RUN_IN_THREAD", False),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        # api() is st.cache_resource, so drop any client cached by an earlier test
        st.cache_resource.clear()
        self.addCleanup(st.cache_resource.clear)

    def app(self, **state):
        at = AppTest.from_file(str(FRONTEND / "frontend.py"), default_timeout=60)
        for key, value in state.items():
            at.session_state[key] = value
        at.run()
        self.assertFalse(at.exception)
        return at

    def open_saved(self):
        self.cli("run", self.case_dir, "--out", self.out)
        at = self.app()
        at.text_input(key="real_path").input(str(self.out))
        at.button(key="real_open_saved").click().run()
        self.assertFalse(at.exception)
        return at

    def tiles(self, at):
        return [item.value for item in at.html if TILE_MARKER in item.value]

    def day_headings(self, at):
        return [item.value for item in at.html if DAY_MARKER in item.value]

    def store(self):
        return storage.list_records()


class FrontendRealRunTests(FrontendTestCase):
    def test_saved_cli_run_renders_every_event(self):
        self.assertEqual(len(self.tiles(self.open_saved())), 2)

    def test_undated_event_is_labelled_and_placed_last(self):
        headings = self.day_headings(self.open_saved())

        self.assertEqual(len(headings), 2)
        self.assertIn("March 3, 2026", headings[0])
        self.assertIn("Undated", headings[1])

    def test_tile_shows_the_file_name_and_not_the_artifact_id(self):
        tiles = self.tiles(self.open_saved())

        self.assertIn("<b>dated.txt</b>", tiles[0])
        # the id may be in a link address (the document page), but never in the text a reviewer sees
        shown = [re.sub(r'href="[^"]*"', "", tile) for tile in tiles]
        self.assertFalse(any("art-" in tile for tile in shown))

    def test_header_shows_real_counts_and_status(self):
        at = self.open_saved()
        header = next(item.value for item in at.html if 'class="stats"' in item.value)

        self.assertIn('class="page-title">out<', header)  # saved runs are named after their folder
        self.assertRegex(header, r"Sources</div><div class=\"stat-value\">2<")
        self.assertRegex(header, r"Events</div><div class=\"stat-value\">2<")
        self.assertIn("Complete", header)
        self.assertIn("Viewing the saved run", "".join(item.value for item in at.html))

    def test_search_matches_summaries_and_file_names(self):
        at = self.open_saved()
        case_id = self.store()[0].case.case_id

        at.text_input(key=f"search-{case_id}").input("phoned").run()
        self.assertEqual(len(self.tiles(at)), 1)
        self.assertIn("Adjuster phoned insured.", self.tiles(at)[0])

        at.text_input(key=f"search-{case_id}").input("undated.txt").run()
        self.assertEqual(len(self.tiles(at)), 1)
        self.assertTrue(any("Showing <b>1</b> of 2 events" in item.value for item in at.html))

        at.text_input(key=f"search-{case_id}").input("no such words").run()
        self.assertEqual(self.tiles(at), [])
        self.assertTrue(any("No events match" in item.value for item in at.info))

    def test_reset_clears_every_filter(self):
        at = self.open_saved()
        case_id = self.store()[0].case.case_id
        at.text_input(key=f"search-{case_id}").input("phoned").run()
        at.slider(key=f"conf-filter-{case_id}").set_value(1.0).run()
        self.assertEqual(self.tiles(at), [])

        at.button(key=f"reset-{case_id}").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 2)
        self.assertEqual(at.text_input(key=f"search-{case_id}").value, "")

    def test_back_button_returns_to_the_case_list(self):
        at = self.open_saved()
        at.button(key="back-home").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["view"], "home")
        self.assertTrue(any("Claim cases" in item.value for item in at.html))

    def test_source_filter_narrows_the_timeline(self):
        at = self.open_saved()
        next(box for box in at.selectbox if box.label == "Source").select_index(1).run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 1)

    def test_flag_filter_lists_the_run_flags_and_filters(self):
        at = self.open_saved()
        box = next(box for box in at.selectbox if box.label == "Flag")
        self.assertEqual(box.options[0], "All")
        self.assertIn("Unverified", box.options)  # every pipeline event starts unverified
        box.set_value("unverified").run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 2)
        next(box for box in at.selectbox if box.label == "Flag").set_value("All").run()
        self.assertEqual(len(self.tiles(at)), 2)

    def test_unticking_a_source_hides_its_events(self):
        at = self.open_saved()
        record = self.store()[0]
        artifact_id = record.case.artifacts[0].artifact_id
        at.checkbox(key=f"include-{artifact_id}").uncheck().run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 1)
        self.assertEqual(self.store()[0].excluded, [artifact_id])  # saved in the backend

    def test_json_view_matches_the_schema(self):
        at = self.open_saved()
        at.segmented_control[0].set_value("JSON").run()

        self.assertFalse(at.exception)
        events = json.loads(at.json[0].value)
        self.assertEqual([TimelineEvent.model_validate(item) for item in events],
                         load_timeline(self.out / "timeline.json").events)

    def test_process_button_calls_the_pipeline_and_renders(self):
        at = self.app()
        at.text_input(key="process_path").input(str(self.case_dir))
        at.button(key="real_process").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 2)

    def test_processing_a_case_twice_keeps_one_entry(self):
        for _ in range(2):
            at = self.app()
            at.text_input(key="process_path").input(str(self.case_dir))
            at.button(key="real_process").click().run()

        self.assertEqual(len(self.store()), 1)

    def test_partial_run_is_shown_to_the_reviewer(self):
        (self.case_dir / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 not a real photo")

        at = self.open_saved()

        self.assertTrue(any(item.label.startswith("⚠ This run is partial") for item in at.expander))
        header = next(item.value for item in at.html if 'class="stats"' in item.value)
        self.assertIn("Partial", header)

    def test_bad_path_is_an_error_message_not_a_crash(self):
        at = self.app()
        at.text_input(key="real_path").input(str(self.root / "missing"))
        at.button(key="real_open_saved").click().run()

        self.assertFalse(at.exception)
        self.assertTrue(at.error)

    def test_empty_path_is_an_error_message(self):
        at = self.app()
        at.button(key="real_process").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(at.error[0].value, "Enter the path of a case folder or .zip first.")


    def test_unverified_tag_is_hidden_when_the_run_was_not_verified(self):
        at = self.open_saved()
        self.assertFalse(any('>Unverified<' in tile for tile in self.tiles(at)))
        self.assertTrue(any("wasn't verified" in item.value for item in at.caption))

    def test_needs_review_toggle_filters(self):
        at = self.open_saved()
        case_id = self.store()[0].case.case_id
        at.toggle(key=f"review-filter-{case_id}").set_value(True).run()
        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 1)  # only the undated event needs a review
        at.button(key=f"reset-{case_id}").click().run()
        self.assertEqual(len(self.tiles(at)), 2)

    def test_case_page_has_tabs_and_the_home_logo(self):
        at = self.open_saved()
        self.assertEqual([t.label for t in at.tabs], ["Timeline", "Evidence", "Picture", "Ask a question",
                                                     "Generate", "Data"])
        logos = [item.value for item in at.html if re.search(r'class="[^"]*\blogo\b', item.value)]
        self.assertTrue(any('href="?nav=home"' in logo and 'data:image/png;base64,' in logo
                            for logo in logos))

    def test_delete_needs_a_confirmation(self):
        at = self.open_saved()
        at.button(key="back-home").click().run()
        case_id = self.store()[0].case.case_id
        self.assertTrue(at.button(key=f"delete-{case_id}").disabled)
        at.checkbox(key=f"sure-{case_id}").check().run()
        at.button(key=f"delete-{case_id}").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(self.store(), [])

    def test_exclude_all_and_include_all(self):
        at = self.open_saved()
        at.button(key="src-none").click().run()
        self.assertEqual(self.tiles(at), [])
        self.assertEqual(len(self.store()[0].excluded), 2)
        at.button(key="src-all").click().run()
        self.assertEqual(len(self.tiles(at)), 2)


class FrontendMockStillWorksTests(FrontendTestCase):
    def test_committed_mock_timelines_render_unchanged(self):
        store = json.loads(STORE_PATH.read_text(encoding="utf-8"))["timelines"]
        case_ids = seed(self.backend)

        for timeline, case_id in zip(store, case_ids):
            with self.subTest(timeline=timeline["title"]):
                at = self.app(view="case", timeline_id=case_id)
                included = {s["name"] for s in timeline["sources"] if s.get("included", True)}
                expected = sum(event.get("source") in included for event in timeline["events"])
                self.assertEqual(len(self.tiles(at)), expected)

    def test_seeding_twice_keeps_one_copy(self):
        seed(self.backend)
        seed(self.backend)
        self.assertEqual(len(self.store()), 2)


class FrontendBackendTests(FrontendTestCase):
    def uploaded_case(self):
        case_id = self.backend.create_case("Uploaded claim")
        self.backend.upload(case_id, [("dated.txt", DATED_TEXT.encode()), ("undated.txt", UNDATED_TEXT.encode())])
        return case_id

    def test_home_lists_backend_cases(self):
        self.backend.create_case("Claim from the API")
        at = self.app()
        self.assertTrue(any("Claim from the API" in item.value for item in at.html))

    def test_generate_button_runs_the_pipeline_through_the_backend(self):
        case_id = self.uploaded_case()
        at = self.app(view="case", timeline_id=case_id)
        self.assertEqual(self.tiles(at), [])

        at.button(key=f"run-{case_id}").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.tiles(at)), 2)
        self.assertEqual(len(self.backend.get_run(case_id)["timeline"]["events"]), 2)

    def test_unticking_after_a_run_says_the_timeline_is_stale(self):
        case_id = self.uploaded_case()
        self.backend.run(case_id)
        at = self.app(view="case", timeline_id=case_id)
        first = self.backend.get_case(case_id)["case"]["artifacts"][0]["artifact_id"]

        at.checkbox(key=f"include-{first}").uncheck().run()

        self.assertTrue(any("sources changed since this run" in item.value for item in at.info))

    def test_removing_a_source_deletes_it_in_the_backend(self):
        case_id = self.uploaded_case()
        at = self.app(view="case", timeline_id=case_id)
        first = self.backend.get_case(case_id)["case"]["artifacts"][0]["artifact_id"]

        at.button(key=f"del-src-{first}").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(len(self.backend.get_case(case_id)["case"]["artifacts"]), 1)

    def test_evidence_highlights_the_excerpt_in_the_source(self):
        case_id = self.uploaded_case()
        self.backend.run(case_id)
        at = self.app(view="case", timeline_id=case_id)
        self.assertTrue(any(f'<mark class="evidence-mark">{DATED_TEXT}</mark>' in item.value
                            for item in at.html))

    def test_failed_run_shows_why_and_what_to_do(self):
        # a model error doesn't fail the request: the backend saves a run with no extracted documents
        case_id = self.uploaded_case()
        failing = mock.Mock(model="test/model", temperature=0.0, max_tokens=1000, api_key="fake-key")
        failing.complete.side_effect = backend_api.ExtractionError("OpenRouter HTTP 401: bad key")
        at = self.app(view="case", timeline_id=case_id)

        with mock.patch.object(backend_api, "make_client", return_value=failing):
            at.button(key=f"run-{case_id}").click().run()

        self.assertFalse(at.exception)
        message = at.error[0].value
        self.assertIn("The last run failed", message)
        self.assertIn("OpenRouter HTTP 401: bad key (dated.txt, undated.txt)", message)
        self.assertIn("generate the timeline again", message)
        header = next(item.value for item in at.html if 'class="stats"' in item.value)
        self.assertIn("Failed", header)

    def test_rejected_run_request_is_an_actionable_error(self):
        case_id = self.uploaded_case()
        at = self.app(view="case", timeline_id=case_id)

        refused = backend_api.ExtractionError("OPENROUTER_API_KEY is not set")
        with mock.patch.object(backend_api, "make_client", side_effect=refused):
            at.button(key=f"run-{case_id}").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(at.error[0].value, "Couldn't generate the timeline: OPENROUTER_API_KEY is not set")
        self.assertIsNone(self.backend.get_run(case_id))

    def test_confidence_filter_hides_events(self):
        case_id = self.uploaded_case()
        self.backend.run(case_id)
        at = self.app(view="case", timeline_id=case_id)
        at.slider(key=f"conf-filter-{case_id}").set_value(1.0).run()
        self.assertEqual(self.tiles(at), [])

    def test_backend_down_is_a_message_not_a_crash(self):
        self.backend = self.real_api_client(base_url="http://127.0.0.1:9")
        at = self.app()
        self.assertIn("Can't reach the backend", at.error[0].value)


class FrontendIssueFixTests(FrontendTestCase):
    """UI/UX issues #37-#49 of 2026-12-03, through the real backend."""

    uploaded_case = FrontendBackendTests.uploaded_case

    def run_case_with_events(self):
        case_id = self.uploaded_case()
        self.backend.run(case_id)
        return case_id

    def test_review_needs_a_name_then_confirm_and_reject_are_saved(self):
        case_id = self.run_case_with_events()
        at = self.app(view="case", timeline_id=case_id)
        ok_buttons = [b for b in at.button if b.key and b.key.startswith("rv-ok-")]
        self.assertTrue(ok_buttons and all(b.disabled for b in ok_buttons))  # no reviewer name yet

        at.text_input(key="reviewer-name").input("Ana").run()
        first = next(b for b in at.button if b.key and b.key.startswith("rv-ok-"))
        first.click().run()
        self.assertFalse(at.exception)
        (decision,) = self.backend.reviews(case_id).values()
        self.assertEqual((decision["decision"], decision["by"]), ("confirmed", "Ana"))
        self.assertTrue(any("Confirmed by Ana" in tile for tile in self.tiles(at)))

        reject = next(b for b in at.button if b.key and b.key.startswith("rv-no-"))
        reject.click().run()
        self.assertEqual(len(self.tiles(at)), 1)  # a rejected event is hidden by default
        at.selectbox(key=f"decision-filter-{case_id}").set_value("Rejected").run()
        self.assertEqual(len(self.tiles(at)), 1)
        self.assertTrue(any("Rejected by Ana" in tile for tile in self.tiles(at)))

    def test_legend_explains_every_tag_without_a_mouse(self):
        at = self.app(view="case", timeline_id=self.run_case_with_events())
        legend = next(e for e in at.expander if e.label == "What the tags mean")
        text = " ".join(h.value for h in legend.get("html"))
        for word in ("Inspection", "Contradiction", "Low confidence", "Rejected"):
            self.assertIn(word, text)
        self.assertFalse(any("📄" in tile for tile in self.tiles(at)))  # text label, not an icon

    def test_generate_tab_shows_documents_and_an_estimate_and_hides_the_model(self):
        case_id = self.uploaded_case()
        at = self.app(view="case", timeline_id=case_id)
        self.assertTrue(any("2 documents" in m.value for m in at.markdown))
        self.assertTrue(any("Estimated cost" in c.value for c in at.caption))
        self.assertTrue(any(e.label.startswith("Advanced") for e in at.expander))

    def test_data_tab_offers_csv_and_a_printable_page(self):
        at = self.app(view="case", timeline_id=self.run_case_with_events())
        labels = [d.proto.label for d in at.get("download_button")]
        for label in ("JSON", "JSONL", "CSV", "Markdown", "Printable page", "Decisions"):
            self.assertIn(label, labels)

    def test_empty_file_is_flagged_on_its_source_card(self):
        case_id = self.backend.create_case("Claim")
        self.backend.upload(case_id, [("empty.txt", b"")])
        at = self.app(view="case", timeline_id=case_id)
        self.assertTrue(any("no text was read" in c.value for c in at.sidebar.caption))

    def test_developer_tool_is_hidden_when_the_app_has_a_password(self):
        with mock.patch.dict(os.environ, {"UI_DEV_TOOLS": "0"}):
            at = self.app()
        self.assertFalse(any("from this computer" in e.label for e in at.expander))
        with mock.patch.dict(os.environ, {"UI_DEV_TOOLS": "1"}):
            at = self.app()
        self.assertTrue(any("from this computer" in e.label for e in at.expander))

    def test_running_job_shows_progress_and_can_be_cancelled(self):
        from backend import jobs
        case_id = self.uploaded_case()
        job = jobs.Job(case_id=case_id, done=1, total=2, current="undated.txt", stage="extracting")
        jobs._jobs[case_id] = job
        self.addCleanup(jobs.forget, case_id)
        at = self.app(view="case", timeline_id=case_id)
        self.assertFalse(at.exception)
        (bar,) = at.get("progress")
        self.assertIn("Reading document 2 of 2: undated.txt", bar.proto.text)
        self.assertTrue(at.button(key=f"run-{case_id}").disabled)  # one run at a time
        at.button(key=f"cancel-{case_id}").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(job.cancel.is_set())

        job.state = "cancelled"  # the run stops at the next document
        at.run()
        self.assertTrue(any("cancelled" in i.value for i in at.info))

    def test_document_names_link_to_the_document_page(self):
        case_id = self.run_case_with_events()
        at = self.app(view="case", timeline_id=case_id)
        links = [h.value for h in at.html if 'class="doc-link"' in h.value]
        self.assertTrue(any("event-summary" in h for h in links))  # Timeline cards
        self.assertTrue(any("pic-quote" in h for h in links))  # Picture cards
        dated = next(a for a in self.backend.get_case(case_id)["case"]["artifacts"] if a["filename"] == "dated.txt")
        self.assertTrue(any(f"doc={dated['artifact_id']}" in h for h in links))

        page = AppTest.from_file(str(FRONTEND / "frontend.py"), default_timeout=60)
        page.query_params["case"] = case_id
        page.query_params["doc"] = dated["artifact_id"]
        page.query_params["hl"] = f"0-{len(DATED_TEXT)}"
        page.run()
        self.assertFalse(page.exception)
        self.assertTrue(any(f'<mark class="evidence-mark" id="first-passage">{DATED_TEXT}</mark>' in h.value
                            for h in page.html))
        self.assertTrue(any("dated.txt" in h.value and "page-title" in h.value for h in page.html))

    def test_home_shows_the_review_count_from_the_summary(self):
        case_id = self.run_case_with_events()
        at = self.app()
        card = next(h.value for h in at.html if 'class="card-meta"' in h.value)
        self.assertIn("2 events", card)
        self.assertIn("to review", card)
        self.assertTrue(case_id)


class FreshInstallTests(unittest.TestCase):
    def test_ui_dependencies_are_declared(self):
        project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
        names = " ".join(project["project"]["dependencies"]).lower()

        self.assertIn("streamlit", names)
        self.assertIn("pillow", names)
        self.assertIn("requests", names)  # the UI's backend client


if __name__ == "__main__":
    unittest.main()
