# The developer-made Level 5/6 cases (data/generated/build_level5_6.py) stay valid: answer keys
# validate, are labelled as not AO data, every excerpt is in its document, and flags are seeded.

import unittest
from pathlib import Path

from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.schema import GroundTruth

REPO = Path(__file__).resolve().parents[1]
CASES = sorted(p for batch in ("level_5_dev", "level_6_dev") for p in (REPO / "data" / "v1" / batch).glob("*")
               if (p / "ground_truth.json").is_file())


class GeneratedCaseTests(unittest.TestCase):
    def test_cases_exist(self):
        self.assertEqual(len(CASES), 6)

    def test_answer_keys_are_valid_and_grounded(self):
        flags = set()
        for folder in CASES:
            with self.subTest(folder.name):
                truth = GroundTruth.model_validate_json((folder / "ground_truth.json").read_text(encoding="utf-8"))
                self.assertIn("not AO data", truth.origin)
                case, report = ingest_case(folder, batch_key=folder.parent.name, case_key=folder.name,
                                           has_header=True, exclude={"ground_truth.json"})
                self.assertEqual(report.failed, [])
                texts = {a.artifact_id: a.text for a in case.artifacts}
                for event in truth.events:
                    flags.update(event.flags)
                    for evidence in event.evidence:
                        self.assertIn(evidence.excerpt, texts[evidence.artifact_id])
        self.assertTrue({"contradiction", "gap", "undated"} <= {f.value for f in flags})


if __name__ == "__main__":
    unittest.main()
