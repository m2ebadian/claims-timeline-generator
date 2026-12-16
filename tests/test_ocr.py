# Tests for timeline_pipeline/ingest/ocr.py and the OCR path in the image and PDF loaders.
# Nothing here calls Azure: the client is a fake, or the real client with a fake HTTP session.

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ingest import make_pdf, tiny_png

from timeline_pipeline.ingest import InputFile, ingest_files, load_image, load_pdf
from timeline_pipeline.ingest import ocr
from timeline_pipeline.ingest.ocr import AzureReadClient, OcrError, OcrRead
from timeline_pipeline.schema import TextCoverage

JPEG = b"\xff\xd8\xff\xe0 pretend jpeg"


class FakeClient:
    name = "fake-ocr/v1"

    def __init__(self, pages=None, error=None, handwritten=None):
        self.pages = pages if pages is not None else {1: "TOW RECEIPT\nDate: 09/08/2026"}
        self.handwritten = handwritten or {}
        self.error = error
        self.calls = []

    def read_pages(self, data, pages=None):
        self.calls.append((data, pages))
        if self.error:
            raise self.error
        keep = [n for n in self.pages if pages is None or n in pages]
        return OcrRead({n: self.pages[n] for n in keep}, {n: self.handwritten.get(n, 0.0) for n in keep})


class OcrTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "ocr-cache"

    def write(self, name, data):
        path = Path(self.tmp.name) / name
        path.write_bytes(data)
        return path

    def ocr_on(self, client, **extra_env):
        env = {"TIMELINE_OCR": "1", "TIMELINE_OCR_CACHE_DIR": str(self.cache), **extra_env}
        patches = [mock.patch.dict(os.environ, env), mock.patch.object(ocr, "make_client", return_value=client)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class OffByDefaultTests(OcrTestCase):
    def test_keys_alone_dont_turn_it_on(self):
        client = FakeClient()
        with mock.patch.dict(os.environ, {"AZURE_DOCINTEL_ENDPOINT": "https://x", "AZURE_DOCINTEL_KEY": "k"}), \
                mock.patch.object(ocr, "make_client", return_value=client):
            os.environ.pop("TIMELINE_OCR", None)
            a = load_image(self.write("tow.jpg", JPEG), "case-1").artifacts[0]
        self.assertEqual(client.calls, [])
        self.assertTrue(a.needs_ocr)
        self.assertEqual(a.text, "")

    def test_off_when_not_1(self):
        with mock.patch.dict(os.environ, {"TIMELINE_OCR": "0"}):
            self.assertIsNone(ocr.get_ocr())


class ImageOcrTests(OcrTestCase):
    def test_reads_text(self):
        client = FakeClient()
        self.ocr_on(client)
        result = load_image(self.write("tow.jpg", JPEG), "case-1", "art-1")
        (a,) = result.artifacts

        self.assertEqual(a.text, "TOW RECEIPT\nDate: 09/08/2026")
        self.assertFalse(a.needs_ocr)
        self.assertEqual(a.text_coverage, TextCoverage.COMPLETE)
        self.assertEqual(a.metadata, {"ocr": "fake-ocr/v1", "ocr_pages": "all", "ocr_handwritten": "0.00"})
        self.assertEqual(a.loader, "image-v1")
        self.assertEqual(result.warnings, [])
        self.assertEqual(client.calls, [(JPEG, None)])

    def test_multi_page_tiff(self):
        self.ocr_on(FakeClient({1: "first", 2: "second"}))
        a = load_image(self.write("scan.tif", b"II*\x00rest"), "case-1").artifacts[0]
        self.assertEqual([a.text[p.char_start:p.char_end] for p in a.pages], ["first", "second"])

    def test_failure_falls_back_to_placeholder_with_warning(self):
        self.ocr_on(FakeClient(error=OcrError("Azure answered 429")))
        result = load_image(self.write("tow.jpg", JPEG), "case-1", "art-1")
        (a,) = result.artifacts
        self.assertTrue(a.needs_ocr)
        self.assertEqual(a.text, "")
        self.assertEqual(a.metadata, {})
        (w,) = result.warnings
        self.assertIn("OCR failed", w.message)
        self.assertIn("429", w.message)

    def test_blank_image_warns(self):
        self.ocr_on(FakeClient({1: ""}))
        result = load_image(self.write("blank.png", tiny_png()), "case-1")
        self.assertFalse(result.artifacts[0].needs_ocr)
        self.assertIn("no text", result.warnings[0].message)

    def test_missing_keys_is_a_warning_not_a_crash(self):
        with mock.patch.dict(os.environ, {"TIMELINE_OCR": "1", "TIMELINE_OCR_CACHE_DIR": str(self.cache),
                                          "AZURE_DOCINTEL_ENDPOINT": "", "AZURE_DOCINTEL_KEY": ""}):
            result = load_image(self.write("tow.jpg", JPEG), "case-1")
        self.assertTrue(result.artifacts[0].needs_ocr)
        self.assertIn("AZURE_DOCINTEL_KEY", result.warnings[0].message)

    def test_report_no_longer_lists_it_as_needing_ocr(self):
        self.ocr_on(FakeClient())
        case, report = ingest_files("case-1", [InputFile("art-1", self.write("x", JPEG), "TOW.JPG")])
        self.assertEqual(report.incomplete_coverage, [])
        self.assertIn("TOW RECEIPT", case.artifacts[0].text)


class CacheTests(OcrTestCase):
    def test_second_load_uses_cache_and_gives_identical_text(self):
        client = FakeClient()
        self.ocr_on(client)
        path = self.write("tow.jpg", JPEG)
        first = load_image(path, "case-1", "art-1").artifacts[0]
        client.pages = {1: "Azure returned something slightly different"}
        second = load_image(path, "case-1", "art-1").artifacts[0]

        self.assertEqual(len(client.calls), 1)
        self.assertEqual(first, second)

    def test_cache_works_without_keys(self):
        client = FakeClient()
        client.name = ocr.OCR_NAME  # same model name, so the same cache entry
        self.ocr_on(client)
        path = self.write("tow.jpg", JPEG)
        load_image(path, "case-1")
        with mock.patch.object(ocr, "make_client", return_value=ocr.MissingKeysClient()):
            a = load_image(path, "case-1").artifacts[0]
        self.assertIn("TOW RECEIPT", a.text)

    def test_failures_arent_cached(self):
        client = FakeClient(error=OcrError("down"))
        self.ocr_on(client)
        path = self.write("tow.jpg", JPEG)
        load_image(path, "case-1")
        client.error = None
        a = load_image(path, "case-1").artifacts[0]
        self.assertIn("TOW RECEIPT", a.text)

    def test_key_depends_on_bytes_pages_and_model(self):
        cache = ocr.OcrCache(self.cache)
        base = cache.path("m", b"abc", None)
        self.assertNotEqual(base, cache.path("m", b"abd", None))
        self.assertNotEqual(base, cache.path("m", b"abc", [1]))
        self.assertNotEqual(base, cache.path("m2", b"abc", None))
        self.assertEqual(cache.path("m", b"abc", [2, 1]), cache.path("m", b"abc", [1, 2]))


class PdfOcrTests(OcrTestCase):
    def test_only_scanned_pages_are_sent_and_typed_pages_keep_their_text(self):
        client = FakeClient({1: "should not be used", 2: "Scanned estimate $1,200", 3: "unused"})
        self.ocr_on(client)
        path = self.write("doc.pdf", make_pdf([("Typed first page", False), (None, True), (None, False)]))
        result = load_pdf(path, "case-1")
        (a,) = result.artifacts

        self.assertEqual(client.calls[0][1], [2])
        slices = [a.text[p.char_start:p.char_end] for p in a.pages]
        self.assertEqual(slices, ["Typed first page", "Scanned estimate $1,200", ""])
        self.assertFalse(a.needs_ocr)
        self.assertEqual(a.metadata, {"ocr": "fake-ocr/v1", "ocr_pages": "2", "ocr_handwritten": "0.00"})
        self.assertEqual(result.warnings, [])

    def test_text_pdf_never_calls_ocr(self):
        client = FakeClient()
        self.ocr_on(client)
        load_pdf(self.write("doc.pdf", make_pdf([("Plenty of typed text on this page", False)])), "case-1")
        self.assertEqual(client.calls, [])

    def test_pages_ocr_didnt_return_still_need_ocr(self):
        # the free tier only reads the first 2 pages of a document
        self.ocr_on(FakeClient({1: "one", 2: "two"}))
        path = self.write("scan.pdf", make_pdf([(None, True), (None, True), (None, True)]))
        result = load_pdf(path, "case-1")
        (a,) = result.artifacts

        self.assertTrue(a.needs_ocr)
        self.assertEqual(a.metadata["ocr_pages"], "1,2")
        self.assertEqual(a.empty_pages(), [3])
        self.assertIn("[3]", result.warnings[0].message)

    def test_failure_keeps_pypdf_text(self):
        self.ocr_on(FakeClient(error=OcrError("boom")))
        path = self.write("doc.pdf", make_pdf([("Typed first page", False), (None, True)]))
        result = load_pdf(path, "case-1")
        (a,) = result.artifacts
        self.assertTrue(a.needs_ocr)
        self.assertEqual(a.text, "Typed first page\n\n")
        self.assertIn("OCR failed", result.warnings[0].message)


class FakeResponse:
    def __init__(self, status_code, body=None, headers=None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self.text = str(body)

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    def __init__(self, post, gets):
        self.post_response = post
        self.get_responses = list(gets)
        self.posts = []
        self.get_count = 0

    def post(self, url, params=None, data=None, headers=None, timeout=None):
        self.posts.append((url, params, data, headers))
        return self.post_response

    def get(self, url, headers=None, timeout=None):
        self.get_count += 1
        return self.get_responses.pop(0)


ACCEPTED = FakeResponse(202, headers={"Operation-Location": "https://x/op/1"})
DONE = FakeResponse(200, {"status": "succeeded", "analyzeResult": {"pages": [
    {"pageNumber": 2, "lines": [{"content": "Line B1"}, {"content": "Line B2"}]},
    {"pageNumber": 1, "lines": [{"content": "Line A"}]},
    {"pageNumber": 3},
]}})


@mock.patch.object(ocr.time, "sleep", lambda seconds: None)
class AzureClientTests(unittest.TestCase):
    def client(self, session):
        return AzureReadClient("https://res.cognitiveservices.azure.com/", "secret", session=session)

    def test_request_and_parsing(self):
        session = FakeSession(ACCEPTED, [FakeResponse(200, {"status": "running"}), DONE])
        read = self.client(session).read_pages(b"PDFBYTES", [2, 1])

        self.assertEqual(read.texts, {1: "Line A", 2: "Line B1\nLine B2", 3: ""})
        self.assertEqual(read.handwritten, {1: 0.0, 2: 0.0, 3: 0.0})
        url, params, data, headers = session.posts[0]
        self.assertEqual(url, "https://res.cognitiveservices.azure.com/documentintelligence/"
                              "documentModels/prebuilt-read:analyze")
        self.assertEqual(params, {"api-version": "2024-11-30", "pages": "1,2"})
        self.assertEqual(data, b"PDFBYTES")
        self.assertEqual(headers["Ocp-Apim-Subscription-Key"], "secret")
        self.assertEqual(session.get_count, 2)

    def test_whole_file_sends_no_pages_param(self):
        session = FakeSession(ACCEPTED, [DONE])
        self.client(session).read_pages(b"IMG")
        self.assertNotIn("pages", session.posts[0][1])

    def test_rejected_request(self):
        session = FakeSession(FakeResponse(401, {"error": {"code": "401", "message": "Access denied"}}), [])
        with self.assertRaises(OcrError) as ctx:
            self.client(session).read_pages(b"IMG")
        self.assertIn("Access denied", str(ctx.exception))
        self.assertNotIn("secret", str(ctx.exception))

    def test_rate_limited_poll_is_retried(self):
        session = FakeSession(ACCEPTED, [FakeResponse(429, headers={"Retry-After": "1"}), DONE])
        self.assertEqual(self.client(session).read_pages(b"IMG").texts[1], "Line A")

    def test_rate_limited_upload_is_sent_again(self):
        class Session(FakeSession):
            def __init__(self):
                super().__init__(None, [DONE])
                self.post_responses = [FakeResponse(429, {"error": {"code": "429"}}, {"Retry-After": "1"}), ACCEPTED]

            def post(self, *args, **kwargs):
                self.posts.append(args)
                return self.post_responses.pop(0)

        session = Session()
        self.assertEqual(self.client(session).read_pages(b"IMG").texts[1], "Line A")
        self.assertEqual(len(session.posts), 2)

    def test_failed_analysis(self):
        session = FakeSession(ACCEPTED, [FakeResponse(200, {"status": "failed", "error": {"code": "InvalidImage"}})])
        with self.assertRaises(OcrError) as ctx:
            self.client(session).read_pages(b"IMG")
        self.assertIn("InvalidImage", str(ctx.exception))

    def test_times_out(self):
        # a fake clock that only moves when the client sleeps: the real one can stand still
        # between polls (Windows ticks every 15.6 ms), so the deadline would never pass
        now = [100.0]
        session = FakeSession(ACCEPTED, [FakeResponse(200, {"status": "running"})] * 5)
        client = AzureReadClient("https://x", "k", session=session, poll_seconds=1, timeout_seconds=3)
        with mock.patch.object(ocr.time, "monotonic", lambda: now[0]), \
                mock.patch.object(ocr.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds)):
            with self.assertRaises(OcrError) as ctx:
                client.read_pages(b"IMG")
        self.assertIn("didn't finish within 3s", str(ctx.exception))
        self.assertEqual(session.get_count, 4)  # polls at 1, 2 and 3 s are inside the window, 4 s is past it


class HandwritingTests(OcrTestCase):
    def test_share_from_azure_styles(self):
        # page 1 covers all 23 characters of content, the last 12 are handwritten
        result = {
            "content": "Typed line\nhand written",
            "pages": [{"pageNumber": 1, "spans": [{"offset": 0, "length": 23}],
                       "lines": [{"content": "Typed line"}, {"content": "hand written"}]}],
            "styles": [{"isHandwritten": True, "confidence": 0.9, "spans": [{"offset": 11, "length": 12}]}],
        }
        self.assertEqual(ocr.handwritten_shares(result), {1: round(12 / 23, 3)})

    def test_no_styles_means_no_handwriting(self):
        result = {"pages": [{"pageNumber": 1, "spans": [{"offset": 0, "length": 5}]}]}
        self.assertEqual(ocr.handwritten_shares(result), {1: 0.0})

    def test_handwritten_image_is_labelled(self):
        self.ocr_on(FakeClient({1: "Signed J. Ellis 9/8"}, handwritten={1: 0.8}))
        a = load_image(self.write("note.jpg", JPEG), "case-1").artifacts[0]
        self.assertEqual(a.metadata["ocr_handwritten"], "0.80")

    def test_old_cache_entries_still_load(self):
        cache = ocr.OcrCache(self.cache)
        path = cache.path("m", b"abc", None)
        path.parent.mkdir(parents=True)
        path.write_text('{"ocr": "m", "pages_requested": "all", "pages": {"1": "old"}}', encoding="utf-8")
        read = cache.get("m", b"abc", None)
        self.assertEqual((read.texts, read.handwritten), ({1: "old"}, {}))
        self.assertIsNone(ocr.handwritten_label(read, [1]))


if __name__ == "__main__":
    unittest.main()


class DocxPictureOcrTests(OcrTestCase):
    """Issue #15: pictures inside Word files are read when OCR is on."""

    def make_docx(self, body="Adjuster note: see the receipt below.", pictures=1):
        import docx
        from test_ingest import tiny_png
        document = docx.Document()
        if body:
            document.add_paragraph(body)
        for n in range(pictures):
            image = self.write(f"pic{n}.png", tiny_png())
            document.add_picture(str(image))
        path = Path(self.tmp.name) / "note.docx"
        document.save(path)
        return path

    def load(self, path):
        from timeline_pipeline.ingest.loaders import load_docx
        return load_docx(path, "case-1")

    def test_picture_text_goes_after_the_body(self):
        client = FakeClient(pages={1: "TOW RECEIPT\nDate: 09/08/2026"})
        self.ocr_on(client)
        result = self.load(self.make_docx())
        a = result.artifacts[0]
        self.assertTrue(a.text.startswith("Adjuster note: see the receipt below.\n\n[Picture 1: "))
        self.assertTrue(a.text.endswith("TOW RECEIPT\nDate: 09/08/2026"))
        self.assertEqual(a.metadata["ocr"], "fake-ocr/v1")
        self.assertEqual(a.metadata["ocr_pictures"], "1")
        self.assertFalse(a.needs_ocr)
        self.assertEqual(a.pages[0].char_end, len(a.text))
        self.assertEqual(result.warnings, [])

    def test_body_offsets_are_unchanged(self):
        path = self.make_docx()
        with mock.patch.dict(os.environ, {"TIMELINE_OCR": "0"}):
            off = self.load(path).artifacts[0].text
        self.ocr_on(FakeClient())
        on = self.load(path).artifacts[0].text
        self.assertTrue(on.startswith(off))

    def test_ocr_off_warns_instead_of_dropping_silently(self):
        with mock.patch.dict(os.environ, {"TIMELINE_OCR": "0"}):
            result = self.load(self.make_docx(pictures=1))
        self.assertEqual([w.message for w in result.warnings], ["1 picture(s) weren't read (OCR is off)"])
        self.assertEqual(result.artifacts[0].metadata, {})

    def test_picture_only_docx_is_read(self):
        self.ocr_on(FakeClient())
        a = self.load(self.make_docx(body=None)).artifacts[0]
        self.assertTrue(a.text.startswith("[Picture 1: "))
        self.assertFalse(a.needs_ocr)

    def test_ocr_failure_is_a_warning(self):
        self.ocr_on(FakeClient(error=OcrError("quota used up")))
        result = self.load(self.make_docx(body=None))
        self.assertTrue(result.artifacts[0].needs_ocr)
        self.assertIn("OCR failed on picture 1", result.warnings[0].message)

    def test_docx_without_pictures_never_calls_ocr(self):
        client = FakeClient()
        self.ocr_on(client)
        a = self.load(self.make_docx(pictures=0)).artifacts[0]
        self.assertEqual(client.calls, [])
        self.assertEqual(a.metadata, {})
