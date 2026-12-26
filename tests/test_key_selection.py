"""Sprint 6 stored license-key selection in install preview and commit.

The key value must never leave the local backend: preview resolves ``key_id``
server-side, rejects ambiguous input and never writes the value to a response,
activity entry, log line or exception.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tscmod.server import serve
from tscmod.store import Store

SECRET = "QA-STORED-KEY-VALUE-9f3a48c1"
ONE_OFF = "QA-ONE-OFF-PASSWORD-4b2e7d90"


def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return path


class FakeAnalyze:
    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, store, source, *, overrides=None):
        self.calls.append(dict(overrides or {}))
        return {
            "token": "a" * 32,
            "source_sha256": "0" * 64,
            "warnings": [],
            "detected": {},
            "files": [],
            "entries": [],
        }


class KeySelectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-key-selection-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        self.game = self.temp / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        self.data = self.temp / "data"
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.data / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")
        self.key_id = self.store.add_key("Vendor route", SECRET, "Routes", "QA key")
        self.server = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def raw(self, method: str, path: str, body=None):
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-TSC-Local": "1"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, payload, headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8")
        finally:
            connection.close()
        data = json.loads(text) if text else {}
        return response.status, data, text

    def request(self, method: str, path: str, body=None, *, status: int = 200):
        code, data, text = self.raw(method, path, body)
        self.assertEqual(code, status, text)
        return data

    def request_quiet(self, method: str, path: str, body=None, *, status: int = 200):
        """Run a request while capturing stdout/stderr; return (payload, output)."""
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code, data, text = self.raw(method, path, body)
        self.assertEqual(code, status, text)
        return data, out.getvalue() + text

    def key_snapshot(self):
        return [dict(row) for row in self.store.list_keys()]

    # -- preview ----------------------------------------------------------
    def test_stored_key_is_resolved_server_side_without_leaking(self):
        spy = FakeAnalyze()
        before = self.key_snapshot()
        with patch("tscmod.server.analyze", spy):
            data, output = self.request_quiet("POST", "/api/install/preview", {
                "source": "route.zip",
                "key_id": self.key_id,
            })
        self.assertEqual(spy.calls[0]["password"], SECRET)
        self.assertEqual(data["key_id"], self.key_id)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertNotIn(SECRET, output)
        self.assertEqual(self.key_snapshot(), before)
        activity = json.dumps(self.store.recent_activity(200))
        self.assertNotIn(SECRET, activity)

    def test_one_off_password_still_works_and_is_not_stored(self):
        spy = FakeAnalyze()
        before = self.key_snapshot()
        with patch("tscmod.server.analyze", spy):
            data, output = self.request_quiet("POST", "/api/install/preview", {
                "source": "route.zip",
                "password": ONE_OFF,
            })
        self.assertEqual(spy.calls[0]["password"], ONE_OFF)
        self.assertNotIn("key_id", data)
        self.assertNotIn(ONE_OFF, json.dumps(data))
        self.assertNotIn(ONE_OFF, output)
        self.assertEqual(self.key_snapshot(), before)
        self.assertNotIn(ONE_OFF, json.dumps(self.store.recent_activity(200)))

    def test_both_key_sources_are_rejected(self):
        spy = FakeAnalyze()
        with patch("tscmod.server.analyze", spy):
            self.request("POST", "/api/install/preview", {
                "source": "route.zip", "key_id": self.key_id, "password": ONE_OFF,
            }, status=400)
        self.assertEqual(spy.calls, [])

    def test_unknown_key_id_is_rejected(self):
        spy = FakeAnalyze()
        with patch("tscmod.server.analyze", spy):
            self.request("POST", "/api/install/preview",
                         {"source": "route.zip", "key_id": self.key_id + 500}, status=400)
        self.assertEqual(spy.calls, [])

    def test_non_integer_key_id_is_rejected(self):
        spy = FakeAnalyze()
        for value in ("3", 3.0, True, 0, -1, [3], {"id": 3}):
            with self.subTest(value=value):
                with patch("tscmod.server.analyze", spy):
                    self.request("POST", "/api/install/preview",
                                 {"source": "route.zip", "key_id": value}, status=400)
        self.assertEqual(spy.calls, [])

    def test_empty_key_id_is_treated_as_absent(self):
        spy = FakeAnalyze()
        with patch("tscmod.server.analyze", spy):
            self.request("POST", "/api/install/preview",
                         {"source": "route.zip", "key_id": "", "password": ONE_OFF})
        self.assertEqual(spy.calls[0]["password"], ONE_OFF)

    # -- commit -----------------------------------------------------------
    def test_commit_links_the_previewed_stored_key(self):
        source = make_zip(self.temp / "KeyedRoute.zip", {
            "Assets/QA/Keyed/marker.bin": b"keyed",
        })
        preview, output = self.request_quiet("POST", "/api/install/preview", {
            "source": str(source),
            "key_id": self.key_id,
        })
        plan = preview["plan"]
        self.assertEqual(preview.get("key_id"), self.key_id)
        self.assertNotIn(SECRET, output)

        committed, commit_output = self.request_quiet("POST", "/api/install/commit", {
            "token": plan["token"],
            "key_id": self.key_id,
            "name": "Keyed Route",
            "version": "1.0",
        })
        self.assertEqual(committed["result"]["status"], "installed")
        mod_id = committed["result"]["mod_id"]
        mod = self.store.get_mod(mod_id)
        self.assertEqual(mod["key_id"], self.key_id)
        self.assertNotIn(SECRET, commit_output)
        self.assertNotIn(SECRET, mod["install_log"])
        self.assertNotIn(SECRET, json.dumps(self.store.recent_activity(200)))
        # The stored key itself is unchanged.
        self.assertEqual(self.store.get_key(self.key_id)["value"], SECRET)

    def test_one_off_password_commit_does_not_link_a_key(self):
        source = make_zip(self.temp / "OneOff.zip", {
            "Assets/QA/OneOff/marker.bin": b"one-off",
        })
        preview = self.request("POST", "/api/install/preview", {
            "source": str(source),
            "password": ONE_OFF,
        })
        self.assertNotIn("key_id", preview)
        committed, output = self.request_quiet("POST", "/api/install/commit", {
            "token": preview["plan"]["token"],
            "name": "One Off",
        })
        mod = self.store.get_mod(committed["result"]["mod_id"])
        self.assertIsNone(mod["key_id"])
        self.assertNotIn(ONE_OFF, output)
        self.assertEqual([row["value"] for row in self.store.list_keys()], [SECRET])


if __name__ == "__main__":
    unittest.main()
