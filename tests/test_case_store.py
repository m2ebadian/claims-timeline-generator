# The remote-database path: a case saved to Pinecone and rebuilt from it is byte-for-byte the
# ingested case, and the pipeline builds its timeline from that copy. Offline: fake Pinecone.

import json
import math
import os
import re
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from llama_index.core.base.embeddings.base import BaseEmbedding

from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import LLMResponse
from timeline_pipeline.ingest.cases import ingest_case
from timeline_pipeline.retrieval.case_store import (
    namespace_room_warning,
    PineconeCaseStore,
    manifest_id,
    manifest_namespace,
    uncovered_spans,
)
from timeline_pipeline.retrieval.errors import IncompleteCaseError, RetrievalError
from timeline_pipeline.retrieval.search import case_namespace, pinecone_store, search_case
from timeline_pipeline.run_case import prepare_case, prepare_stored_case, execute_case
from timeline_pipeline.schema import Artifact, Case, PageRange, stable_artifact_id, stable_case_id

REPO = Path(__file__).resolve().parents[1]
AUTO_1 = REPO / "reference/test_data/level_1/Auto Claim 1"
PACKET_1 = REPO / "data/v1/level_2_packet_a/Level 2 Claim Packet 1"  # has PDF, DOCX, CSV and JPG
DIMENSIONS = 64


class WordEmbedding(BaseEmbedding):
    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * DIMENSIONS
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[zlib.crc32(word.encode()) % DIMENSIONS] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def _get_text_embedding(self, text: str) -> list[float]:
        return self._vector(text)

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._vector(query)

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._vector(query)


class FakePineconeIndex:
    # the parts of pinecone.Index that PineconeVectorStore and the case store use
    def __init__(self):
        self.namespaces = {}

    def upsert(self, vectors, namespace="", **kwargs):
        records = self.namespaces.setdefault(namespace, {})
        for vector in vectors:
            assert all(value is not None for value in vector["metadata"].values()), "Pinecone rejects nulls"
            records[vector["id"]] = json.loads(json.dumps(vector))  # what goes over the wire
        return SimpleNamespace(errors=None)

    def query(self, vector, top_k, namespace="", filter=None, **kwargs):
        matches = []
        for record in self.namespaces.get(namespace, {}).values():
            if filter and any(record["metadata"].get(k) != (c["$eq"] if isinstance(c, dict) else c)
                              for k, c in filter.items()):
                continue
            score = sum(a * b for a, b in zip(vector, record["values"]))
            matches.append(SimpleNamespace(id=record["id"], score=score, metadata=record["metadata"],
                                           values=record["values"]))
        matches.sort(key=lambda match: -match.score)
        return SimpleNamespace(matches=matches[:top_k])

    def list(self, namespace="", prefix=None):
        ids = list(self.namespaces.get(namespace, {}))
        for start in range(0, len(ids), 7):  # several pages, like Pinecone
            yield [SimpleNamespace(id=i) for i in ids[start:start + 7]]

    def fetch(self, ids, namespace=""):
        records = self.namespaces.get(namespace, {})
        return SimpleNamespace(vectors={
            i: SimpleNamespace(id=i, values=records[i]["values"], metadata=records[i]["metadata"])
            for i in ids if i in records
        })

    def delete(self, ids=None, namespace="", **kwargs):
        for record_id in ids or []:
            self.namespaces.get(namespace, {}).pop(record_id, None)


def make_store(index=None, sleeps=None):
    return PineconeCaseStore(index or FakePineconeIndex(), WordEmbedding(), dimensions=DIMENSIONS,
                             attempts=3, delay=0.5, sleeper=(sleeps.append if sleeps is not None else lambda s: None))


def text_case(case_key: str, files: dict[str, str]) -> Case:
    case_id = stable_case_id("test", case_key)
    return Case(case_id=case_id, artifacts=tuple(
        Artifact(artifact_id=stable_artifact_id(case_id, name), case_id=case_id, filename=name,
                 source_key=name, mime_type="text/plain", text=text,
                 pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),))
        for name, text in files.items()
    ))


