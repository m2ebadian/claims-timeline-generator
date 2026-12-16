# Tests for SG-2 per-document extraction. No network: every model call is scripted.

import http.client
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from timeline_pipeline.extraction import (
    ExtractionCache,
    ExtractionError,
    ExtractionFailed,
    LLMResponse,
    OpenRouterClient,
    build_messages,
    extract_artifact,
    extract_case,
    parse_extraction,
    resolve_event,
    resolve_extraction,
    system_prompt,
    user_prompt,
)
from timeline_pipeline.extraction.prompt import PromptNotFound, load_prompt_text
from timeline_pipeline.schema import Artifact, Case, ExtractedEvent, PageRange

VALID = json.dumps({
    "artifact_date": "2026-03-10",
    "events": [{
        "summary": "Field adjuster inspected the vehicle.",
        "event_type": "inspection",
        "date_text": "March 3, 2026",
        "event_date": "2026-03-03",
        "date_precision": "day",
        "date_basis": "explicit",
        "excerpt": "Inspected on March 3, 2026",
        "people": [],
        "amounts": [],
        "locations": [],
    }],
})


def make_artifact(text="Inspected on March 3, 2026.", filename="note.txt", *,
                  case_id="case-test", needs_ocr=False, metadata=None) -> Artifact:
    return Artifact(
        case_id=case_id,
        filename=filename,
        text=text,
        needs_ocr=needs_ocr,
        pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),),
        metadata=metadata or {},
    )


def event(**overrides) -> ExtractedEvent:
    base = {
        "summary": "Something happened.",
        "event_type": "other",
        "date_text": None,
        "event_date": None,
        "date_precision": "unknown",
        "date_basis": "unknown",
        "excerpt": "Something happened.",
    }
    base.update(overrides)
    return ExtractedEvent.model_validate(base)


class ScriptedClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def complete(self, messages, response_schema, schema_name):
        self.calls.append({
            "messages": [dict(message) for message in messages],
            "schema": response_schema,
            "schema_name": schema_name,
        })
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, LLMResponse):
            return item
        return LLMResponse(content=item, model=self.model)


class ParseExtractionTests(unittest.TestCase):
    def test_plain_json(self):
        extraction = parse_extraction(VALID)
        self.assertEqual(extraction.artifact_date, date(2026, 3, 10))
        self.assertEqual(len(extraction.events), 1)

    def test_markdown_fence(self):
        self.assertEqual(len(parse_extraction(f"```json\n{VALID}\n```").events), 1)

    def test_prose_around_json(self):
        self.assertEqual(len(parse_extraction(f"Here you go:\n{VALID}\nDone.").events), 1)

    def test_no_json(self):
        with self.assertRaises(ExtractionFailed) as raised:
            parse_extraction("I could not read this document.")
        self.assertIn("no JSON", str(raised.exception))

    def test_non_object_json(self):
        with self.assertRaises(ExtractionFailed):
            parse_extraction("[]")

    def test_schema_violation_is_reported(self):
        bad = json.loads(VALID)
        bad["events"][0]["event_date"] = None  # explicit basis without a date
        with self.assertRaises(ExtractionFailed) as raised:
            parse_extraction(json.dumps(bad))
        self.assertIn("events.0", str(raised.exception))


