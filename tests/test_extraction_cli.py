import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from timeline_pipeline.extraction.__main__ import main
from timeline_pipeline.extraction.client import LLMResponse
from timeline_pipeline.schema import stable_artifact_id, stable_case_id


class FakeClient:
    model = "test/model"
    temperature = 0.0
    max_tokens = 1000

    def complete(self, messages, response_schema, schema_name):
        return LLMResponse(
            content=json.dumps({"artifact_date": None, "events": []}),
            model=self.model,
        )


class ExtractionCliTests(unittest.TestCase):
    def test_stable_ids_and_exclusions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            case_dir = root / "claim"
            case_dir.mkdir()
            (case_dir / "note.txt").write_text("Claim received.", encoding="utf-8")
            (case_dir / "instructions.txt").write_text(
                "Packet instructions.", encoding="utf-8"
            )
            output = root / "extraction.json"

            with patch(
                "timeline_pipeline.extraction.__main__.OpenRouterClient",
                return_value=FakeClient(),
            ):
                with contextlib.redirect_stderr(io.StringIO()):
                    result = main([
                        str(case_dir),
                        "--batch-key", "test_batch",
                        "--case-key", "claim_1",
                        "--exclude", "instructions.txt",
                        "--no-cache",
                        "--out", str(output),
                    ])

            payload = json.loads(output.read_text(encoding="utf-8"))
            case_id = stable_case_id("test_batch", "claim_1")
            artifact_id = stable_artifact_id(case_id, "note.txt")

            self.assertEqual(result, 0)
            self.assertEqual(payload["case_id"], case_id)
            self.assertEqual(list(payload["extractions"]), [artifact_id])

    def test_requires_both_id_keys(self):
        with patch(
            "timeline_pipeline.extraction.__main__.OpenRouterClient"
        ) as client:
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    main(["unused", "--batch-key", "test_batch"])

            self.assertEqual(error.exception.code, 2)
            client.assert_not_called()