class RoundTripTests(unittest.TestCase):
    def assert_round_trip(self, case: Case) -> Case:
        store = make_store()
        store.save(case)
        loaded = store.load(case.case_id)
        self.assertEqual(loaded, case)
        for original, rebuilt in zip(case.artifacts, loaded.artifacts):
            self.assertEqual(rebuilt.text, original.text)  # byte for byte, whitespace included
        return loaded

    def test_level_1_case(self):
        case, _ = ingest_case(AUTO_1, "level_1", "Auto Claim 1", has_header=True,
                              exclude={"README_Level_1_Explicit.txt"})
        self.assert_round_trip(case)

    def test_every_file_type_including_images_waiting_for_ocr(self):
        case, _ = ingest_case(PACKET_1, "level_2_packet_a", "Level 2 Claim Packet 1", has_header=True)
        self.assertTrue(any(a.needs_ocr for a in case.artifacts))
        self.assertTrue(any(len(a.pages) > 1 or a.mime_type == "application/pdf" for a in case.artifacts))
        self.assert_round_trip(case)

    def test_odd_whitespace_and_long_text_survive(self):
        long_text = " ".join(f"Sentence {n} about the claim.\n\n\t" for n in range(400))
        self.assert_round_trip(text_case("odd", {
            "long.txt": long_text,
            "blank.txt": "   \n\n  ",
            "unicode.txt": "Payée 12 €  —  inspected\r\n03/12/2026.  ",
        }))

    def test_uncovered_text_must_be_whitespace(self):
        self.assertEqual(uncovered_spans("ab  cd", [(0, 2), (4, 6)]), [[2, "  "]])
        with self.assertRaises(RetrievalError):
            uncovered_spans("ab xx cd", [(0, 2), (6, 8)])


class StoreBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.index = FakePineconeIndex()
        self.case = text_case("claim", {
            "note.txt": "The adjuster inspected the car on March 3, 2026.",
            "email.txt": "Payment of $8,450 was issued on March 20, 2026.",
        })

    def test_resaving_a_smaller_case_removes_the_old_records(self):
        make_store(self.index).save(self.case)
        smaller = Case(case_id=self.case.case_id, artifacts=self.case.artifacts[:1])
        make_store(self.index).save(smaller)
        self.assertEqual(make_store(self.index).load(self.case.case_id), smaller)
        self.assertEqual(set(self.index.namespaces[manifest_namespace(self.case.case_id)]),
                         {manifest_id(smaller.artifacts[0].artifact_id)})

    def test_saving_twice_gives_the_same_records(self):
        make_store(self.index).save(self.case)
        first = json.dumps(self.index.namespaces, sort_keys=True)
        make_store(self.index).save(self.case)
        self.assertEqual(json.dumps(self.index.namespaces, sort_keys=True), first)

    def test_missing_chunk_is_retried_then_reported(self):
        make_store(self.index).save(self.case)
        chunks = self.index.namespaces[case_namespace(self.case.case_id)]
        chunks.pop(next(iter(chunks)))
        sleeps = []
        with self.assertRaises(IncompleteCaseError):
            make_store(self.index, sleeps).load(self.case.case_id)
        self.assertEqual(sleeps, [0.5, 0.5])  # 3 attempts

    def test_unknown_case(self):
        with self.assertRaisesRegex(IncompleteCaseError, "no stored case"):
            make_store(self.index).load(stable_case_id("test", "never-saved"))

    def test_tampered_chunk_is_refused(self):
        make_store(self.index).save(self.case)
        for record in self.index.namespaces[case_namespace(self.case.case_id)].values():
            node = json.loads(record["metadata"]["_node_content"])
            node["text"] = node["text"].replace("March 3", "March 4")
            record["metadata"]["_node_content"] = json.dumps(node)
        with self.assertRaises(RetrievalError):
            make_store(self.index).load(self.case.case_id)

    def test_other_embedding_model_is_refused(self):
        make_store(self.index).save(self.case)
        for record in self.index.namespaces[manifest_namespace(self.case.case_id)].values():
            record["metadata"]["embedding_model"] = "someone/else"
        with self.assertRaisesRegex(RetrievalError, "re-index"):
            make_store(self.index).load(self.case.case_id)

    def test_search_never_returns_manifests(self):
        make_store(self.index).save(self.case)
        hits = search_case(self.case.case_id, "payment issued", pinecone_store(self.index, self.case.case_id),
                           WordEmbedding(), top_k=10)
        self.assertTrue(hits)
        self.assertTrue(all(hit.chunk_id.startswith("chunk-") for hit in hits))

    def test_delete(self):
        store = make_store(self.index)
        store.save(self.case)
        self.assertGreater(store.delete(self.case.case_id), 2)
        with self.assertRaises(IncompleteCaseError):
            store.load(self.case.case_id)


NOTE = "Inspected on March 3, 2026."


class FakeClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000
    api_key = "sk-or-secret"

    def __init__(self):
        self.documents = []

    def complete(self, messages, response_schema, schema_name):
        self.documents.append(messages[1]["content"])
        return LLMResponse(model=self.model, content=json.dumps({
            "artifact_date": "2026-03-10",
            "events": [{"summary": "Vehicle inspected.", "event_type": "inspection", "date_text": "March 3, 2026",
                        "event_date": "2026-03-03", "date_precision": "day", "date_basis": "explicit",
                        "excerpt": NOTE}],
        }))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.case_dir = self.root / "claim"
        self.case_dir.mkdir()
        (self.case_dir / "note.txt").write_text(NOTE, encoding="utf-8")
        self.index = FakePineconeIndex()

    def run_case(self, **options):
        client = FakeClient()
        prepared = prepare_case(self.case_dir, batch_key="test", case_key="claim", client=client,
                                cache=ExtractionCache(self.root / f"cache-{len(options)}-{id(client)}"), **options)
        return execute_case(prepared), client

    def test_timeline_from_the_database_matches_the_local_run(self):
        local, local_client = self.run_case()
        remote, remote_client = self.run_case(case_store=make_store(self.index))

        self.assertEqual(remote.run_report.text_source, "pinecone")
        self.assertEqual(local.run_report.text_source, "files")
        self.assertEqual(remote_client.documents, local_client.documents)  # the model saw the same text
        strip = lambda t: t.model_dump(exclude={"generated_at"})  # noqa: E731
        self.assertEqual(strip(remote.timeline), strip(local.timeline))
        self.assertEqual(remote.timeline.events[0].evidence[0].char_start, 0)

    def test_stored_case_runs_without_the_files(self):
        local, _ = self.run_case(case_store=make_store(self.index))
        (self.case_dir / "note.txt").unlink()

        client = FakeClient()
        prepared = prepare_stored_case(local.case.case_id, client=client, cache=ExtractionCache(self.root / "c2"),
                                       case_store=make_store(self.index))
        run = execute_case(prepared)
        self.assertEqual(run.run_report.text_source, "pinecone")
        self.assertEqual(run.run_report.status, "complete")
        self.assertEqual([e.summary for e in run.timeline.events], [e.summary for e in local.timeline.events])

    def test_unknown_stored_case_fails_before_any_model_call(self):
        client = FakeClient()
        with self.assertRaises(RetrievalError):
            prepare_stored_case(stable_case_id("test", "nope"), client=client, case_store=make_store(self.index))
        self.assertEqual(client.documents, [])

    def test_database_errors_become_retrieval_errors(self):
        class BrokenStore:
            def save(self, case):
                raise ConnectionError("pinecone down")

            def load(self, case_id):
                raise AssertionError("not reached")

        with self.assertRaisesRegex(RetrievalError, "ConnectionError: pinecone down"):
            self.run_case(case_store=BrokenStore())


# shares no word with any RAG query, so the toy embedding ranks the real note first
FILLER = " ".join(f"Weather log entry {n}: clouds above lake, mild wind, nothing else noted." for n in range(80))
LONG_NOTE = f"Adjuster note written March 10, 2026.\n{FILLER}\n{NOTE}\n{FILLER}"


class RagTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.case_dir = self.root / "claim"
        self.case_dir.mkdir()
        (self.case_dir / "note.txt").write_bytes(LONG_NOTE.encode("utf-8"))  # no \r\n on Windows
        self.index = FakePineconeIndex()

    def test_context_holds_retrieved_passages_and_the_header(self):
        from timeline_pipeline.retrieval.rag import PASSAGE_SEPARATOR, RAG_QUERIES, build_rag_context

        case = text_case("rag", {"note.txt": LONG_NOTE})
        store = make_store(self.index)
        store.save(case)
        # top_k=2: the toy embedding scores the header and the note passage almost the same
        context = build_rag_context(case, lambda q, k: store.search(case.case_id, q, k), top_k=2)

        (view,) = context.view.artifacts
        self.assertEqual(view.artifact_id, case.artifacts[0].artifact_id)
        self.assertLess(len(view.text), len(LONG_NOTE))  # the model doesn't get the whole document
        self.assertIn(NOTE, view.text)  # the inspection search found the inspection
        self.assertTrue(view.text.startswith("Adjuster note written March 10, 2026."))  # header always kept
        self.assertIn(PASSAGE_SEPARATOR.strip(), view.text)
        self.assertEqual(set(context.log()["queries"]), set(RAG_QUERIES))
        # the passage holding the note is traceable to the searches that found it
        (found,) = [p for p in context.passages if NOTE in LONG_NOTE[p.char_start:p.char_end]]
        self.assertTrue(found.queries)
        self.assertTrue(set(found.queries) <= set(RAG_QUERIES))

    def test_rag_run_grounds_evidence_in_the_full_document(self):
        client = FakeClient()
        prepared = prepare_case(self.case_dir, batch_key="test", case_key="claim", client=client,
                                cache=ExtractionCache(self.root / "cache"), case_store=make_store(self.index),
                                rag=True, top_k=1)
        run = execute_case(prepared)

        self.assertEqual(run.run_report.text_source, "pinecone_rag")
        self.assertEqual(len(client.documents), 1)
        self.assertNotIn(FILLER, client.documents[0])  # only passages went to the model
        self.assertIn("[...]", client.documents[0])
        (event,) = run.timeline.events
        evidence = event.evidence[0]
        self.assertEqual(LONG_NOTE[evidence.char_start:evidence.char_end], NOTE)  # offsets in the real text
        self.assertGreater(evidence.char_start, 1000)
        self.assertNotIn("ungrounded", [str(flag.value) for flag in event.flags])
        self.assertTrue(run.run_report.retrieval["passages"])
        self.assertEqual(run.run_report.status, "complete")

    def test_stored_case_rag_run(self):
        local = execute_case(prepare_case(self.case_dir, batch_key="test", case_key="claim", client=FakeClient(),
                                          cache=ExtractionCache(self.root / "c1"), case_store=make_store(self.index)))
        run = execute_case(prepare_stored_case(local.case.case_id, client=FakeClient(), rag=True, top_k=2,
                                               cache=ExtractionCache(self.root / "c2"),
                                               case_store=make_store(self.index)))
        self.assertEqual(run.run_report.text_source, "pinecone_rag")
        self.assertEqual(len(run.timeline.events), 1)

    def test_bad_top_k(self):
        with self.assertRaises(ValueError):
            prepare_case(self.case_dir, batch_key="test", case_key="claim", client=FakeClient(),
                         case_store=make_store(self.index), rag=True, top_k=0)


