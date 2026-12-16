# Tests for backend/api.py and backend/storage.py

import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import UploadFile
from fastapi.testclient import TestClient

from backend import api, storage
from backend.client import ApiClient, ApiError
from backend.models import MAX_TITLE_CHARS, CaseRecord
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMResponse
from timeline_pipeline.ingest import IngestionReport, ingest_files
from timeline_pipeline.ingest import ocr
from timeline_pipeline.schema import Artifact, Case, PageRange, Timeline

client = TestClient(app=api.app)


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(storage, "STORAGE_DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def new_case(self):
        res = client.post("/cases")
        self.assertEqual(res.status_code, 201)
        return res.json()["case_id"]

    def post_files(self, case_id, files):
        return client.post(f"/cases/{case_id}/artifacts", files=[("files", f) for f in files])

    def upload(self, case_id, files):
        res = self.post_files(case_id, files)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def artifact_folders(self, case_id):
        folder = storage.STORAGE_DIR / case_id / "artifacts"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


class UploadTests(ApiTestCase):
    def test_health(self):
        self.assertEqual(client.get("/health").json(), {"status": "ok"})

    def test_same_filename_twice(self):
        case_id = self.new_case()
        report = self.upload(case_id, [
            ("notes.txt", b"first version", "text/plain"),
            ("notes.txt", b"second version", "text/plain"),
        ])
        ids = [f["artifact_id"] for f in report["loaded"]]
        self.assertEqual(len(set(ids)), 2)
        for artifact_id, data in zip(ids, [b"first version", b"second version"]):
            path = storage.artifact_dir(case_id, artifact_id) / "original"
            self.assertEqual(path.read_bytes(), data)

    def test_reload_keeps_ids_text_and_offsets(self):
        case_id = self.new_case()
        text = "Loss date: 2026-03-01\r\nTowed same day.\r\n"
        report = self.upload(case_id, [("note.txt", text.encode("utf-8"), "text/plain")])

        (artifact,) = storage.load_record(case_id).case.artifacts
        self.assertEqual(artifact.artifact_id, report["loaded"][0]["artifact_id"])
        self.assertEqual(artifact.text, text)
        self.assertEqual((artifact.pages[0].char_start, artifact.pages[0].char_end), (0, len(text)))

        details = client.get(f"/cases/{case_id}").json()
        self.assertEqual(details["case"]["artifacts"][0]["artifact_id"], artifact.artifact_id)
        self.assertEqual(details["case"]["artifacts"][0]["text"], text)
        self.assertEqual(len(details["reports"]), 1)

    def test_provenance_is_saved(self):
        case_id = self.new_case()
        self.upload(case_id, [("note.txt", b"hello", "text/plain")])
        record = storage.load_record(case_id)
        self.assertEqual(record.schema_version, 1)
        self.assertEqual(record.uploads[0].sha256, hashlib.sha256(b"hello").hexdigest())
        self.assertEqual(record.uploads[0].size_bytes, 5)
        self.assertEqual(record.case.artifacts[0].loader, "txt-v1")

    def test_failures_are_saved_with_an_id(self):
        case_id = self.new_case()
        report = self.upload(case_id, [
            ("good.txt", b"hello", "text/plain"),
            ("photo.heic", b"ftypheic", "image/heic"),
            ("bad.txt", "café".encode("latin-1"), "text/plain"),
        ])
        self.assertEqual([f["filename"] for f in report["loaded"]], ["good.txt"])
        self.assertEqual([f["filename"] for f in report["failed"]], ["photo.heic", "bad.txt"])
        for failed in report["failed"]:
            self.assertTrue((storage.artifact_dir(case_id, failed["artifact_id"]) / "original").exists())
        record = storage.load_record(case_id)
        self.assertEqual(len(record.case.artifacts), 1)
        self.assertEqual(len(record.uploads), 3)  # failed ones are kept so they can be retried

    def test_second_upload_adds_to_case(self):
        case_id = self.new_case()
        self.upload(case_id, [("a.txt", b"a", "text/plain")])
        self.upload(case_id, [("b.txt", b"b", "text/plain")])
        details = client.get(f"/cases/{case_id}").json()
        self.assertEqual([a["filename"] for a in details["case"]["artifacts"]], ["a.txt", "b.txt"])
        self.assertEqual(len(details["reports"]), 2)

    def test_weird_filenames_are_kept_but_not_used_on_disk(self):
        case_id = self.new_case()
        names = ["../../evil.txt", "CON.txt", "a:b.txt"]
        report = self.upload(case_id, [(n, n.encode(), "text/plain") for n in names])  # different bytes: not duplicates
        self.assertEqual([f["filename"] for f in report["loaded"]], names)
        for f in report["loaded"]:
            folder = storage.artifact_dir(case_id, f["artifact_id"])
            self.assertEqual([p.name for p in folder.iterdir()], ["original"])
        self.assertFalse((storage.STORAGE_DIR.parent / "evil.txt").exists())

    def test_unknown_case(self):
        self.assertEqual(client.get("/cases/case-" + "0" * 32).status_code, 404)
        self.assertEqual(client.get("/cases/not-a-case-id").status_code, 404)
        self.assertEqual(self.post_files("not-a-case-id", [("a.txt", b"a")]).status_code, 404)


def make_zip(entries: dict[str, bytes]) -> bytes:
    import zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buffer.getvalue()


class ZipUploadTests(ApiTestCase):
    def test_zip_becomes_one_source_per_document(self):
        case_id = self.new_case()
        data = make_zip({"letters/a.txt": b"Inspection on 2026-06-20.", "notes/a.txt": b"Paid.",
                         "log.csv": b"Date,Note\n2026-06-20,Paid\n"})
        res = client.post(f"/cases/{case_id}/artifacts", files=[("files", ("claim.zip", data, "application/zip"))],
                          data={"has_header": "true"})
        self.assertEqual(res.status_code, 200, res.text)
        report = res.json()
        self.assertEqual(len(report["loaded"]), 3)
        self.assertFalse(any("Header setting" in w["message"] for w in report["warnings"]))
        record = storage.load_record(case_id)
        self.assertEqual(sorted(a.source_key for a in record.case.artifacts), ["letters/a.txt", "log.csv", "notes/a.txt"])
        self.assertEqual(sorted(u.filename for u in record.uploads), ["letters/a.txt", "log.csv", "notes/a.txt"])
        self.assertEqual({a.filename for a in record.case.artifacts}, {"a.txt", "log.csv"})
        self.assertEqual(len(self.artifact_folders(case_id)), 3)
        # each document can be removed on its own
        first = record.case.artifacts[0].artifact_id
        self.assertEqual(client.delete(f"/cases/{case_id}/artifacts/{first}").status_code, 200)
        self.assertEqual(len(storage.load_record(case_id).case.artifacts), 2)

    def test_unsafe_zip_is_refused_and_nothing_is_kept(self):
        case_id = self.new_case()
        self.upload(case_id, [("keep.txt", b"kept", "text/plain")])
        data = make_zip({"ok.txt": b"fine", "../escape.txt": b"bad"})
        res = self.post_files(case_id, [("claim.zip", data, "application/zip")])
        self.assertEqual(res.status_code, 400, res.text)
        self.assertEqual(len(self.artifact_folders(case_id)), 1)
        self.assertEqual(len(storage.load_record(case_id).case.artifacts), 1)

    def test_junk_inside_a_zip_is_skipped_with_a_warning(self):
        case_id = self.new_case()
        data = make_zip({"a.txt": b"hello", "__MACOSX/._a.txt": b"junk", "Thumbs.db": b"junk"})
        report = self.upload(case_id, [("claim.zip", data, "application/zip")])
        self.assertEqual(len(report["loaded"]), 1)
        self.assertEqual(len(report["warnings"]), 2)
        self.assertTrue(all(w["source_key"].startswith("claim.zip/") for w in report["warnings"]))

    def test_broken_or_empty_zip_is_a_clear_error(self):
        case_id = self.new_case()
        res = self.post_files(case_id, [("claim.zip", b"not a zip", "application/zip")])
        self.assertEqual(res.status_code, 400)
        res = self.post_files(case_id, [("empty.zip", make_zip({}), "application/zip")])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.artifact_folders(case_id), [])

    def test_broken_zip_error_names_the_uploaded_file(self):
        case_id = self.new_case()
        res = self.post_files(case_id, [("pkt.zip", b"not a zip", "application/zip")])

        self.assertEqual(res.status_code, 400)
        self.assertIn("pkt.zip", res.json()["detail"])
        self.assertNotIn("upload.zip", res.json()["detail"])
        self.assertEqual(self.artifact_folders(case_id), [])


