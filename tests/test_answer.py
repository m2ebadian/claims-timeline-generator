# Issue #16: questions answered from a case's passages. No model or Pinecone calls: both are fakes.

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from test_verification import CASE, LETTER, LETTER_HIT, NOTE_HIT, Model

from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.verification.answer import NOT_ANSWERED, answer_question

QUESTION = "When was the tow paid?"
QUOTE = "Payment of $500.00 was issued on March 4, 2026 to Capital City Towing."


def reply(answered=True, chunk_id="chunk-letter-0", excerpt=QUOTE, answer="The tow was paid $500.00 on March 4, 2026."):
    return json.dumps({"answered": answered, "answer": answer, "chunk_id": chunk_id, "excerpt": excerpt})


def search_with(*hits):
    calls = []

    def search(query, top_k):
        calls.append((query, top_k))
        return list(hits)
    search.calls = calls
    return search


class AnswerTests(unittest.TestCase):
    def test_answer_with_a_checked_quote(self):
        model = Model(reply())
        result = answer_question(CASE, QUESTION, search_with(LETTER_HIT, NOTE_HIT), model)
        self.assertTrue(result.answered)
        self.assertEqual(result.answer, "The tow was paid $500.00 on March 4, 2026.")
        self.assertEqual(result.filename, "art-letter.txt")
        start = LETTER.index(QUOTE)
        self.assertEqual((result.evidence.char_start, result.evidence.char_end), (start, start + len(QUOTE)))
        self.assertEqual(result.passages, 2)
        self.assertIn("[chunk-letter-0] art-letter.txt", model.calls[0][1]["content"])

    def test_made_up_quote_is_not_shown(self):
        result = answer_question(CASE, QUESTION, search_with(LETTER_HIT), Model(reply(excerpt="Paid on March 5.")))
        self.assertFalse(result.answered)
        self.assertTrue(result.model_said_answered)
        self.assertEqual(result.answer, NOT_ANSWERED)
        self.assertIsNone(result.evidence)

    def test_quote_from_another_passage_is_not_shown(self):
        result = answer_question(CASE, QUESTION, search_with(LETTER_HIT, NOTE_HIT), Model(reply(chunk_id="chunk-note-0")))
        self.assertFalse(result.answered)

    def test_model_says_not_answered(self):
        result = answer_question(CASE, "Who was the witness?", search_with(LETTER_HIT),
                                 Model(reply(answered=False, chunk_id=None, excerpt=None, answer="No.")))
        self.assertFalse(result.answered)
        self.assertFalse(result.model_said_answered)

    def test_no_passages_means_no_model_call(self):
        model = Model()
        result = answer_question(CASE, QUESTION, search_with(), model)
        self.assertFalse(result.answered)
        self.assertEqual(model.calls, [])

    def test_hits_from_another_case_are_dropped(self):
        other = LETTER_HIT.__class__(**{**LETTER_HIT.__dict__, "case_id": "case-other"})
        model = Model()
        self.assertFalse(answer_question(CASE, QUESTION, search_with(other), model).answered)
        self.assertEqual(model.calls, [])

    def stale(self, **fields):  # a hit Pinecone still holds but the current case no longer has
        return LETTER_HIT.__class__(**{**LETTER_HIT.__dict__, "chunk_id": "chunk-stale", **fields})

    def assert_never_sent(self, model, text="STALE"):
        for messages in model.calls:
            self.assertFalse(any(text in m["content"] for m in messages))

    def test_removed_or_excluded_document_is_never_sent(self):
        gone = self.stale(artifact_id="art-removed", char_start=0, char_end=11, text="STALE text.")
        excluded_note = NOTE_HIT  # a real hit, but this case no longer includes the note
        letter_only = CASE.model_copy(update={"artifacts": CASE.artifacts[:1]})
        model = Model()
        result = answer_question(letter_only, QUESTION, search_with(gone, excluded_note), model)
        self.assertEqual((result.answered, result.passages, result.answer), (False, 0, NOT_ANSWERED))
        self.assertEqual(model.calls, [])

    def test_changed_text_under_the_same_artifact_id_is_dropped(self):
        old = "Payment of $450.00 was issued on March 4, 2026 STALE"  # the letter before it was replaced
        model = Model()
        result = answer_question(CASE, QUESTION, search_with(self.stale(text=old, char_end=LETTER_HIT.char_start + len(old))), model)
        self.assertFalse(result.answered)
        self.assertEqual(model.calls, [])

    def test_invalid_offsets_are_dropped(self):
        tail = LETTER[LETTER_HIT.char_start:]
        bad = [
            self.stale(char_start=-len(tail), char_end=len(LETTER), text=tail),  # slicing would accept it
            self.stale(char_end=len(LETTER) + 50),  # past the end: slicing clamps it to the same text
            self.stale(char_start=LETTER_HIT.char_end, char_end=LETTER_HIT.char_start, text=""),  # reversed, empty
        ]
        for hit in bad:
            model = Model()
            self.assertEqual(answer_question(CASE, QUESTION, search_with(hit), model).passages, 0, hit)
            self.assertEqual(model.calls, [])

    def test_mixed_hits_keep_only_the_valid_ones(self):
        stale_hits = [
            self.stale(artifact_id="art-removed", char_start=0, char_end=11, text="STALE text."),
            self.stale(chunk_id="chunk-old", text="STALE " + LETTER_HIT.text[6:]),
            self.stale(chunk_id="chunk-far", char_end=len(LETTER) + 1),
        ]
        model = Model(reply())
        result = answer_question(CASE, QUESTION, search_with(stale_hits[0], LETTER_HIT, *stale_hits[1:]), model)
        self.assertTrue(result.answered)
        self.assertEqual(result.passages, 1)
        self.assertEqual(len(model.calls), 1)
        sent = model.calls[0][1]["content"]
        self.assertIn("[chunk-letter-0]", sent)
        for chunk_id in ("chunk-stale", "chunk-old", "chunk-far"):
            self.assertNotIn(chunk_id, sent)
        self.assert_never_sent(model)

    def test_cache_key_ignores_stale_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = ExtractionCache(Path(tmp))
            answer_question(CASE, QUESTION, search_with(LETTER_HIT), Model(reply()), cache)
            gone = self.stale(artifact_id="art-removed", char_start=0, char_end=11, text="STALE text.")
            again = answer_question(CASE, QUESTION, search_with(LETTER_HIT, gone), Model(), cache)
        self.assertTrue(again.cached)  # the stale hit didn't change the key, so no paid miss

    def test_empty_or_long_question_is_refused(self):
        with self.assertRaises(ValueError):
            answer_question(CASE, "   ", search_with(LETTER_HIT), Model())
        with self.assertRaises(ValueError):
            answer_question(CASE, "x" * 501, search_with(LETTER_HIT), Model())

    def test_answer_is_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = ExtractionCache(Path(tmp))
            first = answer_question(CASE, QUESTION, search_with(LETTER_HIT), Model(reply()), cache)
            again = answer_question(CASE, QUESTION, search_with(LETTER_HIT), Model(), cache)
        self.assertFalse(first.cached)
        self.assertTrue(again.cached)
        self.assertTrue(again.answered)


