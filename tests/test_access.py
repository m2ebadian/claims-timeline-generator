"""Issue #12: the UI password gate and the API token. No network: FastAPI's TestClient."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import api
from backend.client import ApiClient, ApiError

# frontend/ isn't put on sys.path: that would hide the `frontend` package from other tests
_spec = importlib.util.spec_from_file_location("frontend_gate", Path(__file__).resolve().parents[1] / "frontend" / "gate.py")
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


class FakeSt:
    """Just enough of streamlit for render_gate."""

    def __init__(self, entered=None, submitted=False):
        self.session_state, self.entered, self.submitted = {}, entered, submitted
        self.errors, self.reruns = [], 0

    def title(self, *a): pass
    def form(self, *a):
        return self
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def text_input(self, *a, **k):
        return self.entered
    def form_submit_button(self, *a, **k):
        return self.submitted
    def error(self, message):
        self.errors.append(message)
    def rerun(self):
        self.reruns += 1


class GateTests(unittest.TestCase):
    def test_no_password_means_no_gate(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": ""}):
            self.assertTrue(gate.render_gate(FakeSt()))

    def test_gate_blocks_until_the_right_password(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": "s3cret"}):
            st = FakeSt()
            self.assertFalse(gate.render_gate(st))
            wrong = FakeSt("nope", submitted=True)
            self.assertFalse(gate.render_gate(wrong))
            self.assertEqual(wrong.errors, ["Wrong password."])
            right = FakeSt("s3cret", submitted=True)
            gate.render_gate(right)
            self.assertTrue(right.session_state["unlocked"])
            self.assertTrue(gate.render_gate(right))  # stays open for this session

    def test_password_match(self):
        self.assertTrue(gate.password_matches("a", "a"))
        self.assertFalse(gate.password_matches("a", "b"))
        self.assertFalse(gate.password_matches(None, "b"))


FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
APPS = [FRONTEND / "frontend.py", FRONTEND / "designs" / "editorial.py", FRONTEND / "designs" / "paper_timeline.py"]


class AppGateTests(unittest.TestCase):
    """Every UI that can be deployed shows only the password box until the password is given."""

    def run_app(self, path, password=None):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(str(path), default_timeout=60)
        at.run()
        if password is not None:
            at.text_input[0].input(password)
            at.button[0].click()
            at.run()
        return at

    def test_password_box_only(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": "s3cret", "API_URL": "http://127.0.0.1:9"}):
            for path in APPS:
                with self.subTest(app=path.name):
                    at = self.run_app(path)
                    self.assertFalse(at.exception)
                    self.assertEqual([t.label for t in at.text_input], ["Password"])
                    self.assertEqual(len(at.button), 1)
                    # nothing past the gate ran: not even the backend check
                    self.assertFalse(any("reach the backend" in h.value for h in at.html))

    def test_wrong_password_stays_locked(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": "s3cret", "API_URL": "http://127.0.0.1:9"}):
            for path in APPS:
                with self.subTest(app=path.name):
                    at = self.run_app(path, "nope")
                    self.assertEqual([e.value for e in at.error], ["Wrong password."])
                    self.assertNotIn("unlocked", at.session_state)

    def test_right_password_opens_the_app(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": "s3cret", "API_URL": "http://127.0.0.1:9"}):
            for path in APPS[1:]:  # the designs show their backend message next: the gate let them through
                with self.subTest(app=path.name):
                    at = self.run_app(path, "s3cret")
                    self.assertTrue(at.session_state["unlocked"])
                    self.assertTrue(any("reach the backend" in h.value for h in at.html))


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(api.app)

    def test_open_without_token_setting(self):
        with mock.patch.dict(os.environ, {"API_TOKEN": ""}):
            self.assertEqual(self.client.get("/cases").status_code, 200)

    def test_token_required_when_set(self):
        with mock.patch.dict(os.environ, {"API_TOKEN": "t0ken"}):
            self.assertEqual(self.client.get("/cases").status_code, 401)
            self.assertEqual(self.client.get("/cases", headers={"X-API-Token": "wrong"}).status_code, 401)
            self.assertEqual(self.client.get("/cases", headers={"X-API-Token": "t0ken"}).status_code, 200)
            self.assertEqual(self.client.get("/health").status_code, 200)  # health checks stay open

    def test_client_sends_the_token(self):
        with mock.patch.dict(os.environ, {"API_TOKEN": "t0ken"}):
            self.assertIsInstance(ApiClient(base_url="", session=self.client).list_cases(), list)
        with mock.patch.dict(os.environ, {"API_TOKEN": "t0ken"}):
            other = ApiClient(base_url="", session=self.client)
            other.token = "wrong"
            with self.assertRaises(ApiError) as e:
                other.list_cases()
            self.assertEqual(e.exception.status, 401)


if __name__ == "__main__":
    unittest.main()
