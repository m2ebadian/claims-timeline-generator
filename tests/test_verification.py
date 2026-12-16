# SG-5 verification: doubtful events checked against retrieved passages.
# No model or Pinecone calls: the search and the model are fakes.

import json
import tempfile
import unittest
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMResponse
from timeline_pipeline.run_case import execute_case, prepare_case
from timeline_pipeline.schema import (
    Artifact,
    Case,
    DateBasis,
    DatePrecision,
    EventType,
    Evidence,
    Flag,
    PageRange,
    TimelineEvent,
    VerificationVerdict,
)
from timeline_pipeline.verification.verify import build_query, doubt_reasons, verify_events

CASE_ID = "case-1"
LETTER = "Claim letter dated March 10, 2026.\nPayment of $500.00 was issued on March 4, 2026 to Capital City Towing."
NOTE = "Adjuster note.\nThe tow was paid last week."


@dataclass
class Hit:  # the fields of retrieval.search.SearchHit that verification reads
    chunk_id: str
    artifact_id: str
    case_id: str
    char_start: int
    char_end: int
    text: str
    score: float = 0.9


def artifact(artifact_id, text):
    return Artifact(artifact_id=artifact_id, case_id=CASE_ID, filename=f"{artifact_id}.txt", text=text,
                    pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),))


CASE = Case(case_id=CASE_ID, artifacts=(artifact("art-letter", LETTER), artifact("art-note", NOTE)))
PAID = LETTER.index("Payment")
LETTER_HIT = Hit("chunk-letter-0", "art-letter", CASE_ID, PAID, len(LETTER), LETTER[PAID:])
NOTE_HIT = Hit("chunk-note-0", "art-note", CASE_ID, 0, len(NOTE), NOTE)


def event(confidence=0.4, flags=(Flag.UNVERIFIED,), event_date=None, amounts=None, event_id="evt-1"):
    excerpt = "The tow was paid last week."
    start = NOTE.index(excerpt)
    return TimelineEvent(
        event_id=event_id, event_date=event_date, date_precision=DatePrecision.UNKNOWN if event_date is None
        else DatePrecision.DAY, date_basis=DateBasis.UNKNOWN, date_text="last week", event_type=EventType.PAYMENT,
        summary="The tow was paid.", source="art-note", artifact_date=None, source_excerpt=excerpt,
        evidence=[Evidence(artifact_id="art-note", excerpt=excerpt, page=1, char_start=start,
                           char_end=start + len(excerpt))],
        amounts=amounts, confidence=confidence, flags=list(flags),
    )


class Model:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def complete(self, messages, response_schema, schema_name):
        self.calls.append(messages)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(model=self.model, content=answer if isinstance(answer, str) else json.dumps(answer))


def answer(verdict, chunk_id="chunk-letter-0", excerpt="Payment of $500.00 was issued on March 4, 2026", **extra):
    return {"verdict": verdict, "chunk_id": chunk_id, "excerpt": excerpt, "reason": "test", **extra}


def search(*hits):
    calls = []

    def run(query, top_k):
        calls.append((query, top_k))
        return list(hits)
    run.calls = calls
    return run


class SelectionTests(unittest.TestCase):
    def test_reasons(self):
        self.assertEqual(doubt_reasons(event(confidence=0.8), 0.5), [])
        self.assertEqual(doubt_reasons(event(confidence=0.4), 0.5), ["confidence 0.40 < 0.50"])
        self.assertIn("contradiction", doubt_reasons(event(0.8, (Flag.CONTRADICTION,)), 0.5))
        self.assertIn("ungrounded", doubt_reasons(event(0.8, (Flag.UNGROUNDED,)), 0.5))

    def test_confident_events_cost_nothing(self):
        model, find = Model(), search(LETTER_HIT)
        events, report = verify_events(CASE, [event(confidence=0.8)], find, model)
        self.assertEqual((model.calls, find.calls, report.events_checked), ([], [], 0))
        self.assertEqual(events, [event(confidence=0.8)])

    def test_query_uses_summary_date_wording_and_excerpt(self):
        self.assertEqual(build_query(event()), "The tow was paid. last week The tow was paid last week.")


