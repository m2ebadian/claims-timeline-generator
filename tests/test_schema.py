# Tests for timeline_pipeline/schema.py and the fixture in data/samples

import unittest
from pathlib import Path

from pydantic import ValidationError

from timeline_pipeline.schema import (
    EVENT_TYPE_TAXONOMY,
    SCHEMA_VERSION,
    Artifact,
    EventType,
    Evidence,
    ExtractedEvent,
    Flag,
    GroundTruthEvent,
    load_artifact,
    load_ground_truth,
    load_timeline,
    normalize_source_key,
    stable_artifact_id,
    stable_case_id,
)

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"


class StableIdTests(unittest.TestCase):
    # hard-coded on purpose: if these change, every saved AO id changes too
    def test_ids_are_frozen(self):
        case_id = stable_case_id("level_1", "Auto Claim 1")
        self.assertEqual(case_id, "case-a5eec634d9c75c58b204f4039d700b05")
        self.assertEqual(stable_artifact_id(case_id, "02_Police_Report_Narrative.txt"),
                         "art-51dcffa5fe7d5f20ac98934aba753b6d")
        self.assertEqual(stable_case_id("level_2_packet_a", "Level 2 Claim Packet 1"),
                         "case-677793eec514590f9df310db43e9d161")
        self.assertEqual(stable_artifact_id("case-x", "folder/note.txt"),
                         "art-183d32964fa254a8b904d0bbf370cb46")

    def test_ambiguous_keys_dont_collide(self):
        self.assertNotEqual(stable_case_id("a/b", "c"), stable_case_id("a", "b/c"))
        self.assertNotEqual(stable_artifact_id("a/b", "c"), stable_artifact_id("a", "b/c"))

    def test_backslashes_mean_the_same_path(self):
        self.assertEqual(stable_artifact_id("case-x", "folder\\note.txt"),
                         stable_artifact_id("case-x", "folder/note.txt"))
        self.assertEqual(normalize_source_key("folder\\note.txt"), "folder/note.txt")

    def test_case_matters(self):
        self.assertNotEqual(stable_artifact_id("case-x", "Note.txt"), stable_artifact_id("case-x", "note.txt"))

    def test_bad_source_keys(self):
        for key in ["", "/abs/note.txt", "C:/note.txt", "../note.txt", "a/../note.txt",
                    "./note.txt", "a//note.txt", "folder/"]:
            with self.subTest(key):
                with self.assertRaises(ValueError):
                    normalize_source_key(key)

    def test_artifact_normalizes_source_key(self):
        a = Artifact(case_id="c", filename="note.txt", source_key="folder\\note.txt", text="x",
                     pages=[{"page_number": 1, "char_start": 0, "char_end": 1}])
        self.assertEqual(a.source_key, "folder/note.txt")
        with self.assertRaises(ValidationError):
            Artifact(case_id="c", filename="x", source_key="../x", text="x",
                     pages=[{"page_number": 1, "char_start": 0, "char_end": 1}])


class EvidenceShapeTests(unittest.TestCase):
    def test_good_evidence(self):
        Evidence(artifact_id="a", excerpt="x", page=1, char_start=0, char_end=1)
        Evidence(artifact_id="a", excerpt="x")  # no offsets at all is fine

    def test_bad_evidence(self):
        bad = {
            "page 0": {"page": 0},
            "negative offset": {"char_start": -1, "char_end": 2},
            "start without end": {"char_start": 3},
            "end without start": {"char_end": 3},
            "end before start": {"char_start": 10, "char_end": 5},
        }
        for name, fields in bad.items():
            with self.subTest(name):
                with self.assertRaises(ValidationError):
                    Evidence(artifact_id="a", excerpt="x", **fields)


class VersionTests(unittest.TestCase):
    def test_unknown_schema_version_rejected(self):
        data = (SAMPLES / "artifacts" / "02_Police_Report_Narrative.json").read_text(encoding="utf-8")
        with self.assertRaises(ValidationError):
            Artifact.model_validate_json(data.replace('"schema_version": "1.0"', '"schema_version": "999"'))


