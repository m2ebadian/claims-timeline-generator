# Tests for the backend parts of the UI/UX issues: background runs with progress and cancel (#39),
# case summaries (#38), duplicate and empty uploads (#40, #41), the default model (#45) and
# reviewer decisions (#49).

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import api, jobs, storage
from test_api import NOTE_TEXT, ApiTestCase, FakeClient
from timeline_pipeline.extraction.cache import ExtractionCache

client = TestClient(app=api.app)


class FakeRunTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        cache_dir = tempfile.TemporaryDirectory()
        self.addCleanup(cache_dir.cleanup)
        self.fake = FakeClient()
        for name, value in (("make_client", lambda model: self.fake),
                            ("make_cache", lambda: ExtractionCache(cache_dir.name))):
            patcher = mock.patch.object(api, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        thread = mock.patch.object(api, "RUN_IN_THREAD", False)
        thread.start()
        self.addCleanup(thread.stop)

    def case_with_note(self, extra: int = 0):
        case_id = self.new_case()
        files = [("note.txt", NOTE_TEXT.encode(), "text/plain")]
        files += [(f"more{i}.txt", f"{NOTE_TEXT} copy {i}".encode(), "text/plain") for i in range(extra)]
        self.upload(case_id, files)
        self.addCleanup(jobs.forget, case_id)
        return case_id


class BackgroundRunTests(FakeRunTestCase):
    def test_start_runs_and_reports_progress(self):
        case_id = self.case_with_note(extra=2)
        self.assertEqual(client.get(f"/cases/{case_id}/run/status").json()["state"], "idle")
        res = client.post(f"/cases/{case_id}/run/start", json={})
        self.assertEqual(res.status_code, 202, res.text)
        status = client.get(f"/cases/{case_id}/run/status").json()
        self.assertEqual((status["state"], status["done"], status["total"]), ("done", 3, 3))
        self.assertEqual(client.get(f"/cases/{case_id}/run").status_code, 200)

    def test_bad_request_fails_before_starting(self):
        case_id = self.new_case()  # no sources
        self.assertEqual(client.post(f"/cases/{case_id}/run/start", json={}).status_code, 400)
        self.assertEqual(client.get(f"/cases/{case_id}/run/status").json()["state"], "idle")

    def test_cancel_stops_before_the_next_document_and_keeps_the_old_timeline(self):
        case_id = self.case_with_note(extra=2)
        job = jobs.Job(case_id=case_id)
        job.cancel.set()  # cancelled before the first model call
        with mock.patch.object(jobs, "Job", return_value=job):
            client.post(f"/cases/{case_id}/run/start", json={})
        self.assertEqual(client.get(f"/cases/{case_id}/run/status").json()["state"], "cancelled")
        self.assertEqual(self.fake.called_for, [])
        self.assertEqual(client.get(f"/cases/{case_id}/run").status_code, 404)

    def test_cancel_with_no_run_is_refused_and_two_runs_cannot_overlap(self):
        case_id = self.case_with_note()
        self.assertEqual(client.post(f"/cases/{case_id}/run/cancel").status_code, 409)
        with mock.patch.object(api, "RUN_IN_THREAD", True), \
                mock.patch.object(api, "finish_run", side_effect=lambda *a, **k: time.sleep(0.3)):
            self.assertEqual(client.post(f"/cases/{case_id}/run/start", json={}).status_code, 202)
            self.assertEqual(client.post(f"/cases/{case_id}/run/start", json={}).status_code, 409)
            self.assertEqual(client.post(f"/cases/{case_id}/run/cancel").json()["cancel_requested"], True)
            deadline = time.time() + 3
            while client.get(f"/cases/{case_id}/run/status").json()["state"] == "running" and time.time() < deadline:
                time.sleep(0.05)
        self.assertEqual(client.get(f"/cases/{case_id}/run/status").json()["state"], "cancelled")


class SummaryTests(FakeRunTestCase):
    def test_list_reads_summaries_and_counts_events_to_review(self):
        case_id = self.case_with_note()
        (row,) = client.get("/cases").json()
        self.assertEqual((row["sources"], row["events"], row["to_review"]), (1, None, None))
        client.post(f"/cases/{case_id}/run", json={})
        (row,) = client.get("/cases").json()
        self.assertEqual(row["events"], 1)
        self.assertIsNotNone(row["to_review"])
        self.assertTrue((storage.STORAGE_DIR / case_id / "summary.json").exists())

    def test_list_does_not_read_case_json_when_the_summary_is_fresh(self):
        self.case_with_note()
        client.get("/cases")
        with mock.patch.object(storage, "load_record", side_effect=AssertionError("read case.json")):
            self.assertEqual(len(client.get("/cases").json()), 1)

    def test_a_case_saved_before_summaries_gets_one(self):
        case_id = self.case_with_note()
        (storage.STORAGE_DIR / case_id / "summary.json").unlink()
        self.assertEqual(client.get("/cases").json()[0]["case_id"], case_id)

    def test_200_cases_list_quickly(self):
        for _ in range(200):
            storage.create_case("Claim")
        client.get("/cases")
        started = time.perf_counter()
        self.assertEqual(len(client.get("/cases").json()), 200)
        self.assertLess(time.perf_counter() - started, 1.0)  # issue #38 asks for 0.5 s; slack for CI


class UploadCheckTests(FakeRunTestCase):
    def test_same_document_twice_is_added_once_with_a_warning(self):
        case_id = self.new_case()
        report = self.upload(case_id, [("dup.txt", b"same", "text/plain"), ("dup2.txt", b"same", "text/plain")])
        self.assertEqual(len(report["loaded"]), 1)
        self.assertTrue(any("same content as dup.txt" in w["message"] for w in report["warnings"]))
        report = self.upload(case_id, [("again.txt", b"same", "text/plain")])
        self.assertEqual(report["loaded"], [])
        self.assertEqual(len(storage.load_record(case_id).case.artifacts), 1)
        self.assertEqual(len(self.artifact_folders(case_id)), 1)

    def test_removed_document_can_be_uploaded_again(self):
        case_id = self.new_case()
        (loaded,) = self.upload(case_id, [("a.txt", b"text", "text/plain")])["loaded"]
        client.delete(f"/cases/{case_id}/artifacts/{loaded['artifact_id']}")
        self.assertEqual(len(self.upload(case_id, [("a.txt", b"text", "text/plain")])["loaded"]), 1)

    def test_empty_file_warns(self):
        case_id = self.new_case()
        report = self.upload(case_id, [("empty.txt", b"", "text/plain")])
        warning = [w for w in report["warnings"] if w["filename"] == "empty.txt"]
        self.assertTrue(warning and "no text was read" in warning[0]["message"])
        self.assertIsNotNone(warning[0]["artifact_id"])


class ConfigTests(ApiTestCase):
    def test_default_model(self):
        with mock.patch.object(api.config, "EXTRACTION_MODEL", "openai/gpt-6.1-sol"):
            self.assertEqual(client.get("/config").json()["default_model"], "openai/gpt-6.1-sol")
        with mock.patch.object(api.config, "EXTRACTION_MODEL", "unset"):
            self.assertIsNone(client.get("/config").json()["default_model"])


class ReviewTests(FakeRunTestCase):
    def setUp(self):
        super().setUp()
        self.case_id = self.case_with_note()
        run = client.post(f"/cases/{self.case_id}/run", json={}).json()
        self.event = run["timeline"]["events"][0]
        self.url = f"/cases/{self.case_id}/reviews/{self.event['event_id']}"

    def test_confirm_edit_reject_and_undo_keep_the_original(self):
        res = client.put(self.url, json={"decision": "confirmed", "by": "Ana"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["by"], "Ana")
        self.assertIn("at", res.json())

        res = client.put(self.url, json={"decision": "edited", "by": "Ana",
                                         "edits": {"event_date": "2026-03-04", "summary": "Re-inspected."}})
        self.assertEqual(res.status_code, 200, res.text)
        saved = client.get(f"/cases/{self.case_id}/reviews").json()[self.event["event_id"]]
        self.assertEqual(saved["edits"]["event_date"], "2026-03-04")
        # the model's event is unchanged
        original = client.get(f"/cases/{self.case_id}/run").json()["timeline"]["events"][0]
        self.assertEqual(original, self.event)

        client.put(self.url, json={"decision": "rejected", "by": "Bo", "edits": {"summary": "ignored"}})
        saved = client.get(f"/cases/{self.case_id}/reviews").json()[self.event["event_id"]]
        self.assertEqual((saved["decision"], saved["edits"]["summary"]), ("rejected", None))
        self.assertEqual(client.get("/cases").json()[0]["reviewed"], 1)

        self.assertEqual(client.delete(self.url).status_code, 204)
        self.assertEqual(client.get(f"/cases/{self.case_id}/reviews").json(), {})
        self.assertEqual(client.delete(self.url).status_code, 404)

    def test_bad_reviews_are_refused(self):
        for body in ({"decision": "confirmed", "by": "  "},
                     {"decision": "edited", "by": "Ana"},
                     {"decision": "edited", "by": "Ana", "edits": {"event_type": "party"}},
                     {"decision": "edited", "by": "Ana", "edits": {"event_date": "March 3"}}):
            self.assertEqual(client.put(self.url, json=body).status_code, 400, body)
        self.assertEqual(client.put(f"/cases/{self.case_id}/reviews/evt-nope",
                                    json={"decision": "confirmed", "by": "Ana"}).status_code, 404)

    def test_client_methods(self):
        from backend.client import ApiClient
        c = ApiClient(base_url="", session=client)
        c.save_review(self.case_id, self.event["event_id"], "rejected", "Ana", note="duplicate")
        self.assertEqual(c.reviews(self.case_id)[self.event["event_id"]]["note"], "duplicate")
        c.undo_review(self.case_id, self.event["event_id"])
        self.assertEqual(c.reviews(self.case_id), {})


class DesignCoreTests(unittest.TestCase):
    def test_the_designs_have_no_jpeg_logo_left(self):
        from frontend.designs import core

        source = Path(core.__file__).read_text(encoding="utf-8")
        for gone in ("BULLY", "EP_Ye", "PAGE_ICON", "logo_data_uri"):
            self.assertNotIn(gone, source)
        logo = core.logo_html()
        self.assertIn("<span>TL</span>", logo)
        self.assertNotIn("<img", logo)


if __name__ == "__main__":
    unittest.main()