class VerdictTests(unittest.TestCase):
    def run_one(self, reply, *hits, original=None):
        original = original or event()
        model = Model(reply)
        events, report = verify_events(CASE, [original], search(*(hits or (LETTER_HIT, NOTE_HIT))), model)
        return events[0], report.entries[0], report

    def test_supported(self):
        updated, entry, report = self.run_one(answer("supported"))
        self.assertEqual(entry.verdict, VerificationVerdict.SUPPORTED)
        self.assertTrue(entry.answer_checked)
        self.assertNotIn(Flag.UNVERIFIED, updated.flags)
        self.assertEqual(updated.confidence, 0.5)
        added = updated.evidence[-1]
        self.assertEqual((added.artifact_id, LETTER[added.char_start:added.char_end]),
                         ("art-letter", "Payment of $500.00 was issued on March 4, 2026"))
        self.assertEqual(len(updated.evidence), 2)  # the original evidence is kept
        self.assertEqual(report.supported, 1)

    def test_missing_values_are_filled_in_without_a_contradiction(self):
        updated, entry, report = self.run_one(answer("corrected", corrected_event_date="2026-03-04",
                                                     corrected_amounts=["$500.00"]))
        self.assertEqual(entry.verdict, VerificationVerdict.CORRECTED)
        self.assertEqual(updated.event_date, date(2026, 3, 4))
        self.assertEqual(updated.date_precision, DatePrecision.DAY)
        self.assertEqual(updated.date_basis, DateBasis.CROSS_ARTIFACT)  # dated by another document
        self.assertEqual(updated.amounts, ["$500.00"])
        self.assertEqual(updated.conflicts, [])  # nothing disagreed: the event had no date or amount
        self.assertNotIn(Flag.CONTRADICTION, updated.flags)
        self.assertNotIn(Flag.UNVERIFIED, updated.flags)
        self.assertIn("event_date: filled in as 2026-03-04 from the passage (was missing)", entry.changes)
        self.assertEqual(report.corrected, 1)
        self.assertEqual(updated.confidence, 0.5)  # filled in from a passage: same +0.1 as supported
        self.assertIn("confidence 0.40 -> 0.50", entry.changes)

    def test_a_real_disagreement_keeps_the_old_value_in_conflicts(self):
        original = event(event_date=date(2026, 3, 9), amounts=["$450.00"])
        updated, entry, _ = self.run_one(answer("corrected", corrected_event_date="2026-03-04",
                                                corrected_amounts=["$500.00"]), original=original)
        self.assertEqual(updated.event_date, date(2026, 3, 4))
        attributes = {c.attribute: c.values for c in updated.conflicts}
        self.assertEqual(attributes["event_date"], ["2026-03-09", "2026-03-04"])
        self.assertEqual(attributes["amounts"], ["$450.00", "$500.00"])
        self.assertIn(Flag.CONTRADICTION, updated.flags)

    def test_corrected_to_the_same_values_counts_as_supported(self):
        original = event(event_date=date(2026, 3, 4))
        updated, entry, _ = self.run_one(answer("corrected", corrected_event_date="2026-03-04"), original=original)
        self.assertEqual(entry.verdict, VerificationVerdict.SUPPORTED)
        self.assertEqual(updated.conflicts, [])

    def test_unsupported_lowers_confidence_and_keeps_the_event(self):
        updated, entry, report = self.run_one(answer("unsupported", chunk_id=None, excerpt=None))
        self.assertEqual(entry.verdict, VerificationVerdict.UNSUPPORTED)
        self.assertIn(Flag.UNVERIFIED, updated.flags)
        self.assertEqual(updated.confidence, 0.2)
        self.assertEqual(updated.evidence, event().evidence)
        self.assertEqual(report.unsupported, 1)

    def test_made_up_excerpt_counts_as_unsupported(self):
        updated, entry, _ = self.run_one(answer("supported", excerpt="The shop was paid $500 in cash."))
        self.assertEqual(entry.model_verdict, VerificationVerdict.SUPPORTED)
        self.assertEqual(entry.verdict, VerificationVerdict.UNSUPPORTED)
        self.assertFalse(entry.answer_checked)
        self.assertIn(Flag.UNVERIFIED, updated.flags)

    def test_unknown_chunk_id_counts_as_unsupported(self):
        _, entry, _ = self.run_one(answer("supported", chunk_id="chunk-from-somewhere-else"))
        self.assertEqual(entry.verdict, VerificationVerdict.UNSUPPORTED)

    def test_hits_from_another_case_are_ignored(self):
        stray = Hit("chunk-x", "art-letter", "case-other", PAID, len(LETTER), LETTER[PAID:])
        _, entry, _ = self.run_one(answer("supported", chunk_id="chunk-x"), stray)
        self.assertEqual(entry.status, "failed")
        self.assertIn("no usable passages (1 found", entry.error)

    def test_invalid_answer_is_retried_once(self):
        model = Model("not json", answer("supported"))
        events, report = verify_events(CASE, [event()], search(LETTER_HIT), model)
        self.assertEqual(len(model.calls), 2)
        self.assertIn("failed validation", model.calls[1][-1]["content"])
        self.assertEqual(report.supported, 1)

    def test_model_error_leaves_the_event_alone(self):
        model = Model(ExtractionError("OpenRouter HTTP 402: requires more credits"))
        events, report = verify_events(CASE, [event()], search(LETTER_HIT), model)
        self.assertEqual(events, [event()])
        self.assertEqual((report.failed, report.entries[0].status), (1, "failed"))
        self.assertIn("402", report.entries[0].error)

    def test_dropped_model_connection_leaves_the_event_alone(self):
        from timeline_pipeline.extraction.client import OpenRouterClient

        def opener(request, timeout):
            raise ConnectionResetError("reset by peer")

        client = OpenRouterClient(api_key="key", model="test/model", opener=opener)
        events, report = verify_events(CASE, [event()], search(LETTER_HIT), client)
        self.assertEqual(events, [event()])
        self.assertEqual((report.failed, report.entries[0].status), (1, "failed"))
        self.assertIn("ConnectionResetError", report.entries[0].error)

    def test_search_error_leaves_the_event_alone(self):
        def broken(query, top_k):
            raise ConnectionError("pinecone down")
        events, report = verify_events(CASE, [event()], broken, Model())
        self.assertEqual(events, [event()])
        self.assertIn("pinecone down", report.entries[0].error)

    def test_answers_are_cached(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = ExtractionCache(Path(folder))
            first = Model(answer("supported"))
            verify_events(CASE, [event()], search(LETTER_HIT), first, cache)
            again = Model()
            _, report = verify_events(CASE, [event()], search(LETTER_HIT), again, cache)
        self.assertEqual(again.calls, [])
        self.assertTrue(report.entries[0].cached)
        self.assertEqual(report.supported, 1)

    def test_a_disagreement_gets_no_confidence_bonus(self):
        original = event(event_date=date(2026, 3, 9))
        updated, _, _ = self.run_one(answer("corrected", corrected_event_date="2026-03-04"), original=original)
        self.assertEqual(updated.confidence, 0.4)

    def test_cache_hit_does_not_depend_on_passage_order(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = ExtractionCache(Path(folder))
            verify_events(CASE, [event()], search(LETTER_HIT, NOTE_HIT), Model(answer("supported")), cache)
            again = Model()
            _, report = verify_events(CASE, [event()], search(NOTE_HIT, LETTER_HIT), again, cache)
        self.assertEqual(again.calls, [])
        self.assertTrue(report.entries[0].cached)

    def test_answers_cached_under_the_old_key_still_hit(self):
        from timeline_pipeline.verification.verify import SCHEMA_NAME, build_messages
        from timeline_pipeline.schema import VerifierAnswer
        with tempfile.TemporaryDirectory() as folder:
            cache = ExtractionCache(Path(folder))
            model = Model(answer("supported"))
            sent = build_messages(event(), [NOTE_HIT, LETTER_HIT], CASE)  # search order, as before the fix
            old_key = cache.key(messages=sent, schema=VerifierAnswer.model_json_schema(), schema_name=SCHEMA_NAME,
                                model=model.model, prompt_version="verify_v1", temperature=model.temperature,
                                max_tokens=model.max_tokens)
            cache.put(old_key, model.complete(sent, None, SCHEMA_NAME), "verify_v1")
            again = Model()
            _, report = verify_events(CASE, [event()], search(NOTE_HIT, LETTER_HIT), again, cache)
        self.assertEqual(again.calls, [])
        self.assertTrue(report.entries[0].cached)

    def test_prompt_shows_passages_with_their_chunk_ids(self):
        model = Model(answer("supported"))
        verify_events(CASE, [event()], search(LETTER_HIT), model)
        system, user = model.calls[0][0]["content"], model.calls[0][1]["content"]
        self.assertIn("verify_v1", system)
        self.assertIn("[chunk-letter-0] art-letter.txt", user)
        self.assertIn("date: unknown", user)


class MemoryStore:  # stands in for Pinecone
    def __init__(self):
        self.saved = {}
        self.searches = []

    def save(self, case):
        self.saved[case.case_id] = case

    def load(self, case_id):
        return self.saved[case_id]

    def search(self, case_id, query, top_k):
        self.searches.append(query)
        case = self.saved[case_id]
        return [Hit(f"chunk-{a.artifact_id}", a.artifact_id, case_id, 0, len(a.text), a.text) for a in case.artifacts]


class PipelineModel(Model):
    def complete(self, messages, response_schema, schema_name):
        self.calls.append(messages)
        if schema_name == "verifier_answer":
            return LLMResponse(model=self.model, content=json.dumps(
                answer("supported", chunk_id=self.chunk_id, excerpt="Tow paid on March 4, 2026.")), cost_usd=0.001)
        return LLMResponse(model=self.model, cost_usd=0.002, content=json.dumps({
            "artifact_date": None,
            "events": [{"summary": "Tow paid.", "event_type": "payment", "date_text": None, "event_date": None,
                        "date_precision": "unknown", "date_basis": "unknown", "excerpt": "Tow paid on March 4, 2026."}],
        }))


class PipelineTests(unittest.TestCase):
    def test_verify_runs_after_assembly_and_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "claim").mkdir()
            (root / "claim" / "note.txt").write_text("Tow paid on March 4, 2026.", encoding="utf-8")
            store, model = MemoryStore(), PipelineModel()
            prepared = prepare_case(root / "claim", batch_key="t", case_key="claim", client=model,
                                    cache=ExtractionCache(root / "cache"), case_store=store, verify=True)
            model.chunk_id = f"chunk-{prepared.case.artifacts[0].artifact_id}"
            run = execute_case(prepared)

        self.assertEqual(run.run_report.text_source, "files")  # verify alone doesn't change what is extracted
        self.assertIn(prepared.case.case_id, store.saved)  # indexed so it could be searched
        verification = run.run_report.verification
        self.assertEqual((verification["events_checked"], verification["supported"]), (1, 1))
        self.assertEqual(run.run_report.llm_calls, 2)  # extraction + verification, both metered
        self.assertAlmostEqual(run.run_report.cost_usd, 0.003)
        self.assertNotIn(Flag.UNVERIFIED, run.timeline.events[0].flags)
        self.assertIn("verified: 1 checked (1 supported", run.summary)

    def test_off_by_default(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "claim").mkdir()
            (root / "claim" / "note.txt").write_text("Tow paid on March 4, 2026.", encoding="utf-8")
            model = PipelineModel()
            run = execute_case(prepare_case(root / "claim", batch_key="t", case_key="claim", client=model,
                                            cache=ExtractionCache(root / "cache")))
        self.assertIsNone(run.run_report.verification)
        self.assertEqual(run.run_report.llm_calls, 1)


if __name__ == "__main__":
    unittest.main()


class FakeReranker:
    model = "test/rerank"

    def __init__(self, order=None, error=None):
        self.order, self.error, self.calls = order, error, []

    def rerank(self, query, documents, top_n):
        from timeline_pipeline.retrieval.rerank import RerankResult
        self.calls.append((query, documents, top_n))
        if self.error:
            raise self.error
        return [RerankResult(index=i, score=1.0 - n / 10) for n, i in enumerate(self.order)][:top_n]


class RerankTests(unittest.TestCase):
    def test_reranker_picks_the_passages_from_more_candidates(self):
        find = search(NOTE_HIT, LETTER_HIT)
        reranker = FakeReranker(order=[1])  # the letter is the relevant one
        model = Model(answer("supported"))
        _, report = verify_events(CASE, [event()], find, model, top_k=5, reranker=reranker, candidates=20)

        self.assertEqual(find.calls[0][1], 20)  # searched 20 candidates, not top_k
        self.assertEqual(reranker.calls[0][2], 5)
        entry = report.entries[0]
        self.assertTrue(entry.reranked)
        self.assertEqual([p.chunk_id for p in entry.passages], ["chunk-letter-0"])
        self.assertEqual(entry.passages[0].rerank_score, 1.0)
        self.assertEqual((report.rerank_model, report.rerank_candidates), ("test/rerank", 20))
        self.assertNotIn("[chunk-note-0]", model.calls[0][1]["content"])  # only the reranked passage is shown

    def test_reranker_error_falls_back_to_search_order(self):
        reranker = FakeReranker(error=RuntimeError("rerank down"))
        _, report = verify_events(CASE, [event()], search(LETTER_HIT, NOTE_HIT), Model(answer("supported")),
                                  top_k=1, reranker=reranker)
        entry = report.entries[0]
        self.assertFalse(entry.reranked)
        self.assertIn("rerank down", entry.rerank_error)
        self.assertEqual([p.chunk_id for p in entry.passages], ["chunk-letter-0"])
        self.assertEqual(entry.verdict, VerificationVerdict.SUPPORTED)

    def test_openrouter_reranker_request_and_parsing(self):
        from timeline_pipeline.retrieval.rerank import OpenRouterReranker
        sent = []

        def opener(request, timeout):
            sent.append((request.full_url, json.loads(request.data), request.headers["Authorization"]))
            return json.dumps({"results": [{"index": 0, "relevance_score": 0.2},
                                           {"index": 1, "relevance_score": 0.9}]}).encode()

        reranker = OpenRouterReranker(model="mongodb/rerank-2.5-lite", api_key="sk-x", opener=opener,
                                      base_url="https://example.test/api/v1")
        results = reranker.rerank("tow paid", ["a", "b"], 2)
        self.assertEqual([(r.index, r.score) for r in results], [(1, 0.9), (0, 0.2)])
        url, body, auth = sent[0]
        self.assertEqual(url, "https://example.test/api/v1/rerank")
        self.assertEqual(body, {"model": "mongodb/rerank-2.5-lite", "query": "tow paid", "documents": ["a", "b"],
                                "top_n": 2})
        self.assertEqual(auth, "Bearer sk-x")

    def test_malformed_rerank_answer_is_an_error(self):
        from timeline_pipeline.retrieval.errors import RetrievalError
        from timeline_pipeline.retrieval.rerank import OpenRouterReranker
        reranker = OpenRouterReranker(model="m", api_key="k", opener=lambda r, t: b'{"results": [{"index": 7}]}')
        with self.assertRaises(RetrievalError):
            reranker.rerank("q", ["a"], 1)

    def test_missing_rerank_model_stops_before_any_model_call(self):
        from unittest import mock
        from timeline_pipeline.retrieval.errors import RetrievalError
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "claim").mkdir()
            (root / "claim" / "note.txt").write_text("Tow paid on March 4, 2026.", encoding="utf-8")
            model = PipelineModel()
            with mock.patch("timeline_pipeline.config.RERANK_MODEL", "unset"):
                with self.assertRaises(RetrievalError):
                    prepare_case(root / "claim", batch_key="t", case_key="claim", client=model,
                                 cache=ExtractionCache(root / "cache"), case_store=MemoryStore(), verify=True,
                                 rerank=True)
        self.assertEqual(model.calls, [])


