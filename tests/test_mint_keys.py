# The data team's answer keys converted by eval/import_mint_keys.py stay usable: they validate,
# say where they came from, and cite files that ingestion loads with the same ids.

import unittest
from pathlib import Path

from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.schema import GroundTruth

REPO = Path(__file__).resolve().parents[1]
CASES = sorted(p for batch in ("level_1", "mint_test_cases") for p in (REPO / "data" / "v1" / batch).glob("*")
               if (p / "ground_truth.json").is_file())


class MintKeyTests(unittest.TestCase):
    def test_all_fifteen_cases_are_there(self):
        self.assertEqual(len(CASES), 15)

    def test_keys_validate_and_cite_loaded_files(self):
        for folder in CASES:
            with self.subTest(folder.name):
                truth = GroundTruth.model_validate_json((folder / "ground_truth.json").read_text(encoding="utf-8"))
                self.assertIn("Mint Menakanit", truth.origin)
                case, report = ingest_case(folder, batch_key=folder.parent.name, case_key=folder.name,
                                           has_header=True, exclude={"ground_truth.json"})
                self.assertEqual(report.failed, [])
                self.assertEqual(case.case_id, truth.case_id)
                loaded = {a.artifact_id for a in case.artifacts}
                for event in truth.events:
                    self.assertTrue({e.artifact_id for e in event.evidence} <= loaded, event.event_id)
                self.assertFalse(any(a.filename.startswith("README_Level_") for a in case.artifacts))


if __name__ == "__main__":
    unittest.main()
