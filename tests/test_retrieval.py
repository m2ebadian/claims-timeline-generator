import math
import re
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

from llama_index.core.base.embeddings.base import BaseEmbedding
from llama_index.vector_stores.pinecone import PineconeVectorStore

from timeline_pipeline.ingest.cases import ingest_case
from timeline_pipeline.retrieval.chunks import artifact_nodes, case_nodes, stable_chunk_id
from timeline_pipeline.retrieval.search import (
    CaseIsolationError,
    index_case,
    pinecone_store,
    search_case,
    vector_id,
    verify_hit,
)
from timeline_pipeline.schema import Artifact, Case, PageRange, stable_artifact_id, stable_case_id

REPO = Path(__file__).resolve().parents[1]
AUTO_1 = REPO / "reference/test_data/level_1/Auto Claim 1"
README = "README_Level_1_Explicit.txt"


class WordEmbedding(BaseEmbedding):
    # bag of words hashed into 64 numbers: offline, deterministic, and good enough to rank
    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * 64
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[zlib.crc32(word.encode()) % 64] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def _get_text_embedding(self, text: str) -> list[float]:
        return self._vector(text)

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._vector(query)

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._vector(query)


class FakePineconeIndex:
    # the parts of pinecone.Index that PineconeVectorStore and remove_stale_vectors use
    def __init__(self, ignore_filters=False):
        self.namespaces = {}
        self.ignore_filters = ignore_filters
        self.queried_namespaces = []

    def upsert(self, vectors, namespace="", **kwargs):
        records = self.namespaces.setdefault(namespace, {})
        for vector in vectors:
            records[vector["id"]] = vector
        return SimpleNamespace(errors=None)

    def query(self, vector, top_k, namespace="", filter=None, **kwargs):
        self.queried_namespaces.append(namespace)
        matches = []
        for record in self.namespaces.get(namespace, {}).values():
            if filter and not self.ignore_filters and not self.matches_filter(record["metadata"], filter):
                continue
            score = sum(a * b for a, b in zip(vector, record["values"]))
            matches.append(SimpleNamespace(id=record["id"], score=score, metadata=record["metadata"],
                                           values=record["values"]))
        matches.sort(key=lambda match: -match.score)
        return SimpleNamespace(matches=matches[:top_k])

    def matches_filter(self, metadata, filter):
        for key, condition in filter.items():
            wanted = condition["$eq"] if isinstance(condition, dict) else condition
            if metadata.get(key) != wanted:
                return False
        return True

    def list(self, namespace="", prefix=None):
        ids = [i for i in self.namespaces.get(namespace, {}) if prefix is None or i.startswith(prefix)]
        yield ids

    def delete(self, ids=None, namespace="", **kwargs):
        for record_id in ids or []:
            self.namespaces.get(namespace, {}).pop(record_id, None)


def text_case(case_key: str, files: dict[str, str]) -> Case:
    case_id = stable_case_id("test", case_key)
    artifacts = [
        Artifact(
            artifact_id=stable_artifact_id(case_id, name), case_id=case_id, filename=name,
            source_key=name, mime_type="text/plain", text=text,
            pages=(PageRange(page_number=1, char_start=0, char_end=len(text)),),
        )
        for name, text in files.items()
    ]
    return Case(case_id=case_id, artifacts=tuple(artifacts))


def index_into_fake(index: FakePineconeIndex, case: Case):
    return index_case(case, pinecone_store(index, case.case_id), WordEmbedding(), pinecone_index=index)


def search_fake(index: FakePineconeIndex, case: Case, query: str, top_k=10):
    return search_case(case.case_id, query, pinecone_store(index, case.case_id), WordEmbedding(), top_k=top_k)


CASE_A = {"adjuster_log.txt": "The field adjuster inspected the vehicle at the body shop on March 3."}
CASE_B = {"adjuster_log.txt": "The field adjuster inspected the vehicle at the dealership on June 9."}


class OffsetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case, _ = ingest_case(AUTO_1, "level_1", "Auto Claim 1", has_header=True, exclude={README})

    def test_every_chunk_is_exactly_the_text_at_its_offsets(self):
        nodes, _ = case_nodes(self.case)
        artifacts = {a.artifact_id: a for a in self.case.artifacts}
        self.assertGreater(len(nodes), 0)

        for node in nodes:
            artifact = artifacts[node.metadata["artifact_id"]]
            start, end = node.metadata["char_start"], node.metadata["char_end"]
            self.assertEqual(artifact.text[start:end], node.get_content())
            self.assertEqual((start, end), (node.start_char_idx, node.end_char_idx))
            self.assertEqual(node.metadata["case_id"], self.case.case_id)
            self.assertEqual(node.metadata["filename"], artifact.filename)

    def test_every_readable_artifact_is_chunked_and_fully_covered(self):
        nodes, skipped = case_nodes(self.case)
        self.assertNotIn(README, [a.filename for a in self.case.artifacts])
        self.assertEqual([a.filename for a in skipped], ["09_Tow_Receipt.jpg"])

        for artifact in self.case.artifacts:
            if artifact in skipped:
                continue
            spans = [(n.metadata["char_start"], n.metadata["char_end"])
                     for n in nodes if n.metadata["artifact_id"] == artifact.artifact_id]
            covered = [False] * len(artifact.text)
            for start, end in spans:
                covered[start:end] = [True] * (end - start)
            missed = "".join(c for c, seen in zip(artifact.text, covered) if not seen)
            self.assertEqual(missed.strip(), "", artifact.filename)

    def test_csv_chunks_point_into_the_header_rendering(self):
        nodes, _ = case_nodes(self.case)
        csv_text = "".join(n.get_content() for n in nodes if n.metadata["filename"].endswith(".csv"))
        self.assertIn("2:15", csv_text)
        self.assertNotIn("column 1", csv_text)

    def test_offsets_hold_with_repeated_text_and_many_chunks(self):
        line = "Adjuster called the insured to confirm the tow location.\n"
        text = "".join(f"{n}. {line}" if n % 3 else line for n in range(120))
        case = text_case("repeats", {"log.txt": text})
        nodes = artifact_nodes(case.artifacts[0])

        self.assertGreater(len(nodes), 3)
        for node in nodes:
            self.assertEqual(text[node.metadata["char_start"]:node.metadata["char_end"]], node.get_content())

    def test_pdf_chunks_get_page_numbers_and_txt_chunks_dont(self):
        nodes, _ = case_nodes(self.case)
        for node in nodes:
            if node.metadata["filename"].endswith(".pdf"):
                self.assertGreaterEqual(node.metadata["page_start"], 1)
            else:
                self.assertNotIn("page_start", node.metadata)

    def test_only_passage_and_filename_are_embedded(self):
        node = case_nodes(self.case)[0][0]
        embedded = node.get_content(metadata_mode="embed")
        self.assertIn(node.metadata["filename"], embedded)
        self.assertNotIn(node.metadata["artifact_id"], embedded)
        self.assertNotIn("char_start", embedded)

    def test_chunk_ids_are_stable_and_scoped_to_the_artifact(self):
        first = [n.node_id for n in case_nodes(self.case)[0]]
        again, _ = ingest_case(AUTO_1, "level_1", "Auto Claim 1", has_header=True, exclude={README})
        self.assertEqual(first, [n.node_id for n in case_nodes(again)[0]])
        self.assertEqual(len(first), len(set(first)))

        self.assertNotEqual(stable_chunk_id("art-a", 0, 10), stable_chunk_id("art-b", 0, 10))
        self.assertNotEqual(stable_chunk_id("art-a", 0, 10), stable_chunk_id("art-a", 0, 11))

    def test_image_without_text_gives_no_chunks(self):
        case = text_case("empty", {"photo.txt": "  \n "})
        self.assertEqual(artifact_nodes(case.artifacts[0]), [])


class CaseIsolationTests(unittest.TestCase):
    def setUp(self):
        self.index = FakePineconeIndex()
        self.case_a = text_case("A", CASE_A)
        self.case_b = text_case("B", CASE_B)
        index_into_fake(self.index, self.case_a)
        index_into_fake(self.index, self.case_b)

    def test_each_case_is_stored_in_its_own_namespace(self):
        self.assertEqual(set(self.index.namespaces), {self.case_a.case_id, self.case_b.case_id})
        for namespace, records in self.index.namespaces.items():
            for record in records.values():
                self.assertEqual(record["metadata"]["case_id"], namespace)

    def test_search_only_returns_the_searched_case(self):
        hits = search_fake(self.index, self.case_a, "When was the vehicle inspected?")
        self.assertEqual(self.index.queried_namespaces, [self.case_a.case_id])
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].case_id, self.case_a.case_id)
        self.assertIn("March 3", hits[0].text)
        self.assertTrue(verify_hit(hits[0], self.case_a))
        self.assertFalse(verify_hit(hits[0], self.case_b))

    def test_case_filter_still_isolates_when_cases_share_a_namespace(self):
        shared = FakePineconeIndex()
        for case in (self.case_a, self.case_b):
            store = PineconeVectorStore(pinecone_index=shared, namespace="shared")
            index_case(case, store, WordEmbedding())

        store = PineconeVectorStore(pinecone_index=shared, namespace="shared")
        hits = search_case(self.case_b.case_id, "vehicle inspected", store, WordEmbedding(), top_k=10)
        self.assertEqual([h.case_id for h in hits], [self.case_b.case_id])

    def test_a_chunk_from_another_case_is_an_error_not_a_result(self):
        broken = FakePineconeIndex(ignore_filters=True)
        for case in (self.case_a, self.case_b):
            index_case(case, PineconeVectorStore(pinecone_index=broken, namespace="shared"), WordEmbedding())

        store = PineconeVectorStore(pinecone_index=broken, namespace="shared")
        with self.assertRaises(CaseIsolationError):
            search_case(self.case_a.case_id, "vehicle inspected", store, WordEmbedding(), top_k=10)

    def test_reindexing_overwrites_and_drops_stale_chunks(self):
        before = set(self.index.namespaces[self.case_a.case_id])
        result = index_into_fake(self.index, self.case_a)
        self.assertEqual(set(self.index.namespaces[self.case_a.case_id]), before)
        self.assertEqual(result.removed_stale, 0)

        changed = text_case("A", {"other.txt": "Rental car was picked up on March 4."})
        result = index_into_fake(self.index, changed)
        records = self.index.namespaces[self.case_a.case_id]
        self.assertEqual(result.removed_stale, 1)
        self.assertEqual(set(records), {vector_id(n) for n in case_nodes(changed)[0]})
        self.assertEqual(len(self.index.namespaces[self.case_b.case_id]), 1)


if __name__ == "__main__":
    unittest.main()