class SecondMergeTests(unittest.TestCase):
    # after verification: a copy whose date was just filled in joins the one dated event like it
    def dated_original(self, event_id="evt-orig", source="art-letter", amounts=None, event_date=date(2026, 3, 4)):
        e = event(event_id=event_id, event_date=event_date, amounts=amounts)
        excerpt = "Payment of $500.00 was issued on March 4, 2026"
        return e.model_copy(update={"source": source, "source_excerpt": excerpt, "flags": [Flag.UNVERIFIED],
                                    "date_basis": DateBasis.EXPLICIT, "confidence": 0.8,
                                    "evidence": [Evidence(artifact_id=source, excerpt=excerpt)]})

    def test_verify_events_merges_the_copy_it_dated(self):
        original = self.dated_original()
        events, report = verify_events(CASE, [original, event()], search(LETTER_HIT),
                                       Model(answer("corrected", corrected_event_date="2026-03-04")))
        (kept,) = events
        self.assertEqual(kept.event_id, "evt-orig")
        self.assertEqual({e.artifact_id for e in kept.evidence}, {"art-letter", "art-note"})  # nothing lost
        self.assertIn(Flag.MERGED_DUPLICATE, kept.flags)
        self.assertNotIn(Flag.UNVERIFIED, kept.flags)  # the copy was checked against the documents
        (merged,) = report.merged_after_verification
        self.assertEqual((merged.event_id, merged.merged_event_id), ("evt-orig", "evt-1"))

    def test_two_possible_originals_merge_nothing(self):
        from timeline_pipeline.verification.verify import merge_dated_copies
        copy = event(event_date=date(2026, 3, 4))
        others = [self.dated_original("evt-a", "art-letter"), self.dated_original("evt-b", "art-other")]
        events, merges = merge_dated_copies(others + [copy], {"evt-1"})
        self.assertEqual((len(events), merges), (3, []))

    def test_same_source_or_other_amounts_merge_nothing(self):
        from timeline_pipeline.verification.verify import merge_dated_copies
        copy = event(event_date=date(2026, 3, 4), amounts=["$500.00"])
        same_source = self.dated_original(source="art-note")
        self.assertEqual(merge_dated_copies([same_source, copy], {"evt-1"})[1], [])
        other_amount = self.dated_original(amounts=["$650.00"])
        self.assertEqual(merge_dated_copies([other_amount, copy], {"evt-1"})[1], [])

    def test_only_events_verification_dated_are_merged(self):
        from timeline_pipeline.verification.verify import merge_dated_copies
        copy = event(event_date=date(2026, 3, 4))
        self.assertEqual(merge_dated_copies([self.dated_original(), copy], set())[1], [])