class RelativeDateTests(unittest.TestCase):
    def test_resolves_against_artifact_date(self):
        extraction = parse_extraction(json.dumps({
            "artifact_date": "2026-03-10",
            "events": [{
                "summary": "Adjuster called two days ago.",
                "event_type": "contact",
                "date_text": "two days ago",
                "event_date": None,
                "date_precision": "day",
                "date_basis": "relative",
                "relative": {"offset_days": -2, "anchor": "artifact_date"},
                "excerpt": "called the insured two days ago",
            }],
        }))
        resolved = resolve_extraction(extraction)[0]
        self.assertTrue(resolved.resolved)
        self.assertEqual(resolved.event_date, date(2026, 3, 8))
        self.assertEqual(resolved.date_precision.value, "day")

    def test_positive_offset_and_anchor_spellings(self):
        for anchor in ("artifact_date", "Artifact Date", "document date", "the document"):
            with self.subTest(anchor):
                resolved = resolve_event(0, event(
                    date_basis="relative", date_precision="day",
                    relative={"offset_days": 3, "anchor": anchor},
                ), date(2026, 3, 10))
                self.assertTrue(resolved.resolved)
                self.assertEqual(resolved.event_date, date(2026, 3, 13))

    def test_missing_artifact_date_stays_unresolved(self):
        resolved = resolve_event(0, event(
            date_basis="relative", date_precision="day",
            relative={"offset_days": -2, "anchor": "artifact_date"},
        ), None)
        self.assertFalse(resolved.resolved)
        self.assertIsNone(resolved.event_date)
        self.assertIn("artifact_date", resolved.reason)

    def test_event_anchor_waits_for_assembly(self):
        resolved = resolve_event(0, event(
            date_basis="relative", date_precision="day",
            relative={"offset_days": 7, "anchor": "the inspection"},
        ), date(2026, 3, 10))
        self.assertFalse(resolved.resolved)
        self.assertIn("cross-artifact", resolved.reason)

    def test_absurd_offset_is_rejected(self):
        resolved = resolve_event(0, event(
            date_basis="relative", date_precision="day",
            relative={"offset_days": 5000, "anchor": "artifact_date"},
        ), date(2026, 3, 10))
        self.assertFalse(resolved.resolved)
        self.assertIn("out of range", resolved.reason)

    def test_exact_day_offsets_resolve(self):
        phrases = [("seven days ago", -7), ("one week ago", -7), ("yesterday", -1), ("three days later", 3)]
        for date_text, offset in phrases:
            with self.subTest(date_text):
                resolved = resolve_event(0, event(
                    date_basis="relative", date_precision="day", date_text=date_text,
                    relative={"offset_days": offset, "anchor": "artifact_date"},
                ), date(2026, 3, 10))
                self.assertTrue(resolved.resolved)
                self.assertEqual(resolved.event_date, date(2026, 3, 10) + timedelta(days=offset))
                self.assertEqual(resolved.date_precision.value, "day")

    def test_guessed_offset_for_vague_phrase_stays_unresolved(self):
        phrases = ["last week", "Last  Month", "a few days ago", "about a week ago", "two months ago"]
        for date_text in phrases:
            with self.subTest(date_text):
                resolved = resolve_event(0, event(
                    date_basis="relative", date_precision="day", date_text=date_text,
                    relative={"offset_days": -7, "anchor": "artifact_date"},
                ), date(2026, 3, 10))
                self.assertFalse(resolved.resolved)
                self.assertIsNone(resolved.event_date)
                self.assertEqual(resolved.date_precision.value, "unknown")
                self.assertIn("not an exact day", resolved.reason)

    def test_relative_date_without_day_precision_stays_unresolved(self):
        resolved = resolve_event(0, event(
            date_basis="relative", date_precision="month", date_text="some time ago",
            relative={"offset_days": -30, "anchor": "artifact_date"},
        ), date(2026, 3, 10))
        self.assertFalse(resolved.resolved)
        self.assertIn("not an exact day", resolved.reason)

    def test_vague_phrase_without_an_offset_gets_a_clear_reason(self):
        resolved = resolve_event(0, event(date_text="last week"), date(2026, 3, 10))
        self.assertFalse(resolved.resolved)
        self.assertIn("last week", resolved.reason)

    def test_vague_cross_event_anchor_is_still_left_for_assembly(self):
        resolved = resolve_event(0, event(
            date_basis="relative", date_precision="day", date_text="a few days after the inspection",
            relative={"offset_days": 3, "anchor": "the inspection"},
        ), date(2026, 3, 10))
        self.assertFalse(resolved.resolved)
        self.assertIn("cross-artifact", resolved.reason)

    def test_overflow_at_both_ends_of_the_date_range(self):
        cases = [(date.min, -1), (date.max, 1)]
        for artifact_date, offset in cases:
            with self.subTest(artifact_date=artifact_date):
                resolved = resolve_event(0, event(
                    date_basis="relative", date_precision="day",
                    relative={"offset_days": offset, "anchor": "artifact_date"},
                ), artifact_date)
                self.assertFalse(resolved.resolved)
                self.assertIsNone(resolved.event_date)
                self.assertEqual(resolved.date_precision.value, "unknown")
                self.assertIn("supported date range", resolved.reason)

    def test_offset_landing_on_the_range_limits_resolves(self):
        cases = [(date.min + timedelta(days=1), -1, date.min), (date.max - timedelta(days=1), 1, date.max)]
        for artifact_date, offset, expected in cases:
            with self.subTest(expected=expected):
                resolved = resolve_event(0, event(
                    date_basis="relative", date_precision="day",
                    relative={"offset_days": offset, "anchor": "artifact_date"},
                ), artifact_date)
                self.assertTrue(resolved.resolved)
                self.assertEqual(resolved.event_date, expected)

    def test_explicit_date_passes_through(self):
        resolved = resolve_event(0, event(
            date_basis="explicit", date_precision="month", event_date="2026-03-01",
        ), date(2026, 3, 10))
        self.assertTrue(resolved.resolved)
        self.assertEqual(resolved.date_precision.value, "month")

    def test_undated_event_stays_unresolved(self):
        resolved = resolve_event(0, event(), date(2026, 3, 10))
        self.assertFalse(resolved.resolved)
        self.assertIsNone(resolved.event_date)

    def test_indexes_line_up_with_events(self):
        extraction = parse_extraction(json.dumps({
            "artifact_date": "2026-03-10",
            "events": [
                {"summary": "a", "event_type": "other", "date_text": None, "event_date": None,
                 "date_precision": "unknown", "date_basis": "unknown", "excerpt": "a"},
                {"summary": "b", "event_type": "contact", "date_text": "yesterday",
                 "event_date": None, "date_precision": "day", "date_basis": "relative",
                 "relative": {"offset_days": -1, "anchor": "artifact_date"}, "excerpt": "b"},
            ],
        }))
        resolved = resolve_extraction(extraction)
        self.assertEqual([item.index for item in resolved], [0, 1])
        self.assertEqual(resolved[1].event_date, date(2026, 3, 9))


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.cache = ExtractionCache(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def make_key(self, **changes):
        inputs = {
            "messages": [{"role": "user", "content": "text"}],
            "schema": {"type": "object"},
            "schema_name": "artifact_extraction",
            "model": "model",
            "prompt_version": "extract_v1",
            "temperature": 0.0,
            "max_tokens": 1000,
        }
        inputs.update(changes)
        return self.cache.key(**inputs)

    def test_key_is_stable(self):
        first = self.make_key()
        self.assertEqual(first, self.make_key())
        self.assertEqual(len(first), 64)

    def test_key_changes_with_every_input(self):
        base = self.make_key()
        changes = {
            "messages": [{"role": "user", "content": "other text"}],
            "schema": {"type": "object", "required": ["events"]},
            "schema_name": "other_schema",
            "model": "other/model",
            "prompt_version": "extract_v2",
            "temperature": 1.0,
            "max_tokens": 2000,
        }

        for name, value in changes.items():
            with self.subTest(input=name):
                self.assertNotEqual(base, self.make_key(**{name: value}))

    def test_keys_try_the_fixed_order_first_and_the_search_order_second(self):
        sent = [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]
        fixed = list(reversed(sent))
        settings = {"schema": {"type": "object"}, "schema_name": "artifact_extraction", "model": "model",
                    "prompt_version": "extract_v1", "temperature": 0.0, "max_tokens": 1000}
        self.assertEqual(self.cache.keys(sent, fixed, **settings),
                         [self.make_key(messages=fixed), self.make_key(messages=sent)])
        self.assertEqual(self.cache.keys(sent, None, **settings), [self.make_key(messages=sent)])
        self.assertEqual(self.cache.keys(sent, sent, **settings), [self.make_key(messages=sent)])

    def test_put_then_get(self):
        key = self.make_key()
        response = LLMResponse(
            content=VALID,
            model="model",
            input_tokens=11,
            output_tokens=7,
        )
        self.cache.put(key, response)
        loaded = self.cache.get(key)

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.content, VALID)
        self.assertEqual((loaded.input_tokens, loaded.output_tokens), (11, 7))

    def test_corrupt_entry_is_a_miss(self):
        key = self.make_key()
        self.cache.path_for(key).write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.cache.get(key))

    def test_second_extraction_is_cached_without_a_call(self):
        artifact = make_artifact()
        first_client = ScriptedClient(VALID)
        first = extract_artifact(artifact, first_client, self.cache)

        self.assertFalse(first.cached)
        self.assertEqual(len(first_client.calls), 1)

        offline = ScriptedClient()
        second = extract_artifact(artifact, offline, self.cache)

        self.assertTrue(second.cached)
        self.assertEqual(len(offline.calls), 0)
        self.assertEqual(len(second.extraction.events), 1)

    def test_text_change_is_a_miss(self):
        extract_artifact(make_artifact("first text"), ScriptedClient(VALID), self.cache)
        second = extract_artifact(
            make_artifact("second text"), ScriptedClient(VALID), self.cache
        )
        self.assertFalse(second.cached)

    def test_filename_change_is_a_miss(self):
        first = make_artifact(filename="first.txt")
        second = make_artifact(filename="second.txt")

        extract_artifact(first, ScriptedClient(VALID), self.cache)
        client = ScriptedClient(VALID)
        result = extract_artifact(second, client, self.cache)

        self.assertFalse(result.cached)
        self.assertEqual(len(client.calls), 1)

    def test_metadata_change_is_a_miss(self):
        first = make_artifact(metadata={"email_date_header": "2026-03-10"})
        second = make_artifact(metadata={"email_date_header": "2026-03-11"})

        extract_artifact(first, ScriptedClient(VALID), self.cache)
        client = ScriptedClient(VALID)
        result = extract_artifact(second, client, self.cache)

        self.assertFalse(result.cached)
        self.assertEqual(len(client.calls), 1)


