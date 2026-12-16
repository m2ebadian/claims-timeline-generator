# --cache-only: $0 replays that never call a model (extraction/client.py CacheOnlyClient).

import os
import unittest
from unittest import mock

from timeline_pipeline.__main__ import build_parser
from timeline_pipeline.extraction.client import CacheOnlyClient, ExtractionError, OpenRouterClient
from timeline_pipeline.run_case import model_client


class CacheOnlyClientTests(unittest.TestCase):
    def test_never_calls_a_model(self):
        client = CacheOnlyClient(model="openai/gpt-6.1-sol")
        self.assertEqual(client.model, "openai/gpt-6.1-sol")
        with self.assertRaisesRegex(ExtractionError, "--cache-only"):
            client.complete([{"role": "user", "content": "hi"}], {}, "x")

    def test_needs_no_api_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(model_client("openai/gpt-6.1-sol", cache_only=True), CacheOnlyClient)
            with self.assertRaises(ExtractionError):
                model_client("openai/gpt-6.1-sol")  # the normal client still needs the key

    def test_normal_client_when_not_cache_only(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-test"}):
            self.assertIsInstance(model_client("openai/gpt-6.1-sol"), OpenRouterClient)

    def test_every_pipeline_command_takes_the_flag(self):
        parser = build_parser()
        for argv in (["run", "case", "--cache-only"], ["batch", "root", "--cache-only"],
                     ["run-stored", "case-1", "--cache-only"]):
            with self.subTest(argv=argv[0]):
                self.assertTrue(parser.parse_args(argv).cache_only)
        self.assertFalse(parser.parse_args(["run", "case"]).cache_only)

    def test_help_lists_it_before_the_rag_options(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            build_parser().parse_args(["run", "--help"])
        text = out.getvalue()
        self.assertLess(text.index("--cache-only"), text.index("--rag"))


if __name__ == "__main__":
    unittest.main()