class LimitTests(ApiTestCase):
    def test_file_too_large(self):
        case_id = self.new_case()
        with mock.patch.object(storage, "MAX_FILE_BYTES", 10):
            res = self.post_files(case_id, [("small.txt", b"ok"), ("big.txt", b"x" * 11)])
        self.assertEqual(res.status_code, 413)
        self.assertIn("big.txt", res.json()["detail"])
        self.assertEqual(self.artifact_folders(case_id), [])  # small.txt got cleaned up too

    def test_too_many_files(self):
        case_id = self.new_case()
        with mock.patch.object(storage, "MAX_FILES", 1):
            res = self.post_files(case_id, [("a.txt", b"a"), ("b.txt", b"b")])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.artifact_folders(case_id), [])


class FailureTests(ApiTestCase):
    def test_disk_error_on_second_file(self):
        case_id = self.new_case()
        before = storage.load_record(case_id)
        real_save = storage.save_upload
        calls = []

        def flaky_save(*args):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
            return real_save(*args)

        with mock.patch.object(storage, "save_upload", side_effect=flaky_save):
            res = self.post_files(case_id, [("a.txt", b"a"), ("b.txt", b"b")])
        self.assertEqual(res.status_code, 500)
        self.assertEqual(self.artifact_folders(case_id), [])
        self.assertEqual(storage.load_record(case_id), before)

    def test_record_write_fails(self):
        case_id = self.new_case()
        before = storage.load_record(case_id)
        with mock.patch.object(storage, "save_record", side_effect=OSError("disk full")):
            res = self.post_files(case_id, [("a.txt", b"a")])
        self.assertEqual(res.status_code, 500)
        self.assertEqual(self.artifact_folders(case_id), [])
        self.assertEqual(storage.load_record(case_id), before)

    def test_interrupted_write_keeps_old_file(self):
        case_id = self.new_case()
        before = storage.load_record(case_id)
        path = storage.STORAGE_DIR / case_id / "case.json"
        with mock.patch("backend.storage.os.replace", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                storage.write_atomic(path, "{half a fi")
        self.assertEqual(storage.load_record(case_id), before)
        self.assertFalse(path.with_name("case.json.tmp").exists())


class ConcurrencyTests(ApiTestCase):
    def test_overlapping_uploads_both_kept(self):
        case_id = self.new_case()

        def slow_ingest(*args):
            time.sleep(0.2)  # make sure both requests are in flight at once
            return ingest_files(*args)

        def upload(name):
            f = UploadFile(file=io.BytesIO(name.encode()), filename=name)
            api.upload_artifacts(case_id, [f])

        with mock.patch.object(api, "ingest_files", side_effect=slow_ingest):
            threads = [threading.Thread(target=upload, args=(n,)) for n in ("a.txt", "b.txt")]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        record = storage.load_record(case_id)
        self.assertEqual(sorted(a.filename for a in record.case.artifacts), ["a.txt", "b.txt"])
        self.assertEqual(len(record.reports), 2)


class AddToRecordTests(unittest.TestCase):
    def test_same_id_replaces_instead_of_duplicating(self):
        def artifact(text):
            return Artifact(artifact_id="art-1", case_id="case-1", filename="a.txt", text=text,
                            pages=[PageRange(page_number=1, char_start=0, char_end=len(text))])

        record = CaseRecord(case=Case(case_id="case-1", artifacts=[artifact("old")]))
        new_case = Case(case_id="case-1", artifacts=[artifact("new")])
        record = api.add_to_record(record, [], new_case, IngestionReport(case_id="case-1"))
        self.assertEqual([a.text for a in record.case.artifacts], ["new"])


NOTE_TEXT = "Inspected on March 3, 2026."


def good_answer():
    return json.dumps({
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
    api_key = "sk-test"

    def __init__(self):
        self.called_for = []

    def complete(self, messages, response_schema, schema_name):
        self.called_for.append(messages[1]["content"].split("\n")[0][len("DOCUMENT: "):])
        return LLMResponse(content=good_answer(), model=self.model)


class CaseManagementTests(ApiTestCase):
    def test_title_list_rename_delete(self):
        case_id = client.post("/cases", json={"title": "  Auto Claim 13 "}).json()["case_id"]
        untitled = self.new_case()  # no body still works
        listed = {c["case_id"]: c for c in client.get("/cases").json()}
        self.assertEqual(listed[case_id]["title"], "Auto Claim 13")
        self.assertEqual(listed[untitled]["title"], "Untitled case")
        self.assertIsNone(listed[case_id]["events"])

        res = client.patch(f"/cases/{case_id}", json={"title": "Renamed"})
        self.assertEqual(res.json()["title"], "Renamed")

        self.assertEqual(client.delete(f"/cases/{case_id}").status_code, 204)
        self.assertEqual(client.get(f"/cases/{case_id}").status_code, 404)
        self.assertEqual([c["case_id"] for c in client.get("/cases").json()], [untitled])
        self.assertEqual(client.delete(f"/cases/{case_id}").status_code, 404)

    def test_delete_frees_the_case_in_pinecone(self):
        store = mock.Mock()
        case_id = self.new_case()
        with mock.patch.dict(os.environ, {"PINECONE_API_KEY": "k"}),                 mock.patch.object(api, "make_case_store", return_value=store):
            self.assertEqual(client.delete(f"/cases/{case_id}").status_code, 204)
        store.drop.assert_called_once_with(case_id)

    def test_a_pinecone_error_does_not_block_the_delete(self):
        store = mock.Mock()
        store.drop.side_effect = ConnectionError("pinecone down")
        case_id = self.new_case()
        with mock.patch.dict(os.environ, {"PINECONE_API_KEY": "k"}),                 mock.patch.object(api, "make_case_store", return_value=store),                 self.assertLogs("backend.api", level="WARNING") as logs:
            self.assertEqual(client.delete(f"/cases/{case_id}").status_code, 204)
        self.assertEqual(client.get(f"/cases/{case_id}").status_code, 404)
        self.assertIn("pinecone down", logs.output[0])

    def test_no_pinecone_key_means_no_pinecone_call(self):
        case_id = self.new_case()
        with mock.patch.dict(os.environ, {"PINECONE_API_KEY": ""}),                 mock.patch.object(api, "make_case_store") as make:
            self.assertEqual(client.delete(f"/cases/{case_id}").status_code, 204)
        make.assert_not_called()

    def test_a_run_that_starts_after_the_delete_does_not_index(self):
        case_id = self.new_case()
        record = api.get_record(case_id)
        with mock.patch.dict(os.environ, {"PINECONE_API_KEY": ""}):
            self.assertEqual(client.delete(f"/cases/{case_id}").status_code, 204)
        store = mock.Mock()
        with mock.patch.object(api, "make_case_store", return_value=store):
            with self.assertRaises(api.HTTPException) as caught:
                api.finish_run(case_id, api.RunRequest(via_pinecone=True), record, [], None)
        self.assertEqual(caught.exception.status_code, 404)
        store.save.assert_not_called()  # no orphan namespaces

    def test_long_titles_are_rejected(self):
        long_title = "x" * (MAX_TITLE_CHARS + 1)
        self.assertEqual(client.post("/cases", json={"title": long_title}).status_code, 422)

        case_id = self.new_case()
        self.assertEqual(client.patch(f"/cases/{case_id}", json={"title": long_title}).status_code, 422)
        self.assertEqual(client.get(f"/cases/{case_id}").json()["title"], "Untitled case")

    def test_upload_keeps_title_and_exclusions(self):
        case_id = client.post("/cases", json={"title": "Kept"}).json()["case_id"]
        report = self.upload(case_id, [("a.txt", b"a", "text/plain")])
        first = report["loaded"][0]["artifact_id"]
        client.patch(f"/cases/{case_id}", json={"excluded": [first]})
        self.upload(case_id, [("b.txt", b"b", "text/plain")])
        record = storage.load_record(case_id)
        self.assertEqual(record.title, "Kept")
        self.assertEqual(record.excluded, [first])

    def test_exclude_unknown_source_is_rejected(self):
        case_id = self.new_case()
        res = client.patch(f"/cases/{case_id}", json={"excluded": ["art-nope"]})
        self.assertEqual(res.status_code, 400)

    def test_remove_source(self):
        case_id = self.new_case()
        report = self.upload(case_id, [("a.txt", b"a", "text/plain"), ("b.txt", b"b", "text/plain")])
        a_id = report["loaded"][0]["artifact_id"]
        client.patch(f"/cases/{case_id}", json={"excluded": [a_id]})

        res = client.delete(f"/cases/{case_id}/artifacts/{a_id}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual([a["filename"] for a in res.json()["case"]["artifacts"]], ["b.txt"])
        self.assertEqual(res.json()["excluded"], [])
        self.assertFalse(storage.artifact_dir(case_id, a_id).exists())
        self.assertEqual(client.delete(f"/cases/{case_id}/artifacts/{a_id}").status_code, 404)

    def test_old_case_json_without_new_fields_still_loads(self):
        case_id = self.new_case()
        path = storage.STORAGE_DIR / case_id / "case.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("title", "created_at", "excluded"):
            data.pop(key)
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(client.get(f"/cases/{case_id}").json()["title"], "Untitled case")


class RunTests(ApiTestCase):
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

    def test_run_saves_timeline_and_skips_excluded(self):
        case_id = self.new_case()
        report = self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain"),
                                       ("skip.txt", (NOTE_TEXT + " ").encode(), "text/plain")])
        note_id, skip_id = (f["artifact_id"] for f in report["loaded"])
        client.patch(f"/cases/{case_id}", json={"excluded": [skip_id]})

        self.assertEqual(client.get(f"/cases/{case_id}/run").status_code, 404)
        res = client.post(f"/cases/{case_id}/run", json={})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.fake.called_for, ["note.txt"])

        saved = client.get(f"/cases/{case_id}/run").json()
        self.assertEqual(saved, res.json())
        self.assertEqual(saved["artifact_ids"], [note_id])
        (event,) = saved["timeline"]["events"]
        self.assertEqual((event["event_date"], event["source"]), ("2026-03-03", note_id))
        self.assertEqual(saved["run_report"]["status"], "complete")
        self.assertEqual(client.get("/cases").json()[0]["events"], 1)

    def test_run_via_pinecone_extracts_from_the_database_copy(self):
        class MemoryStore:  # stands in for Pinecone: keeps only what survives serialization
            def __init__(self):
                self.saved = {}

            def save(self, case):
                self.saved[case.case_id] = case.model_dump_json()

            def load(self, case_id):
                return Case.model_validate_json(self.saved[case_id])

        store = MemoryStore()
        patcher = mock.patch.object(api, "make_case_store", return_value=store)
        patcher.start()
        self.addCleanup(patcher.stop)

        case_id = self.new_case()
        self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain")])
        res = client.post(f"/cases/{case_id}/run", json={"via_pinecone": True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIn(case_id, store.saved)
        self.assertEqual(res.json()["run_report"]["text_source"], "pinecone")
        self.assertEqual(len(res.json()["timeline"]["events"]), 1)

    def test_run_with_verify_indexes_the_case_and_reports_verification(self):
        class MemoryStore:
            def __init__(self):
                self.saved = {}

            def save(self, case):
                self.saved[case.case_id] = case

            def search(self, case_id, query, top_k):
                return []

        store = MemoryStore()
        patcher = mock.patch.object(api, "make_case_store", return_value=store)
        patcher.start()
        self.addCleanup(patcher.stop)

        case_id = self.new_case()
        self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain")])
        res = client.post(f"/cases/{case_id}/run", json={"verify": True})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIn(case_id, store.saved)  # indexed so doubtful events can be searched
        report = res.json()["run_report"]
        self.assertEqual(report["text_source"], "files")  # verify alone doesn't change what is extracted
        self.assertEqual(report["verification"]["prompt_version"], "verify_v1")
        # the one event is explicitly dated, so it isn't doubtful and nothing extra was called
        self.assertEqual(report["verification"]["events_checked"], 0)
        self.assertEqual(len(self.fake.called_for), 1)

    def test_run_with_verify_skips_verification_when_pinecone_refuses(self):
        # verify is an extra check: a Pinecone failure (e.g. a plan's namespace limit) must not lose the timeline
        class FullStore:
            def save(self, case):
                raise RuntimeError("You've reached the max namespaces allowed in serverless index (0)")

        patcher = mock.patch.object(api, "make_case_store", return_value=FullStore())
        patcher.start()
        self.addCleanup(patcher.stop)

        case_id = self.new_case()
        self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain")])
        with self.assertLogs("backend.api", level="WARNING") as logs:
            res = client.post(f"/cases/{case_id}/run", json={"verify": True})
        self.assertEqual(res.status_code, 200, res.text)
        report = res.json()["run_report"]
        self.assertEqual(len(res.json()["timeline"]["events"]), 1)
        self.assertIsNone(report["verification"])
        self.assertEqual(report["status"], "partial")
        self.assertEqual(len(report["partial_reasons"]), 1)
        self.assertIn("verification skipped: Pinecone: RuntimeError: You've reached the max namespaces",
                      report["partial_reasons"][0])
        self.assertIn("verification skipped", logs.output[0])
        self.assertEqual(len(self.fake.called_for), 1)  # the extraction call still happened

    def test_run_via_pinecone_reports_database_errors(self):
        class DownStore:
            def save(self, case):
                raise ConnectionError("pinecone down")

            def load(self, case_id):
                raise AssertionError("not reached")

        patcher = mock.patch.object(api, "make_case_store", return_value=DownStore())
        patcher.start()
        self.addCleanup(patcher.stop)

        case_id = self.new_case()
        self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain")])
        res = client.post(f"/cases/{case_id}/run", json={"via_pinecone": True})
        self.assertEqual(res.status_code, 502)
        self.assertIn("pinecone down", res.json()["detail"])
        self.assertEqual(self.fake.called_for, [])

    def test_failed_upload_makes_run_partial(self):
        case_id = self.new_case()
        self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain"),
                              ("photo.heic", b"ftypheic", "image/heic")])
        saved = client.post(f"/cases/{case_id}/run").json()
        self.assertEqual(saved["run_report"]["partial_reasons"], ["1 files failed to load"])

    def test_run_with_nothing_to_process(self):
        case_id = self.new_case()
        self.assertEqual(client.post(f"/cases/{case_id}/run").status_code, 400)

    def test_missing_api_key_is_a_clean_error(self):
        case_id = self.new_case()
        self.upload(case_id, [("note.txt", NOTE_TEXT.encode(), "text/plain")])
        with mock.patch.object(api, "make_client", side_effect=ExtractionError("OPENROUTER_API_KEY is not set")):
            res = client.post(f"/cases/{case_id}/run")
        self.assertEqual(res.status_code, 400)
        self.assertIn("OPENROUTER_API_KEY", res.json()["detail"])


class ImportTests(ApiTestCase):
    def make_run(self, case_id):
        artifact = Artifact(artifact_id="art-" + "1" * 32, case_id=case_id, filename="note.txt", text=NOTE_TEXT,
                            pages=[PageRange(page_number=1, char_start=0, char_end=len(NOTE_TEXT))])
        case = Case(case_id=case_id, artifacts=[artifact])
        timeline = Timeline(case_id=case_id, generated_at="2026-03-10T00:00:00Z", model="m",
                            prompt_version="p", events=[])
        return case, timeline

    def test_import_then_reimport_replaces(self):
        api_client = ApiClient(base_url="", session=client)
        case_id = "case-" + "a" * 32
        case, timeline = self.make_run(case_id)
        self.assertEqual(api_client.import_run("First", case, timeline, None), case_id)
        self.assertEqual(api_client.import_run("Second", case, timeline, None), case_id)

        (summary,) = api_client.list_cases()
        self.assertEqual((summary["title"], summary["sources"], summary["events"]), ("Second", 1, 0))
        self.assertEqual(api_client.get_run(case_id)["artifact_ids"], ["art-" + "1" * 32])

    def test_import_rejects_long_title(self):
        case, timeline = self.make_run("case-" + "a" * 32)
        body = {"title": "x" * (MAX_TITLE_CHARS + 1), "case": case.model_dump(mode="json"),
                "timeline": timeline.model_dump(mode="json")}
        self.assertEqual(client.post("/cases/import", json=body).status_code, 422)

    def test_import_rejects_mismatched_or_bad_ids(self):
        case, _ = self.make_run("case-" + "a" * 32)
        _, other = self.make_run("case-" + "b" * 32)
        body = {"title": "x", "case": case.model_dump(mode="json"), "timeline": other.model_dump(mode="json")}
        self.assertEqual(client.post("/cases/import", json=body).status_code, 400)

        bad_case, bad_timeline = self.make_run("case-1")
        body = {"title": "x", "case": bad_case.model_dump(mode="json"),
                "timeline": bad_timeline.model_dump(mode="json")}
        self.assertEqual(client.post("/cases/import", json=body).status_code, 400)


class ApiClientTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.api = ApiClient(base_url="", session=client)

    def test_round_trip(self):
        self.assertTrue(self.api.health())
        case_id = self.api.create_case("Claim")
        report = self.api.upload(case_id, [("a.txt", b"hello"), ("b.csv", b"Field,Content\nx,y\n")])
        self.assertEqual(len(report["loaded"]), 2)
        a_id = report["loaded"][0]["artifact_id"]
        self.assertEqual(self.api.set_excluded(case_id, [a_id])["excluded"], [a_id])
        self.assertEqual(self.api.rename_case(case_id, "New")["title"], "New")
        self.assertIsNone(self.api.get_run(case_id))
        self.api.remove_source(case_id, a_id)
        self.assertEqual(len(self.api.get_case(case_id)["case"]["artifacts"]), 1)
        self.api.delete_case(case_id)
        self.assertEqual(self.api.list_cases(), [])

    def test_csv_header_setting_is_used_and_saved(self):
        csv = b"Date,Note\n2026-06-20,Payment issued\n"
        case_id = self.api.create_case("Claim")
        report = self.api.upload(case_id, [("log.csv", csv)], has_header=True)
        self.assertFalse(any("Header setting" in w["message"] for w in report["warnings"]))
        record = self.api.get_case(case_id)
        self.assertIs(record["uploads"][0]["has_header"], True)
        self.assertIn("Date: 2026-06-20 | Note: Payment issued", record["case"]["artifacts"][0]["text"])

        report = self.api.upload(case_id, [("raw.csv", csv + b"2026-06-21,Closed\n")], has_header=False)
        self.assertFalse(any("Header setting" in w["message"] for w in report["warnings"]))
        self.assertIs(self.api.get_case(case_id)["uploads"][1]["has_header"], False)

    def test_csv_without_header_setting_still_warns(self):
        case_id = self.api.create_case("Claim")
        report = self.api.upload(case_id, [("log.csv", b"Date,Note\n2026-06-20,Paid\n")])
        self.assertTrue(any("Header setting" in w["message"] for w in report["warnings"]))
        self.assertIsNone(self.api.get_case(case_id)["uploads"][0]["has_header"])

    def test_run_sends_verify_only_when_asked(self):
        sent = []
        with mock.patch.object(self.api, "_request", side_effect=lambda *a, **k: sent.append(k["json"]) or {}):
            self.api.run("case-1", "m")
            self.api.run("case-1", None, verify=True)
        self.assertEqual(sent, [{"model": "m"}, {"model": None, "verify": True}])

    def test_errors_carry_detail_and_status(self):
        with self.assertRaises(ApiError) as caught:
            self.api.get_case("case-" + "0" * 32)
        self.assertEqual(caught.exception.status, 404)
        self.assertIn("not found", str(caught.exception))

    def test_unreachable_backend(self):
        unreachable = ApiClient(base_url="http://127.0.0.1:9")
        self.assertFalse(unreachable.health())
        with self.assertRaises(ApiError) as caught:
            unreachable.list_cases()
        self.assertIn("can't reach the backend", str(caught.exception))


class ConfigTests(ApiTestCase):
    """Issue #19: OCR is off by default, the reviewer's choice is saved, and uploads use it."""

    def test_ocr_is_off_by_default_and_the_choice_is_saved(self):
        with mock.patch.dict(os.environ, {"TIMELINE_OCR": "0"}):
            self.assertFalse(client.get("/config").json()["ocr"])

            self.assertTrue(client.put("/config", json={"ocr": True}).json()["ocr"])

            self.assertTrue((storage.STORAGE_DIR / "settings.json").is_file())
            self.assertTrue(client.get("/config").json()["ocr"])  # read back from disk
            self.assertFalse(client.put("/config", json={"ocr": False}).json()["ocr"])

    def test_a_saved_choice_wins_over_the_environment(self):
        with mock.patch.dict(os.environ, {"TIMELINE_OCR": "1"}):
            storage.save_settings({"ocr": False})
            self.assertFalse(client.get("/config").json()["ocr"])

    def test_the_saved_look_is_returned_and_does_not_clear_ocr(self):
        self.assertIsNone(client.get("/config").json()["theme"])
        self.assertEqual(client.put("/config", json={"ocr": True}).json()["ocr"], True)

        self.assertEqual(client.put("/config", json={"theme": "autoowners"}).json()["theme"], "autoowners")
        self.assertEqual(client.get("/config").json()["theme"], "autoowners")  # read back from disk
        self.assertTrue(client.get("/config").json()["ocr"])  # the theme save kept the other choice

        self.assertEqual(client.put("/config", json={"theme": "editorial"}).json()["ocr"], True)
        self.assertEqual(storage.load_settings()["ocr"], True)

    def test_a_saved_on_choice_reads_an_uploaded_image(self):
        from test_ingest import tiny_png
        from test_ocr import FakeClient

        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        env = {"TIMELINE_OCR": "0", "TIMELINE_OCR_CACHE_DIR": cache.name}
        with mock.patch.dict(os.environ, env), mock.patch.object(ocr, "make_client", return_value=FakeClient()):
            storage.save_settings({"ocr": True})
            case_id = self.new_case()
            self.upload(case_id, [("receipt.png", tiny_png(), "image/png")])

        (artifact,) = storage.load_record(case_id).case.artifacts
        self.assertFalse(artifact.needs_ocr)
        self.assertIn("TOW RECEIPT", artifact.text)


if __name__ == "__main__":
    unittest.main()