if __name__ == "__main__":
    unittest.main()


class NotFoundException(Exception):  # the name Pinecone's SDK uses for a 404
    status = 404


class NamespaceIndex(FakePineconeIndex):
    """Adds the namespace calls of Pinecone's SDK 9: delete_namespace and describe_index_stats."""

    def __init__(self, extra_namespaces=0, fail=None):
        super().__init__()
        self.extra, self.fail, self.dropped = extra_namespaces, fail, []

    def delete_namespace(self, *, name):
        if self.fail:
            raise self.fail
        if name not in self.namespaces:
            raise NotFoundException(f"namespace {name} not found")
        del self.namespaces[name]
        self.dropped.append(name)

    def describe_index_stats(self):
        names = {**{f"other-{n}": {} for n in range(self.extra)}, **self.namespaces}
        return SimpleNamespace(namespaces=names)


class NamespaceTests(unittest.TestCase):
    def setUp(self):
        self.case = text_case("claim", {"note.txt": "The adjuster inspected the car on March 3, 2026."})

    def test_drop_frees_both_namespaces(self):
        index = NamespaceIndex()
        make_store(index).save(self.case)
        dropped = make_store(index).drop(self.case.case_id)
        self.assertEqual(dropped, [case_namespace(self.case.case_id), manifest_namespace(self.case.case_id)])
        self.assertEqual(index.namespaces, {})

    def test_drop_skips_a_case_that_was_never_stored(self):
        self.assertEqual(make_store(NamespaceIndex()).drop(self.case.case_id), [])

    def test_drop_raises_other_errors(self):
        with self.assertRaises(ConnectionError):
            make_store(NamespaceIndex(fail=ConnectionError("down"))).drop(self.case.case_id)

    def test_save_warns_near_the_namespace_limit(self):
        with mock.patch.dict(os.environ, {"PINECONE_NAMESPACE_LIMIT": "100"}):
            with self.assertNoLogs("timeline_pipeline.retrieval.case_store", level="WARNING"):
                make_store(NamespaceIndex(extra_namespaces=87)).save(self.case)  # 89 after the save
            with self.assertLogs("timeline_pipeline.retrieval.case_store", level="WARNING") as logs:
                make_store(NamespaceIndex(extra_namespaces=88)).save(self.case)  # 90
        self.assertIn("90 namespaces", logs.output[0])

    def test_limit_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"PINECONE_NAMESPACE_LIMIT": "1000"}):
            self.assertIsNone(namespace_room_warning(NamespaceIndex(extra_namespaces=208)))
        with mock.patch.dict(os.environ, {"PINECONE_NAMESPACE_LIMIT": ""}):
            self.assertIn("limit of 100", namespace_room_warning(NamespaceIndex(extra_namespaces=208)))

    def test_a_failed_stats_call_does_not_fail_the_save(self):
        index = NamespaceIndex()
        index.describe_index_stats = lambda: (_ for _ in ()).throw(ConnectionError("down"))
        self.assertEqual(make_store(index).save(self.case).case_id, self.case.case_id)