class RetryTests(unittest.TestCase):
    def test_retries_once_with_the_validation_error(self):
        client = ScriptedClient("not json at all", VALID)
        outcome = extract_artifact(make_artifact(), client)
        self.assertEqual(len(client.calls), 2)
        correction = client.calls[1]["messages"][-1]
        self.assertEqual(correction["role"], "user")
        self.assertIn("failed validation", correction["content"])
        self.assertEqual(len(outcome.extraction.events), 1)

    def test_two_failures_raise(self):
        client = ScriptedClient("nope", "still nope")
        with self.assertRaises(ExtractionFailed) as raised:
            extract_artifact(make_artifact(), client)
        self.assertIn("after 2 attempts", str(raised.exception))
        self.assertEqual(len(client.calls), 2)

    def test_transport_errors_propagate(self):
        client = ScriptedClient(ExtractionError("OpenRouter HTTP 500"))
        with self.assertRaises(ExtractionError) as raised:
            extract_artifact(make_artifact(), client)
        self.assertNotIsInstance(raised.exception, ExtractionFailed)

    def test_failures_are_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = ExtractionCache(directory)
            with self.assertRaises(ExtractionFailed):
                extract_artifact(make_artifact(), ScriptedClient("nope", "nope"), cache)
            self.assertEqual(list(Path(directory).glob("*.json")), [])