class SecondMergeLinkTests(unittest.TestCase):
    def test_event_links_follow_the_merge(self):
        from test_auto_links_and_folding import assemble, explicit, undated
        from timeline_pipeline.run_case import verify_timeline
        dated = "Inspection INSP-001-A was performed on January 16, 2026."
        copy = "Inspection INSP-001-A took place."
        assembled = assemble({
            "art-a": (dated, [explicit(dated, "Inspection INSP-001-A performed.", "inspection", "2026-01-16")]),
            "art-b": (copy, [undated(copy, "Inspection INSP-001-A took place.", "inspection")]),
        })
        case_artifacts = {"art-a": dated, "art-b": copy}
        hit = Hit("chunk-a", "art-a", "case-1", 0, len(dated), dated)
        reply = answer("corrected", chunk_id="chunk-a", excerpt=dated, corrected_event_date="2026-01-16")

        from timeline_pipeline.schema import Case
        case = Case(case_id="case-1", artifacts=tuple(
            artifact(a, t).model_copy(update={"case_id": "case-1"}) for a, t in case_artifacts.items()))
        result, report = verify_timeline(case, assembled, search(hit), Model(reply), None)

        (event,) = result.timeline.events
        (link,) = result.report.event_links
        self.assertEqual(link.event_id, event.event_id)
        self.assertEqual(len(link.candidate_indexes), 2)  # both documents' candidates
        self.assertEqual(len(report.merged_after_verification), 1)