class FreshnessHelperTests(unittest.TestCase):
    def test_wait_until_indexed(self):
        from timeline_pipeline.verification.answer import case_fingerprint, wait_until_indexed
        reads, slept = [], []

        def load(case_id):
            reads.append(case_id)
            if len(reads) == 1:
                raise RuntimeError("incomplete")
            return CASE
        self.assertTrue(wait_until_indexed(load, CASE.case_id, case_fingerprint(CASE), sleeper=slept.append))
        self.assertEqual((len(reads), slept), (2, [2.0]))
        slept.clear()
        self.assertFalse(wait_until_indexed(lambda _: CASE, CASE.case_id, "other", sleeper=slept.append))
        self.assertEqual(slept, [2.0, 2.0])  # 3 reads, no sleep after the last

    def test_retry_when_empty(self):
        from timeline_pipeline.verification.answer import retry_when_empty
        calls, slept = [], []

        def search(query, top_k):
            calls.append(query)
            return []
        self.assertEqual(retry_when_empty(search, sleeper=slept.append)("q", 5), [])
        self.assertEqual((len(calls), slept), (3, [2.0, 2.0]))

    def test_cache_hit_does_not_depend_on_passage_order(self):
        other = LETTER_HIT.__class__(chunk_id="chunk-z", artifact_id=LETTER_HIT.artifact_id,
                                     case_id=LETTER_HIT.case_id, char_start=0, char_end=5, text=LETTER[:5])
        with tempfile.TemporaryDirectory() as folder:
            cache = ExtractionCache(Path(folder))
            answer_question(CASE, QUESTION, search_with(LETTER_HIT, other), Model(reply()), cache)
            again = answer_question(CASE, QUESTION, search_with(other, LETTER_HIT), Model(), cache)
        self.assertTrue(again.cached)


class FakeStore:
    def __init__(self, hits):
        self.hits, self.saved = hits, []

    def search(self, case_id, query, top_k):
        return list(self.hits) if self.saved or self.hits_before_save else []

    hits_before_save = True

    def save(self, case):
        self.saved.append(case.case_id)
        self.copy = case
        self.loads = 0

    def load(self, case_id):  # Pinecone's copy: lags `stale_reads` reads behind a save
        self.loads += 1
        if self.loads <= self.stale_reads:
            raise RuntimeError("incomplete read")
        return self.copy

    stale_reads = 0