class CaseExtractionTests(unittest.TestCase):
    def test_skips_empty_and_ocr_artifacts_without_calling(self):
        case = Case(case_id="case-test", artifacts=(
            make_artifact("", "scan.jpg", needs_ocr=True),
            make_artifact("   ", "blank.txt"),
        ))
        client = ScriptedClient()
        run = extract_case(case, client)
        self.assertEqual(len(client.calls), 0)
        self.assertEqual(len(run.extractions), 0)
        self.assertEqual(len(run.report.of_status("skipped")), 2)

    def test_one_failure_does_not_stop_the_case(self):
        case = Case(case_id="case-test", artifacts=(
            make_artifact("good one", "good.txt"),
            make_artifact("bad one", "bad.txt"),
        ))
        run = extract_case(case, ScriptedClient(VALID, "nope", "nope"))
        self.assertEqual([result.status for result in run.report.results], ["extracted", "failed"])
        self.assertIn("after 2 attempts", run.report.results[1].error)
        self.assertEqual(len(run.extractions), 1)

    def test_report_totals(self):
        response = LLMResponse(content=VALID, model="test/model", input_tokens=100, output_tokens=40)
        case = Case(case_id="case-test", artifacts=(
            make_artifact("a", "a.txt"),
            make_artifact("b", "b.txt"),
        ))
        run = extract_case(case, ScriptedClient(response, response))
        self.assertEqual(run.report.events, 2)
        self.assertEqual(run.report.input_tokens, 200)
        self.assertEqual(run.report.output_tokens, 80)
        self.assertIn("2 extracted", run.report.summary())

    def test_extractions_keep_case_order(self):
        case = Case(case_id="case-test", artifacts=(
            make_artifact("a", "a.txt"),
            make_artifact("b", "b.txt"),
        ))
        run = extract_case(case, ScriptedClient(VALID, VALID))
        self.assertEqual(list(run.extractions), [artifact.artifact_id for artifact in case.artifacts])


