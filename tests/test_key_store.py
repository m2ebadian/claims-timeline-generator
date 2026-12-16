"""backend/key_store.py: keys typed in the UI are saved to a file the API reads back.

The values here are made-up strings, not real keys: nothing calls a service.
"""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import key_store

KEY_STORE_FILE = Path(key_store.__file__)


class KeyStoreTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "secrets.toml"
        patcher = mock.patch.object(key_store, "SECRETS_FILE", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_file_reads_as_empty(self):
        self.assertEqual(key_store.load(), {name: "" for name in key_store.KEYS})

    def test_saved_keys_are_read_back(self):
        keys = {
            "OPENROUTER_API_KEY": "sk-or-v1-not-a-real-key-123",
            "AZURE_DOCINTEL_ENDPOINT": "https://example.cognitiveservices.azure.com/",
            "AZURE_DOCINTEL_KEY": "0123456789abcdef0123456789abcdef",
            "PINECONE_API_KEY": "pcsk_fake_000111222333",
        }
        key_store.save(keys)
        self.assertEqual(key_store.load(), keys)

    def test_save_keeps_other_secrets(self):
        self.path.write_text('APP_PASSWORD = "hunter2"\n\n[theme]\ncolor = "blue"\n', encoding="utf-8")
        key_store.save({"OPENROUTER_API_KEY": "abc"})
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('APP_PASSWORD = "hunter2"', text)
        self.assertIn("[theme]", text)
        self.assertIn('color = "blue"', text)
        self.assertEqual(key_store.load()["OPENROUTER_API_KEY"], "abc")

    def test_empty_value_removes_the_key(self):
        key_store.save({"PINECONE_API_KEY": "abc"})
        key_store.save({"PINECONE_API_KEY": ""})
        self.assertEqual(key_store.load()["PINECONE_API_KEY"], "")

    def test_broken_file_reads_as_empty(self):
        self.path.write_text("not = toml [", encoding="utf-8")
        self.assertEqual(key_store.load(), {name: "" for name in key_store.KEYS})

    def test_apply_puts_saved_keys_in_the_environment(self):
        key_store.save({"OPENROUTER_API_KEY": "sk-or-test", "PINECONE_API_KEY": "pc-test"})
        with mock.patch.dict(os.environ, {}, clear=True):
            key_store.apply()
            self.assertEqual(os.environ["OPENROUTER_API_KEY"], "sk-or-test")
            self.assertEqual(os.environ["PINECONE_API_KEY"], "pc-test")
            self.assertNotIn("AZURE_DOCINTEL_KEY", os.environ)

    def test_timeline_secrets_file_env_var(self):
        """compose.yaml points both containers at the same file with this variable."""
        shared = Path(self.tmp.name) / "shared" / "secrets.toml"
        with mock.patch.dict(os.environ, {"TIMELINE_SECRETS_FILE": str(shared)}):
            spec = importlib.util.spec_from_file_location("key_store_under_test", KEY_STORE_FILE)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.save({"OPENROUTER_API_KEY": "from-env"})
            self.assertTrue(shared.is_file())
            self.assertEqual(module.load()["OPENROUTER_API_KEY"], "from-env")


if __name__ == "__main__":
    unittest.main()