class AskEndpointTests(unittest.TestCase):
    def setUp(self):
        from backend import api, storage
        self.api, self.storage = api, storage
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target, value in ((storage, ("STORAGE_DIR", Path(tmp.name))),):
            p = mock.patch.object(target, *value)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(api.app)
        case_id = self.client.post("/cases").json()["case_id"]
        self.client.post(f"/cases/{case_id}/artifacts", files=[("files", ("letter.txt", LETTER.encode(), "text/plain"))])
        self.case_id = case_id
        record = storage.load_record(case_id)
        art = record.case.artifacts[0]
        start = LETTER.index("Payment")
        self.hit = LETTER_HIT.__class__(chunk_id="chunk-a", artifact_id=art.artifact_id, case_id=case_id,
                                        char_start=start, char_end=len(LETTER), text=LETTER[start:])

    def ask(self, store, model, question=QUESTION):
        self.slept = []
        with mock.patch.object(self.api, "make_case_store", return_value=store), \
                mock.patch.object(self.api, "make_client", return_value=model), \
                mock.patch.object(self.api, "make_cache", return_value=None), \
                mock.patch.object(self.api, "index_sleeper", self.slept.append):
            return self.client.post(f"/cases/{self.case_id}/ask", json={"question": question})

    def test_waits_for_pinecone_after_a_reindex(self):
        store = FakeStore([self.hit])
        store.stale_reads = 2  # the first two reads after the save miss the new copy
        res = self.ask(store, Model(reply(chunk_id="chunk-a")))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertTrue(res.json()["answered"])
        self.assertEqual((store.loads, self.slept), (3, [2.0, 2.0]))

    def test_empty_search_right_after_a_reindex_is_retried(self):
        class Lagging(FakeStore):
            searches = 0

            def search(self, case_id, query, top_k):
                self.searches += 1
                return [] if self.searches == 1 else list(self.hits)
        store = Lagging([self.hit])
        res = self.ask(store, Model(reply(chunk_id="chunk-a")))
        self.assertTrue(res.json()["answered"])
        self.assertEqual(store.searches, 2)

    def test_no_wait_when_the_case_was_already_indexed(self):
        store = FakeStore([self.hit])
        self.ask(store, Model(reply(chunk_id="chunk-a")))
        store.stale_reads = 99
        self.ask(store, Model(reply(chunk_id="chunk-a")))
        self.assertEqual((store.saved, self.slept), ([self.case_id], []))  # indexed once, no waiting the 2nd time

    def test_a_copy_that_never_matched_is_indexed_again_next_time(self):
        store = FakeStore([self.hit])
        store.stale_reads = 99  # Pinecone never shows the new copy within the wait
        self.assertEqual(self.ask(store, Model(reply(chunk_id="chunk-a"))).status_code, 200)
        self.assertIsNone(self.storage.load_record(self.case_id).indexed_fingerprint)
        store.stale_reads = 0
        self.ask(store, Model(reply(chunk_id="chunk-a")), question="Who was paid?")
        self.assertEqual(store.saved, [self.case_id, self.case_id])  # tried again, and this time it matched
        self.assertIsNotNone(self.storage.load_record(self.case_id).indexed_fingerprint)

    def test_ask_returns_a_checked_answer(self):
        res = self.ask(FakeStore([self.hit]), Model(reply(chunk_id="chunk-a")))
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["answered"])
        self.assertEqual(body["filename"], "letter.txt")
        self.assertEqual(body["evidence"]["excerpt"], QUOTE)

    def test_case_is_indexed_once_then_again_after_a_change(self):
        store = FakeStore([self.hit])
        self.assertTrue(self.ask(store, Model(reply(chunk_id="chunk-a"))).json()["answered"])
        self.assertEqual(store.saved, [self.case_id])
        self.ask(store, Model(reply(chunk_id="chunk-a")), question="Who was paid?")
        self.assertEqual(store.saved, [self.case_id])  # same documents: no second indexing
        self.client.post(f"/cases/{self.case_id}/artifacts", files=[("files", ("note.txt", b"Tow paid.", "text/plain"))])
        self.ask(store, Model(reply(chunk_id="chunk-a")), question="Was the tow paid?")
        self.assertEqual(store.saved, [self.case_id, self.case_id])  # a new document: indexed again

    def test_questions_are_logged_with_their_cost(self):
        store = FakeStore([self.hit])
        self.ask(store, Model(reply(chunk_id="chunk-a")))
        self.ask(store, Model(reply(answered=False, chunk_id=None, excerpt=None, answer="No.")), question="Who?")
        log = self.client.get(f"/cases/{self.case_id}/questions").json()
        self.assertEqual([q["question"] for q in log], [QUESTION, "Who?"])
        self.assertEqual([q["answered"] for q in log], [True, False])
        self.assertEqual(log[0]["model"], "test/model")
        self.assertIn("cost_usd", log[0])
        self.assertEqual(self.client.get("/cases/case-nope/questions").status_code, 404)

    def test_empty_question_is_refused(self):
        self.assertEqual(self.ask(FakeStore([self.hit]), Model(), question="").status_code, 422)

    def test_unknown_case(self):
        self.assertEqual(self.client.post("/cases/case-nope/ask", json={"question": "x"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()


class FingerprintTests(unittest.TestCase):
    def test_changes_with_text_and_documents(self):
        from timeline_pipeline.schema import Case
        from timeline_pipeline.verification.answer import case_fingerprint
        base = case_fingerprint(CASE)
        self.assertEqual(base, case_fingerprint(Case(case_id=CASE.case_id, artifacts=tuple(reversed(CASE.artifacts)))))
        self.assertNotEqual(base, case_fingerprint(Case(case_id=CASE.case_id, artifacts=CASE.artifacts[:1])))


class AskCliTests(unittest.TestCase):
    def run_cli(self, model, *extra):
        import argparse
        import io
        from contextlib import redirect_stdout
        from timeline_pipeline.__main__ import ask_from_args

        class Store:
            def load(self, case_id):
                return CASE

            def search(self, case_id, query, top_k):
                return [LETTER_HIT]
        args = argparse.Namespace(case_id=CASE.case_id, question=QUESTION, model=None, top_k=8, json="--json" in extra)
        out = io.StringIO()
        with redirect_stdout(out):
            with tempfile.TemporaryDirectory() as tmp:  # never the real .cache/
                code = ask_from_args(args, store=Store(), client=model, cache=ExtractionCache(Path(tmp)))
        return code, out.getvalue()

    def test_answered(self):
        code, out = self.run_cli(Model(reply()))
        self.assertEqual(code, 0)
        self.assertIn("From art-letter.txt:", out)
        self.assertIn(QUOTE, out)

    def test_not_answered_exits_1(self):
        code, out = self.run_cli(Model(reply(excerpt="made up")))
        self.assertEqual(code, 1)
        self.assertIn(NOT_ANSWERED, out)

    def test_json_output(self):
        code, out = self.run_cli(Model(reply()), "--json")
        self.assertTrue(json.loads(out)["answered"])


class ScoreAnswersTests(unittest.TestCase):
    def test_outcomes(self):
        from eval.score_answers import KeyQuestion, outcome
        good = {"answered": True, "answer": "Paid on March 4, 2026.", "filename": "letter.txt",
                "evidence": {"excerpt": "Payment of $500.00 was issued on March 4, 2026"}}
        q = KeyQuestion(question="When?", answer_contains=["march 4, 2026", "$500.00"], source_files=["letter.txt"])
        self.assertEqual(outcome(q, good), "correct")
        self.assertEqual(outcome(q, {**good, "filename": "note.txt"}), "wrong")
        self.assertEqual(outcome(q, {**good, "answer": "Paid in May.", "evidence": {"excerpt": "May"}}), "wrong")
        self.assertEqual(outcome(q, {"answered": False}), "missed")
        no = KeyQuestion(question="Lawyer?", answerable=False)
        self.assertEqual(outcome(no, {"answered": False}), "declined")
        self.assertEqual(outcome(no, good), "wrong")

    def test_example_key_loads_and_scores(self):
        from eval.score_answers import QuestionKey, score
        key = QuestionKey.model_validate_json(Path("eval/question_key_example.json").read_text(encoding="utf-8"))
        first = key.cases[0]
        results = {(first.case_id, first.questions[3].question): {"answered": False, "answer": "No."}}
        scored = score(key, results)
        self.assertEqual(scored["asked"], 1)
        self.assertEqual(scored["counts"]["declined"], 1)

    def test_committed_key_loads(self):
        # the reviewed key: 4 cases, 22 questions (18 answerable, 4 unanswerable)
        from eval.score_answers import QuestionKey
        key = QuestionKey.model_validate_json(Path("eval/question_key_20.json").read_text(encoding="utf-8"))
        questions = [q for case in key.cases for q in case.questions]
        self.assertEqual(len(key.cases), 4)
        self.assertEqual(len(questions), 22)
        self.assertEqual(sum(q.answerable for q in questions), 18)
        self.assertEqual(len({case.case_id for case in key.cases}), 4)
        for q in questions:
            self.assertTrue(q.answer_contains or not q.answerable, q.question)
            self.assertFalse(q.answerable and not q.answer_contains, q.question)