class PromptTests(unittest.TestCase):
    def test_prompt_file_loads(self):
        from timeline_pipeline import config
        self.assertIn(config.PROMPT_VERSION, load_prompt_text())
        self.assertIn('`"last week"` is not an exact day', load_prompt_text())
        self.assertIn("artifact_date", load_prompt_text())

    def test_taxonomy_is_injected(self):
        prompt = system_prompt()
        self.assertNotIn("{{TAXONOMY}}", prompt)
        for event_type in ("loss", "contact", "inspection", "estimate", "repair",
                           "payment", "decision", "other"):
            self.assertIn(f"`{event_type}`", prompt)

    def test_user_prompt_carries_the_document(self):
        artifact = make_artifact("Inspected on March 3, 2026.",
                                 metadata={"email_date_header": "Mon, 10 Mar 2026"})
        prompt = user_prompt(artifact)
        self.assertIn("note.txt", prompt)
        self.assertIn("Inspected on March 3, 2026.", prompt)
        self.assertIn("email_date_header", prompt)
        self.assertIn("<document>", prompt)

    def test_messages_roles(self):
        messages = build_messages(make_artifact())
        self.assertEqual([message["role"] for message in messages], ["system", "user"])

    def test_missing_prompt(self):
        with self.assertRaises(PromptNotFound):
            load_prompt_text("extract_v999")


class OpenRouterClientTests(unittest.TestCase):
    def payload(self, content="{}", model="test/model", prompt=10, completion=5):
        return json.dumps({
            "model": model,
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
        }).encode("utf-8")

    def test_missing_key(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            with self.assertRaises(ExtractionError) as raised:
                OpenRouterClient(api_key=None, model="test/model")
        self.assertIn("OPENROUTER_API_KEY", str(raised.exception))

    def test_missing_model(self):
        with self.assertRaises(ExtractionError) as raised:
            OpenRouterClient(api_key="key", model="")
        self.assertIn("TIMELINE_EXTRACTION_MODEL", str(raised.exception))

    def test_request_shape_and_response(self):
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}
            captured["body"] = json.loads(request.data)
            return self.payload("hello")

        client = OpenRouterClient(api_key="secret", model="test/model",
                                  base_url="https://example.test/api/v1",
                                  temperature=0.0, max_tokens=123, opener=opener)
        response = client.complete([{"role": "user", "content": "hi"}], {"type": "object"}, "artifact_extraction")

        self.assertEqual(captured["url"], "https://example.test/api/v1/chat/completions")
        self.assertEqual(captured["headers"]["authorization"], "Bearer secret")
        self.assertEqual(captured["body"]["model"], "test/model")
        self.assertEqual(captured["body"]["temperature"], 0.0)
        self.assertEqual(captured["body"]["max_tokens"], 123)
        self.assertEqual(captured["body"]["response_format"]["json_schema"]["name"], "artifact_extraction")
        self.assertEqual(response.content, "hello")
        self.assertEqual((response.input_tokens, response.output_tokens), (10, 5))

    def test_retries_rate_limits(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    request.full_url, 429, "slow down", {"Retry-After": "0"}, None)
            return self.payload("ok")

        sleeps = []
        client = OpenRouterClient(api_key="key", model="test/model",
                                  opener=opener, sleeper=sleeps.append)
        self.assertEqual(client.complete([], {}, "s").content, "ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [0.0])

    def test_no_retry_on_auth_error(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            raise urllib.error.HTTPError(
                request.full_url, 401, "unauthorized", {}, None)

        client = OpenRouterClient(api_key="key", model="test/model", opener=opener)
        with self.assertRaises(ExtractionError) as raised:
            client.complete([], {}, "s")
        self.assertIn("401", str(raised.exception))
        self.assertIn("unauthorized", str(raised.exception))
        self.assertNotIn("Bearer", str(raised.exception))  # never echo the secret
        self.assertEqual(len(calls), 1)

    def test_empty_choices(self):
        client = OpenRouterClient(
            api_key="key", model="test/model",
            opener=lambda request, timeout: b'{"choices": []}',
        )
        with self.assertRaises(ExtractionError) as raised:
            client.complete([], {}, "s")
        self.assertIn("no choices", str(raised.exception))

    def test_non_json_body(self):
        client = OpenRouterClient(
            api_key="key", model="test/model",
            opener=lambda request, timeout: b"<html>oops</html>",
        )
        with self.assertRaises(ExtractionError) as raised:
            client.complete([], {}, "s")
        self.assertIn("invalid JSON", str(raised.exception))

    def test_dropped_connection_is_an_extraction_error(self):
        for error in (ConnectionResetError("reset by peer"), http.client.RemoteDisconnected("closed"),
                      http.client.IncompleteRead(b"{")):
            def opener(request, timeout, error=error):
                raise error

            client = OpenRouterClient(api_key="key", model="test/model", opener=opener)
            with self.assertRaises(ExtractionError) as raised:
                client.complete([], {}, "s")
            self.assertIn("connection failed", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