PAID_TAIL = LETTER[PAID:]


def stale_hits():  # hits Pinecone may still hold that the current case no longer has, each one marked
    old = "STALE " + PAID_TAIL[6:]  # the letter's earlier text: same artifact id and offsets, other words
    return {
        "removed document": Hit("chunk-stale-gone", "art-removed", CASE_ID, 0, 11, "STALE text."),
        "changed text": Hit("chunk-stale-old", "art-letter", CASE_ID, PAID, PAID + len(old), old),
        "negative start": Hit("chunk-stale-neg", "art-letter", CASE_ID, -len(PAID_TAIL), len(LETTER), PAID_TAIL),
        "end past the text": Hit("chunk-stale-far", "art-letter", CASE_ID, PAID, len(LETTER) + 50, PAID_TAIL),
        "reversed span": Hit("chunk-stale-rev", "art-letter", CASE_ID, len(LETTER), PAID, ""),
    }


class StalePassageTests(unittest.TestCase):
    def assert_nothing_stale_sent(self, model):
        for messages in model.calls:
            for message in messages:
                self.assertNotIn("STALE", message["content"])
                self.assertNotIn("chunk-stale", message["content"])

    def test_each_stale_passage_reaches_neither_reranker_nor_model(self):
        for name, hit in stale_hits().items():
            for reranker in (None, FakeReranker(order=[0])):
                with self.subTest(name, reranker=reranker is not None):
                    model = Model()
                    events, report = verify_events(CASE, [event()], search(hit), model, reranker=reranker)
                    self.assertEqual(events, [event()])  # the event is kept exactly as it was
                    entry = report.entries[0]
                    self.assertEqual((entry.status, report.failed, entry.passages), ("failed", 1, []))
                    self.assertIn("no usable passages (1 found", entry.error)
                    self.assertEqual(model.calls, [])
                    if reranker is not None:
                        self.assertEqual(reranker.calls, [])

    def test_excluded_document_is_never_sent(self):
        letter_only = CASE.model_copy(update={"artifacts": CASE.artifacts[:1]})  # the note is excluded now
        model, reranker = Model(), FakeReranker(order=[0])
        events, report = verify_events(letter_only, [event()], search(NOTE_HIT), model, reranker=reranker)
        self.assertEqual(events, [event()])
        self.assertIn("no usable passages", report.entries[0].error)
        self.assertEqual((model.calls, reranker.calls), ([], []))

    def test_all_stale_results_keep_the_event_and_say_so(self):
        hits = list(stale_hits().values())
        model = Model()
        events, report = verify_events(CASE, [event()], search(*hits), model)
        self.assertEqual(events, [event()])
        self.assertEqual(report.entries[0].error,
                         "search returned no usable passages (5 found, none match the case's current documents)")
        self.assertEqual((report.events_checked, report.failed, model.calls), (0, 1, []))

    def test_mixed_results_keep_only_the_valid_passage(self):
        stale = list(stale_hits().values())
        reranker = FakeReranker(order=[0])
        model = Model(answer("supported"))
        updated, report = verify_events(CASE, [event()], search(stale[0], LETTER_HIT, *stale[1:]), model,
                                        reranker=reranker)
        self.assertEqual(reranker.calls[0][1], [LETTER_HIT.text])  # the reranker saw only the valid passage
        entry = report.entries[0]
        self.assertEqual([p.chunk_id for p in entry.passages], ["chunk-letter-0"])
        self.assertEqual(entry.verdict, VerificationVerdict.SUPPORTED)
        self.assertEqual(len(model.calls), 1)
        self.assertIn("[chunk-letter-0]", model.calls[0][1]["content"])
        self.assert_nothing_stale_sent(model)

    def test_stale_results_do_not_change_the_cache_key(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = ExtractionCache(Path(folder))
            verify_events(CASE, [event()], search(LETTER_HIT), Model(answer("supported")), cache)
            again = Model()
            _, report = verify_events(CASE, [event()], search(*stale_hits().values(), LETTER_HIT), again, cache)
        self.assertEqual(again.calls, [])  # same key as the clean search: no paid miss
        self.assertTrue(report.entries[0].cached)