class VocabularyTests(unittest.TestCase):
    def test_taxonomy_covers_every_event_type(self):
        self.assertEqual(set(EVENT_TYPE_TAXONOMY), set(EventType))
        for definition, example in EVENT_TYPE_TAXONOMY.values():
            self.assertTrue(definition and example)

    def test_flag_vocabulary(self):
        self.assertEqual({f.value for f in Flag}, {
            "contradiction", "gap", "ungrounded", "unverified", "undated",
            "missing_artifact_date", "merged_duplicate",
        })

    def test_extraction_output_validates(self):
        event = ExtractedEvent.model_validate({
            "summary": "Vehicle was towed.",
            "event_type": "other",
            "date_text": "September 8, 2026",
            "event_date": "2026-09-08",
            "date_precision": "day",
            "date_basis": "explicit",
            "excerpt": "Capital City Towing arrived on September 8, 2026",
        })
        self.assertEqual(event.event_type, EventType.OTHER)

    def test_amounts_unknown_vs_none(self):
        base = {
            "event_id": "gt_1", "event_date": None, "date_precision": "unknown",
            "date_basis": "unknown", "event_type": "payment", "summary": "x",
            "source": "art-1", "artifact_date": None, "evidence": [{"artifact_id": "art-1"}],
        }
        unknown = GroundTruthEvent.model_validate(base)
        no_amount = GroundTruthEvent.model_validate({**base, "amounts": []})
        self.assertIsNone(unknown.amounts)
        self.assertEqual(no_amount.amounts, [])
        # survives a round trip through json
        self.assertIsNone(GroundTruthEvent.model_validate_json(unknown.model_dump_json()).amounts)


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.artifacts = {}
        for path in sorted((SAMPLES / "artifacts").glob("*.json")):
            artifact = load_artifact(path)
            self.artifacts[artifact.artifact_id] = artifact

        self.timeline = load_timeline(SAMPLES / "timeline.json")
        self.truth = load_ground_truth(SAMPLES / "ground_truth.json")

    def test_has_a_sample_per_supported_format(self):
        loaders = sorted(a.loader for a in self.artifacts.values())
        self.assertEqual(loaders, ["csv-v2", "docx-v1", "image-v1", "pdf-v1", "txt-v1"])

    def test_everything_validates_with_one_schema_version(self):
        for thing in [*self.artifacts.values(), self.timeline, self.truth]:
            self.assertEqual(thing.schema_version, SCHEMA_VERSION)

    def test_ids_are_the_stable_ones(self):
        case_id = stable_case_id("level_1", "Auto Claim 1")
        for artifact in self.artifacts.values():
            self.assertEqual(artifact.case_id, case_id)
            self.assertEqual(artifact.artifact_id, stable_artifact_id(case_id, artifact.source_key))
        self.assertEqual(self.timeline.case_id, case_id)
        self.assertEqual(self.truth.case_id, case_id)

    def test_timeline_evidence_matches_artifact_text(self):
        self.assertTrue(self.timeline.events)
        cited = set()

        for event in self.timeline.events:
            self.assertEqual(event.source, event.evidence[0].artifact_id)
            self.assertEqual(event.source_excerpt, event.evidence[0].excerpt)

            for ev in event.evidence:
                artifact = self.artifacts[ev.artifact_id]  # every id has to resolve
                self.assertEqual(artifact.text[ev.char_start:ev.char_end], ev.excerpt)
                self.assertEqual(ev.page, artifact.page_for_offset(ev.char_start))
                cited.add(ev.artifact_id)

        # every sample with text is actually used (the image has none to cite)
        with_text = {a.artifact_id for a in self.artifacts.values() if a.text}
        self.assertEqual(cited, with_text)

    def test_ground_truth_resolves_and_is_labelled(self):
        self.assertIn("developer fixture", self.truth.origin)
        self.assertIn("not AO-provided", self.truth.origin)

        for event in self.truth.events:
            for ev in event.evidence:
                artifact = self.artifacts[ev.artifact_id]
                if ev.excerpt:
                    self.assertIn(ev.excerpt, artifact.text)

    def test_timeline_and_ground_truth_cover_the_same_events(self):
        mock = [(e.event_date, e.event_type, e.source_excerpt) for e in self.timeline.events]
        truth = [(e.event_date, e.event_type, e.source_excerpt) for e in self.truth.events]
        self.assertEqual(mock, truth)


if __name__ == "__main__":
    unittest.main()
