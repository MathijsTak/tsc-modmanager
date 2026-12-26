"""Sprint 4/5 independent QA tests for Fresh Start (v0.6.0).

Everything here runs against disposable temp directories and synthetic fixtures:
no real RailWorks files, no real vendor keys, no network beyond loopback.

Coverage:
  * --fresh naming, UTC timestamping, collision suffix, data parent, --data parent
  * reset API validation (400/415, strict confirm/bools), local boundary (403),
    running scan job (409), archive layout/collision/absent items, keep_* matrix
  * rollback when archiving fails partway
  * new database fresh_start=1, checklist live transitions, sentinel game file
  * /api/health release version
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import app
import tscmod
import tscmod.server as server_module
from tscmod import config, fresh
from tscmod.server import APP_VERSION, serve
from tscmod.store import Store


REPO_ROOT = Path(__file__).resolve().parents[1]
FRESH_NAME = re.compile(r"^TscModManager-Fresh-\d{8}-\d{6}(-\d+)?$")
ARCHIVE_NAME = re.compile(r"^archive-\d{8}-\d{6}(-\d+)?$")
DUMMY_KEY = "QA-DUMMY-KEY-NOT-REAL-0001"
SENTINEL_BYTES = b"qa-sentinel-do-not-touch\n"

STAGING_ITEM = ("staging", "pending.bin", b"qa staged payload")
BACKUP_ITEM = ("backups", "previous.bin", b"qa backup payload")
TRASH_ITEM = ("trash", "discarded.bin", b"qa trash payload")

FIXED_UTC = datetime(2026, 12, 24, 18, 30, 45, tzinfo=timezone.utc)


class FrozenClock(datetime):
    """datetime subclass pinned to FIXED_UTC for deterministic directory names."""

    @classmethod
    def now(cls, tz=None):  # noqa: D401 - test helper
        return FIXED_UTC


class FakeServer:
    def __init__(self, db_path: str, port: int):
        self.db_path = db_path
        self.server_port = port

    def serve_forever(self, poll_interval: float = 0.3) -> None:
        return None

    def server_close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Launcher / naming
# ---------------------------------------------------------------------------

class LauncherQATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="tsc-s4-launch-")
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.calls: list[dict] = []

    def fake_serve(self, port=8765, host="127.0.0.1", db_path=None):
        path = Path(db_path) if db_path else config.db_path()
        Store(path).close()
        self.calls.append({"port": port, "host": host, "db_path": str(path)})
        return FakeServer(str(path), port)

    def run_app(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with patch("tscmod.server.serve", side_effect=self.fake_serve), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = app.main(argv)
        return code, out.getvalue(), err.getvalue()

    def environment(self, initial_data: Path):
        return patch.dict(os.environ, {"TSCMM_DATA": str(initial_data)})

    def test_fresh_default_parent_naming_collision_banner_and_flag(self):
        parent = self.temp / "normal parent"
        initial = parent / "TscModManager"
        expected_base = "TscModManager-Fresh-20261224-183045"
        with self.environment(initial), patch("tscmod.config.datetime", FrozenClock):
            code, out1, err1 = self.run_app(["--fresh", "--no-browser"])
            self.assertEqual(code, 0, err1)
            self.assertEqual(err1, "")
            first = Path(os.environ["TSCMM_DATA"])
            self.assertEqual(first.parent, parent)
            self.assertEqual(first.name, expected_base)
            self.assertTrue(FRESH_NAME.match(first.name), first.name)
            first_db = first / "modmanager.db"
            self.assertTrue(first_db.is_file())
            self.assertEqual(self.calls[0]["db_path"], str(first_db))
            self.assertIn(str(first), out1)
            self.assertIn(str(first_db), out1)
            self.assertFalse((parent / "modmanager.db").exists())

            store = Store(first_db)
            try:
                self.assertEqual(store.stored_settings(), {"fresh_start": "1"})
                self.assertEqual(store.list_keys(), [])
                self.assertEqual(store.list_mods(), [])
            finally:
                store.close()

            # Same frozen second: must use a suffix, never reuse the first dir.
            code, out2, err2 = self.run_app(["--fresh", "--no-browser"])
            self.assertEqual(code, 0, err2)
            second = Path(os.environ["TSCMM_DATA"])
            self.assertEqual(second.parent, parent)
            self.assertEqual(second.name, expected_base + "-2")
            self.assertNotEqual(first, second)
            self.assertTrue(second.is_dir())
            self.assertTrue((second / "modmanager.db").is_file())
            self.assertEqual(self.calls[1]["db_path"], str(second / "modmanager.db"))
            self.assertIn(str(second), out2)
            # First launch directory is left intact.
            self.assertEqual(self.calls[0]["db_path"], str(first_db))
            self.assertTrue(first_db.is_file())
            store = Store(first_db)
            try:
                self.assertEqual(store.get_setting("fresh_start"), "1")
            finally:
                store.close()

    def test_fresh_with_data_uses_data_only_as_parent(self):
        parent = self.temp / "Nested" / "Explicit Parent"
        parent.mkdir(parents=True)
        marker = parent / "keep-existing.txt"
        marker.write_text("existing parent content", encoding="utf-8")
        initial = self.temp / "other" / "TscModManager"
        with self.environment(initial), patch("tscmod.config.datetime", FrozenClock):
            code, out, err = self.run_app(
                ["--fresh", "--data", str(parent), "--no-browser"]
            )
            self.assertEqual(code, 0, err)
            target = Path(os.environ["TSCMM_DATA"])
            self.assertEqual(target.parent, parent)
            self.assertEqual(target.name, "TscModManager-Fresh-20261224-183045")
            self.assertNotEqual(target, parent)
            self.assertEqual(marker.read_text(encoding="utf-8"), "existing parent content")
            self.assertFalse((parent / "modmanager.db").exists())
            self.assertTrue((target / "modmanager.db").is_file())
            self.assertIn(str(target), out)
            self.assertIn(str(target / "modmanager.db"), out)
            store = Store(target / "modmanager.db")
            try:
                self.assertEqual(store.get_setting("fresh_start"), "1")
            finally:
                store.close()

    def test_data_only_is_unchanged_and_never_marked_fresh(self):
        custom = self.temp / "Custom Data"
        with self.environment(self.temp / "unused" / "TscModManager"):
            code, out, err = self.run_app(["--data", str(custom), "--no-browser"])
            self.assertEqual(code, 0, err)
            self.assertEqual(os.environ["TSCMM_DATA"], os.path.abspath(str(custom)))
            db = custom / "modmanager.db"
            self.assertTrue(db.is_file())
            self.assertEqual(self.calls[0]["db_path"], str(db))
            self.assertIn(str(custom), out)
            self.assertIn(str(db), out)
            store = Store(db)
            try:
                self.assertEqual(store.get_setting("fresh_start"), "0")
                self.assertEqual(store.stored_settings(), {})
            finally:
                store.close()
            fresh_dirs = [p for p in self.temp.rglob("*") if p.is_dir() and FRESH_NAME.match(p.name)]
            self.assertEqual(fresh_dirs, [])

    def test_fresh_creation_failure_exits_nonzero_without_starting_server(self):
        blocker = self.temp / "not-a-directory"
        blocker.write_text("file blocks parent creation", encoding="utf-8")
        initial = self.temp / "normal" / "TscModManager"
        with self.environment(initial):
            code, out, err = self.run_app(
                ["--fresh", "--data", str(blocker), "--no-browser"]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(self.calls, [])
            self.assertIn("Fresh Start data directory", err)
            self.assertEqual(os.environ["TSCMM_DATA"], str(initial))
            self.assertFalse(any(FRESH_NAME.match(p.name) for p in self.temp.rglob("*")))


class LauncherScriptQATests(unittest.TestCase):
    """S5-02: one launcher, forwarding every argument, no Fresh-only bat."""

    def test_single_launcher_and_fresh_bat_absent(self):
        self.assertFalse((REPO_ROOT / "TSC-ModManager-Fresh.bat").exists())
        bats = sorted(p.name for p in REPO_ROOT.glob("*.bat") if p.is_file())
        self.assertEqual(bats, ["TSC-ModManager.bat"])

    def test_launcher_forwards_arguments_with_interpreter_fallback_and_pause(self):
        text = (REPO_ROOT / "TSC-ModManager.bat").read_text(
            encoding="utf-8", errors="replace"
        )
        self.assertIn('cd /d "%~dp0"', text)
        self.assertIn("where py", text)
        self.assertIn("python app.py %*", text)
        self.assertIn("py -3 app.py %*", text)
        self.assertIn("if errorlevel 1 pause", text)
        self.assertGreaterEqual(text.count("%*"), 2)
        self.assertNotIn("--fresh %*", text)


class RealLauncherQATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="tsc-s4-process-")
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()

    @staticmethod
    def free_port() -> int:
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    @staticmethod
    def get_json(port: int, path: str) -> tuple[int, str]:
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as client:
            client.request("GET", path, None, {"X-TSC-Local": "1"})
            with client.getresponse() as response:
                return response.status, response.read().decode("utf-8")

    def test_real_app_process_fresh_serves_state_and_health(self):
        port = self.free_port()
        env = os.environ.copy()
        env["TSCMM_DATA"] = str(self.parent / "TscModManager")
        proc = subprocess.Popen(
            [sys.executable, "-u", "app.py", "--fresh", "--no-browser", "--port", str(port)],
            cwd=str(REPO_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        health_status = None
        health_text = ""
        state_status = None
        state_text = ""
        stdout = stderr = ""
        try:
            deadline = time.time() + 25
            while time.time() < deadline and proc.poll() is None:
                try:
                    code, text = self.get_json(port, "/api/health")
                except (OSError, http.client.HTTPException):
                    time.sleep(0.15)
                    continue
                health_status, health_text = code, text
                if code == 200:
                    state_status, state_text = self.get_json(port, "/api/state")
                break
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                stdout, stderr = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout, stderr = proc.communicate()

        self.assertEqual(health_status, 200, f"stdout={stdout}\nstderr={stderr}")
        health = json.loads(health_text)
        self.assertEqual(health["version"], "0.7.0")
        self.assertEqual(state_status, 200, state_text)
        state = json.loads(state_text)
        self.assertIs(state["fresh_start"], True)
        self.assertIs(state["summary"]["launched_with_fresh"], True)

        fresh_dirs = [p for p in self.parent.iterdir()
                      if p.is_dir() and FRESH_NAME.match(p.name)]
        self.assertEqual(len(fresh_dirs), 1, [p.name for p in self.parent.iterdir()])
        target = fresh_dirs[0]
        self.assertEqual(health["db"], str(target / "modmanager.db"))
        store = Store(target / "modmanager.db")
        try:
            self.assertEqual(store.get_setting("fresh_start"), "1")
        finally:
            store.close()
        self.assertIn(str(target), stdout)
        self.assertIn(str(target / "modmanager.db"), stdout)
        self.assertFalse((self.parent / "TscModManager" / "modmanager.db").exists())


class NamingQATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="tsc-s4-naming-")
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()

    def test_fresh_dir_name_converts_to_utc_and_collides_with_suffix(self):
        parent = self.temp / "parent"
        parent.mkdir()
        local_time = datetime(2026, 12, 31, 23, 30, 5, tzinfo=timezone(timedelta(hours=-5)))
        self.assertEqual(fresh._stamp(local_time), "20270101-043005")

        first = config.fresh_data_dir(parent=parent, now=local_time)
        self.assertEqual(first.parent, parent)
        self.assertEqual(first.name, "TscModManager-Fresh-20270101-043005")
        second = config.fresh_data_dir(parent=parent, now=local_time)
        self.assertEqual(second.name, "TscModManager-Fresh-20270101-043005-2")
        third = config.fresh_data_dir(parent=parent, now=local_time)
        self.assertEqual(third.name, "TscModManager-Fresh-20270101-043005-3")
        self.assertEqual(len({first, second, third}), 3)

    def test_archive_dir_name_utc_and_collision(self):
        base = self.temp / "data"
        base.mkdir()
        local_time = datetime(2026, 12, 31, 23, 30, 5, tzinfo=timezone(timedelta(hours=-5)))
        first = fresh.create_archive_dir(base, now=local_time)
        self.assertEqual(first.name, "archive-20270101-043005")
        self.assertTrue(ARCHIVE_NAME.match(first.name))
        second = fresh.create_archive_dir(base, now=local_time)
        self.assertEqual(second.name, "archive-20270101-043005-2")
        third = fresh.create_archive_dir(base, now=local_time)
        self.assertEqual(third.name, "archive-20270101-043005-3")

    def test_data_parent_uses_override_parent(self):
        override = self.temp / "normal" / "TscModManager"
        with patch.dict(os.environ, {"TSCMM_DATA": str(override)}):
            self.assertEqual(config.data_parent(), self.temp / "normal")
            with patch("tscmod.config.datetime", FrozenClock):
                target = config.fresh_data_dir(parent=None)
            self.assertEqual(target.parent, self.temp / "normal")
            self.assertEqual(target.name, "TscModManager-Fresh-20261224-183045")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux XDG default parent")
    def test_data_parent_linux_default_is_xdg_data_home(self):
        xdg = self.temp / "xdg"
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg)}):
            os.environ.pop("TSCMM_DATA", None)
            self.assertEqual(config.data_parent(), xdg)


# ---------------------------------------------------------------------------
# API server base
# ---------------------------------------------------------------------------

class ServerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="tsc-s4-api-")
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.data = self.temp / "Manager Data"
        self.db = self.data / "modmanager.db"
        self.library = self.temp / "Package Library"
        self.library.mkdir()
        self.game = self.temp / "RailWorks"
        (self.game / "Assets" / "QA").mkdir(parents=True)
        (self.game / "Content" / "Routes").mkdir(parents=True)
        self.sentinel = self.game / "Assets" / "QA" / "sentinel.bin"
        self.sentinel.write_bytes(SENTINEL_BYTES)
        (self.game / "do-not-touch.txt").write_text("synthetic marker", encoding="utf-8")

        self._env = patch.dict(os.environ, {"TSCMM_DATA": str(self.data)})
        self._env.start()
        self.addCleanup(self._env.stop)

        self.api = serve(port=0, host="127.0.0.1", db_path=str(self.db))
        self.addCleanup(self.api.server_close)
        self._thread = threading.Thread(
            target=self.api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self._thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.api.shutdown()
        self._thread.join(timeout=5)

    def request_raw(self, method: str, path: str, data=None, *, raw=None,
                    headers=None, status=None):
        hdrs = {"Content-Type": "application/json", "X-TSC-Local": "1"}
        if headers:
            for key, value in headers.items():
                if value is None:
                    hdrs.pop(key, None)
                else:
                    hdrs[key] = value
        if raw is not None:
            body = raw
        elif data is None:
            body = None
        else:
            body = json.dumps(data).encode("utf-8")
        with closing(http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=15)) as client:
            client.request(method, path, body, hdrs)
            with client.getresponse() as response:
                code = response.status
                text = response.read().decode("utf-8")
        if status is not None:
            self.assertEqual(code, status, text)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        return code, text, payload

    @staticmethod
    def reset_body(keep_settings: bool = False, keep_keys: bool = False) -> dict:
        return {"confirm": "FRESH", "keep_settings": keep_settings, "keep_keys": keep_keys}

    def do_reset(self, keep_settings: bool = False, keep_keys: bool = False, *, status=200):
        return self.request_raw(
            "POST", "/api/fresh/reset",
            self.reset_body(keep_settings, keep_keys), status=status,
        )

    def state(self) -> dict:
        _code, _text, payload = self.request_raw("GET", "/api/state", status=200)
        return payload

    def archive_dirs(self) -> list[Path]:
        if not self.data.exists():
            return []
        return sorted(
            p for p in self.data.iterdir()
            if p.is_dir() and ARCHIVE_NAME.match(p.name)
        )

    @staticmethod
    def tree_snapshot(root: Path) -> dict:
        snapshot = {}
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_dir():
                snapshot[rel] = ("dir",)
            else:
                snapshot[rel] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
        return snapshot

    @staticmethod
    def db_info(path: Path) -> dict:
        with closing(sqlite3.connect(str(path))) as conn:
            return {
                "settings": dict(conn.execute("SELECT key,value FROM settings").fetchall()),
                "keys": [tuple(row) for row in conn.execute(
                    "SELECT label,value,section,note FROM keys ORDER BY label")],
                "mods": [tuple(row) for row in conn.execute(
                    "SELECT name,source_type,status FROM mods ORDER BY id")],
                "activity": [tuple(row) for row in conn.execute(
                    "SELECT action,detail FROM activity ORDER BY id")],
            }


class ResetCase(ServerCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.game_before = self.tree_snapshot(self.game)

    def seed(self, *, retries="9", key_value=DUMMY_KEY,
             key_label="QA Fixture Vendor", fresh_start="0"):
        store = Store(self.db)
        try:
            for existing in store.list_keys():
                store.delete_key(existing["id"])
            store.set_setting("railworks_root", str(self.game))
            store.set_setting("library_roots", json.dumps([str(self.library)]))
            store.set_setting("max_retries", str(retries))
            store.set_setting("retry_delay", "3")
            store.set_setting("fresh_start", fresh_start)
            store.add_key(key_label, key_value, "QA Section", "synthetic fixture only")
            store.create_mod(
                uid="qa-adopted", name="QA Adopted Legacy",
                source_type="folder-manual", status="manual",
            )
            store.log("qa.seed", "synthetic seed row")
        finally:
            store.close()
        for folder, name, payload in (STAGING_ITEM, BACKUP_ITEM, TRASH_ITEM):
            target = self.data / folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)

    def assert_unchanged_after_rejected_reset(self):
        self.assertEqual(self.archive_dirs(), [])
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)
        self.assertEqual(self.sentinel.read_bytes(), SENTINEL_BYTES)
        for folder, name, payload in (STAGING_ITEM, BACKUP_ITEM, TRASH_ITEM):
            self.assertEqual((self.data / folder / name).read_bytes(), payload)
        info = self.db_info(self.db)
        self.assertEqual(info["settings"].get("max_retries"), "9")
        self.assertEqual(info["keys"], [
            ("QA Fixture Vendor", DUMMY_KEY, "QA Section", "synthetic fixture only")
        ])
        self.assertEqual(info["mods"], [("QA Adopted Legacy", "folder-manual", "manual")])

    def set_job(self, state: str, job_id: str = "qa-job"):
        with self.api.jobs_lock:
            self.api.jobs[job_id] = {"id": job_id, "state": state}


class ResetValidationQATests(ResetCase):
    def test_bad_confirm_and_non_bool_flags_return_400_without_side_effects(self):
        good = self.reset_body()
        cases = [
            {},
            {k: v for k, v in good.items() if k != "confirm"},
            {**good, "confirm": "fresh"},
            {**good, "confirm": "FRESH "},
            {**good, "confirm": " FRESH"},
            {**good, "confirm": ""},
            {**good, "confirm": 1},
            {**good, "confirm": None},
            {**good, "confirm": ["FRESH"]},
            {k: v for k, v in good.items() if k != "keep_settings"},
            {k: v for k, v in good.items() if k != "keep_keys"},
            {**good, "keep_settings": 0},
            {**good, "keep_settings": 1},
            {**good, "keep_settings": "false"},
            {**good, "keep_settings": None},
            {**good, "keep_keys": 0},
            {**good, "keep_keys": "true"},
            {**good, "keep_keys": None},
        ]
        for body in cases:
            with self.subTest(body=body):
                code, _text, payload = self.request_raw(
                    "POST", "/api/fresh/reset", body, status=400
                )
                self.assertEqual(code, 400)
                self.assertIs(payload["ok"], False)
                self.assertTrue(payload["error"])
                self.assert_unchanged_after_rejected_reset()

    def test_malformed_json_and_non_object_body_return_400(self):
        for raw in (b"[]", b"{not-json", b'"FRESH"'):
            with self.subTest(raw=raw):
                _code, _text, payload = self.request_raw(
                    "POST", "/api/fresh/reset", raw=raw, status=400
                )
                self.assertIs(payload["ok"], False)
                self.assertTrue(payload["error"])
                self.assert_unchanged_after_rejected_reset()

    def test_wrong_content_type_is_rejected_before_changes(self):
        _code, _text, payload = self.request_raw(
            "POST", "/api/fresh/reset",
            raw=json.dumps(self.reset_body()).encode("utf-8"),
            headers={"Content-Type": "text/plain"}, status=415,
        )
        self.assertIs(payload["ok"], False)
        self.assert_unchanged_after_rejected_reset()

    def test_reset_requires_local_request_headers(self):
        for label, headers in (
            ("missing local header", {"X-TSC-Local": None}),
            ("foreign origin", {"Origin": "http://evil.example"}),
            ("cross-site fetch metadata", {"Sec-Fetch-Site": "cross-site"}),
        ):
            with self.subTest(label=label):
                _code, _text, payload = self.request_raw(
                    "POST", "/api/fresh/reset", self.reset_body(),
                    headers=headers, status=403,
                )
                self.assertIs(payload["ok"], False)
                self.assertIn("local", payload["error"].lower())
                self.assert_unchanged_after_rejected_reset()

    def test_running_scan_job_returns_409_and_finished_job_does_not_block(self):
        self.set_job("running")
        _code, _text, payload = self.do_reset(status=409)
        self.assertEqual(payload["ok"], False)
        self.assertIn("scan", payload["error"].lower())
        self.assertIn("finish", payload["error"].lower())
        self.assert_unchanged_after_rejected_reset()

        # A job that already finished (error) no longer blocks.
        self.set_job("error")
        _code, _text, ok_payload = self.do_reset(status=200)
        self.assertEqual(len(self.archive_dirs()), 1)
        self.assertTrue(Path(ok_payload["archive_path"]).is_dir())
        self.assertIs(self.state()["fresh_start"], True)

        # Re-seed the fresh database and check a completed job as well.
        self.seed(retries="11")
        self.set_job("done", "qa-job-2")
        self.do_reset(status=200)
        self.assertEqual(len(self.archive_dirs()), 2)
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)


class ResetArchiveQATests(ResetCase):
    def test_archive_contains_db_and_payloads_preserves_old_archives(self):
        stale = self.data / "archive-19990101-000000"
        stale.mkdir(parents=True)
        (stale / "keep.bin").write_bytes(b"older archive must survive")
        stale_before = self.tree_snapshot(stale)

        _code, text, payload = self.do_reset(False, False, status=200)
        self.assertEqual(
            set(payload),
            {"archive_path", "database_path", "kept_settings", "kept_keys"},
        )
        self.assertIs(payload["kept_settings"], False)
        self.assertIs(payload["kept_keys"], False)
        self.assertEqual(payload["database_path"], str(self.db))
        archive = Path(payload["archive_path"])
        self.assertEqual(archive.parent, self.data)
        self.assertTrue(ARCHIVE_NAME.match(archive.name), archive.name)
        self.assertTrue(archive.is_dir())
        self.assertNotIn(DUMMY_KEY, text)

        files = sorted(
            p.relative_to(archive).as_posix() for p in archive.rglob("*") if p.is_file()
        )
        self.assertEqual(files, [
            "backups/previous.bin",
            "modmanager.db",
            "staging/pending.bin",
            "trash/discarded.bin",
        ])
        self.assertEqual((archive / "staging" / "pending.bin").read_bytes(), STAGING_ITEM[2])
        self.assertEqual((archive / "backups" / "previous.bin").read_bytes(), BACKUP_ITEM[2])
        self.assertEqual((archive / "trash" / "discarded.bin").read_bytes(), TRASH_ITEM[2])
        for folder in ("staging", "backups", "trash"):
            self.assertFalse((self.data / folder).exists(), folder)

        old = self.db_info(archive / "modmanager.db")
        self.assertEqual(old["settings"].get("max_retries"), "9")
        self.assertEqual(old["settings"].get("railworks_root"), str(self.game))
        self.assertEqual(old["settings"].get("fresh_start"), "0")
        self.assertEqual(old["keys"], [
            ("QA Fixture Vendor", DUMMY_KEY, "QA Section", "synthetic fixture only")
        ])
        self.assertEqual(old["mods"], [("QA Adopted Legacy", "folder-manual", "manual")])

        new = self.db_info(self.db)
        self.assertTrue(self.db.is_file())
        self.assertEqual(new["settings"], {"fresh_start": "1"})
        self.assertEqual(new["keys"], [])
        self.assertEqual(new["mods"], [])
        reset_rows = [row for row in new["activity"] if row[0] == "fresh.reset"]
        self.assertEqual(len(reset_rows), 1)
        self.assertIn(str(archive), reset_rows[0][1])
        self.assertIn("kept_settings=False", reset_rows[0][1])
        self.assertIn("kept_keys=False", reset_rows[0][1])
        for _action, detail in new["activity"]:
            self.assertNotIn(DUMMY_KEY, detail)

        self.assertEqual(self.tree_snapshot(stale), stale_before)
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)
        self.assertEqual(self.sentinel.read_bytes(), SENTINEL_BYTES)

    def test_repeated_reset_never_removes_previous_archives(self):
        first = Path(self.do_reset(status=200)[2]["archive_path"])
        self.seed(retries="13")
        second = Path(self.do_reset(status=200)[2]["archive_path"])
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.archive_dirs()), 2)
        self.assertTrue((first / "modmanager.db").is_file())
        self.assertTrue((first / "staging" / "pending.bin").is_file())
        self.assertTrue((second / "modmanager.db").is_file())
        self.assertTrue((second / "staging" / "pending.bin").is_file())
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_absent_staging_backups_trash_are_skipped(self):
        for folder in ("staging", "backups", "trash"):
            shutil.rmtree(self.data / folder)
        _code, _text, payload = self.do_reset(status=200)
        archive = Path(payload["archive_path"])
        self.assertTrue((archive / "modmanager.db").is_file())
        for folder in ("staging", "backups", "trash"):
            self.assertFalse((archive / folder).exists(), folder)
        self.assertFalse((self.data / "staging").exists())
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_archive_collision_uses_next_suffix(self):
        fixed_stamp = "20260102-030405"
        existing_one = self.data / f"archive-{fixed_stamp}"
        existing_two = self.data / f"archive-{fixed_stamp}-2"
        existing_one.mkdir(parents=True)
        existing_two.mkdir(parents=True)
        (existing_one / "first.bin").write_bytes(b"first")
        (existing_two / "second.bin").write_bytes(b"second")
        with patch("tscmod.fresh._stamp", return_value=fixed_stamp):
            _code, _text, payload = self.do_reset(status=200)
        archive = Path(payload["archive_path"])
        self.assertEqual(archive.name, f"archive-{fixed_stamp}-3")
        self.assertTrue((archive / "modmanager.db").is_file())
        self.assertEqual((existing_one / "first.bin").read_bytes(), b"first")
        self.assertEqual((existing_two / "second.bin").read_bytes(), b"second")
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)


class ResetKeepQATests(ResetCase):
    def test_keep_settings_and_keys_matrix_without_key_leaks(self):
        combos = [(False, False), (True, False), (False, True), (True, True)]
        archives: list[Path] = []
        for index, (keep_settings, keep_keys) in enumerate(combos):
            with self.subTest(keep_settings=keep_settings, keep_keys=keep_keys):
                retries = str(20 + index)
                key_value = f"{DUMMY_KEY}-{index}"
                label = f"QA Fixture Vendor {index}"
                self.seed(retries=retries, key_value=key_value, key_label=label)
                _code, text, payload = self.do_reset(
                    keep_settings, keep_keys, status=200
                )
                self.assertEqual(
                    set(payload),
                    {"archive_path", "database_path", "kept_settings", "kept_keys"},
                )
                self.assertIs(payload["kept_settings"], keep_settings)
                self.assertIs(payload["kept_keys"], keep_keys)
                self.assertEqual(payload["database_path"], str(self.db))
                archive = Path(payload["archive_path"])
                archives.append(archive)
                self.assertTrue((archive / "modmanager.db").is_file())

                old = self.db_info(archive / "modmanager.db")
                self.assertEqual(old["settings"].get("max_retries"), retries)
                self.assertEqual(old["keys"], [
                    (label, key_value, "QA Section", "synthetic fixture only")
                ])

                new = self.db_info(self.db)
                if keep_settings:
                    self.assertEqual(new["settings"], {
                        "railworks_root": str(self.game),
                        "library_roots": json.dumps([str(self.library)]),
                        "max_retries": retries,
                        "retry_delay": "3",
                        "fresh_start": "1",
                    })
                    self.assertEqual(
                        config.parse_library_roots(new["settings"]["library_roots"]),
                        [str(self.library)],
                    )
                else:
                    self.assertEqual(new["settings"], {"fresh_start": "1"})
                if keep_keys:
                    self.assertEqual(new["keys"], [
                        (label, key_value, "QA Section", "synthetic fixture only")
                    ])
                else:
                    self.assertEqual(new["keys"], [])
                self.assertEqual(new["mods"], [])
                for _action, detail in new["activity"]:
                    self.assertNotIn(key_value, detail)

                self.assertNotIn(key_value, text)
                _code, activity_text, _payload = self.request_raw(
                    "GET", "/api/activity", status=200
                )
                self.assertNotIn(key_value, activity_text)
                _code, keys_text, _payload = self.request_raw(
                    "GET", "/api/keys", status=200
                )
                self.assertNotIn(key_value, keys_text)

        self.assertEqual(len(archives), len(combos))
        self.assertEqual(len(set(archives)), len(combos))
        for archive in archives:
            self.assertTrue(archive.is_dir())
            self.assertTrue((archive / "modmanager.db").is_file())
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_keep_settings_still_forces_fresh_start(self):
        self.seed(fresh_start="1", retries="17")
        self.do_reset(True, False, status=200)
        new = self.db_info(self.db)
        self.assertEqual(new["settings"]["fresh_start"], "1")
        self.assertEqual(new["settings"]["max_retries"], "17")
        self.assertEqual(new["keys"], [])


class ResetRollbackQATests(ResetCase):
    def test_partial_archive_failure_rolls_back_and_recovers(self):
        for failed_name in ("backups", "modmanager.db"):
            with self.subTest(failed_name=failed_name):
                real_move = shutil.move
                seen: list[str] = []
                state = {"failed": False}

                def flaky_move(src, dst):
                    seen.append(Path(src).name)
                    if not state["failed"] and Path(src).name == failed_name:
                        state["failed"] = True
                        raise OSError("synthetic QA archive failure")
                    return real_move(src, dst)

                with patch("tscmod.fresh.shutil.move", side_effect=flaky_move):
                    _code, _text, payload = self.do_reset(status=500)
                self.assertTrue(state["failed"])
                self.assertIn(failed_name, seen)
                self.assertIn("Archiving failed", payload["error"])
                self.assertIn("restored", payload["error"])
                self.assertTrue(self.db.is_file())
                for folder, name, content in (STAGING_ITEM, BACKUP_ITEM, TRASH_ITEM):
                    self.assertEqual((self.data / folder / name).read_bytes(), content)
                for archive in self.archive_dirs():
                    self.assertEqual(
                        [p for p in archive.rglob("*") if p.is_file()], [],
                        f"leftover files after rollback in {archive}",
                    )
                info = self.db_info(self.db)
                self.assertEqual(info["settings"].get("max_retries"), "9")
                self.assertEqual(info["settings"].get("fresh_start"), "0")
                self.assertEqual(info["keys"], [
                    ("QA Fixture Vendor", DUMMY_KEY, "QA Section", "synthetic fixture only")
                ])
                self.assertEqual(info["mods"], [("QA Adopted Legacy", "folder-manual", "manual")])
                self.assertEqual(self.tree_snapshot(self.game), self.game_before)

        # After failed attempts the manager must still be able to reset.
        _code, _text, payload = self.do_reset(status=200)
        archive = Path(payload["archive_path"])
        self.assertTrue((archive / "modmanager.db").is_file())
        self.assertTrue((archive / "staging" / "pending.bin").is_file())
        self.assertIs(self.state()["fresh_start"], True)
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_failure_on_first_move_leaves_everything_in_place(self):
        real_move = shutil.move
        state = {"failed": False}

        def fail_staging(src, dst):
            if not state["failed"] and Path(src).name == "staging":
                state["failed"] = True
                raise OSError("synthetic staging failure")
            return real_move(src, dst)

        with patch("tscmod.fresh.shutil.move", side_effect=fail_staging):
            _code, _text, payload = self.do_reset(status=500)
        self.assertTrue(state["failed"])
        self.assertIn("Archiving failed", payload["error"])
        for folder, name, content in (STAGING_ITEM, BACKUP_ITEM, TRASH_ITEM):
            self.assertEqual((self.data / folder / name).read_bytes(), content)
        info = self.db_info(self.db)
        self.assertEqual(info["settings"].get("max_retries"), "9")
        self.assertEqual(len(info["keys"]), 1)
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)


class ResetSafetyRegressionQATests(ResetCase):
    def test_overlap_refusal_for_ancestor_equal_and_descendant_railworks_roots(self):
        for root in (
            str(self.temp),
            str(self.data),
            str(self.data / "Nested Game Tree"),
        ):
            with self.subTest(root=root):
                store = Store(self.db)
                try:
                    store.set_setting("railworks_root", root)
                finally:
                    store.close()
                _code, _text, payload = self.do_reset(status=400)
                self.assertIs(payload["ok"], False)
                self.assertIn("overlap", payload["error"].lower())
                self.assertIn("railworks", payload["error"].lower())
                self.assert_unchanged_after_rejected_reset()
                info = self.db_info(self.db)
                self.assertEqual(info["settings"].get("railworks_root"), root)

    @unittest.skipIf(os.name == "nt", "POSIX rollback journal semantics only")
    def test_stale_journal_is_archived_not_left_beside_fresh_db(self):
        real_store = Store(self.db)
        journal = self.data / "modmanager.db-journal"

        class JournalStore:
            path = real_store.path

            def get_setting(self, *args):
                return real_store.get_setting(*args)

            def stored_settings(self):
                return real_store.stored_settings()

            def list_keys(self):
                return real_store.list_keys()

            def close(self):
                real_store.close()
                journal.write_bytes(b"synthetic stale QA journal")

        payload = fresh.reset(JournalStore(), keep_settings=False, keep_keys=False)
        archive = Path(payload["archive_path"])
        self.assertTrue((archive / "modmanager.db-journal").is_file())
        self.assertFalse(journal.exists())
        self.assertTrue(self.db.is_file())
        self.assertEqual(
            self.db_info(archive / "modmanager.db")["settings"].get("max_retries"), "9"
        )
        self.assertEqual(self.db_info(self.db)["settings"], {"fresh_start": "1"})
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_temp_db_is_built_before_archive_moves_and_removed_after(self):
        real_move = shutil.move
        observations: list[tuple[str, bool, bool]] = []
        tmp_db = self.data / "modmanager.db.new"

        def spy_move(src, dst):
            name = Path(src).name
            if name in ("staging", "modmanager.db"):
                observations.append((name, tmp_db.is_file(), self.db.is_file()))
            return real_move(src, dst)

        with patch("tscmod.fresh.shutil.move", side_effect=spy_move):
            _code, _text, payload = self.do_reset(status=200)
        self.assertEqual({row[0] for row in observations}, {"staging", "modmanager.db"})
        for name, tmp_exists, active_exists in observations:
            self.assertTrue(tmp_exists, f"temp DB missing while moving {name}")
            self.assertTrue(active_exists, f"old DB missing while moving {name}")
        self.assertFalse(tmp_db.exists())
        archive = Path(payload["archive_path"])
        self.assertTrue((archive / "modmanager.db").is_file())
        self.assertEqual(self.db_info(archive / "modmanager.db")["settings"].get("max_retries"), "9")
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_temp_db_build_failure_keeps_old_data_active_and_cleans_temp(self):
        real_store = fresh.Store

        def flaky_store(path=None):
            if path is not None and str(path).endswith(".new"):
                raise OSError("synthetic QA temp build failure")
            return real_store(path)

        with patch("tscmod.fresh.Store", side_effect=flaky_store):
            _code, _text, payload = self.do_reset(status=500)
        self.assertIs(payload["ok"], False)
        self.assertIn("synthetic QA temp build failure", payload["error"])
        self.assertTrue(self.db.is_file())
        self.assertFalse((self.data / "modmanager.db.new").exists())
        for folder, name, content in (STAGING_ITEM, BACKUP_ITEM, TRASH_ITEM):
            self.assertEqual((self.data / folder / name).read_bytes(), content)
        for archive in self.archive_dirs():
            self.assertEqual([p for p in archive.rglob("*") if p.is_file()], [])
        info = self.db_info(self.db)
        self.assertEqual(info["settings"].get("max_retries"), "9")
        self.assertEqual(info["keys"], [
            ("QA Fixture Vendor", DUMMY_KEY, "QA Section", "synthetic fixture only")
        ])
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_replace_failure_reports_archive_with_old_db_preserved(self):
        with patch("tscmod.fresh.os.replace", side_effect=OSError("synthetic QA replace failure")):
            _code, _text, payload = self.do_reset(status=500)
        self.assertIs(payload["ok"], False)
        self.assertIn("preserved", payload["error"])
        archives = self.archive_dirs()
        self.assertEqual(len(archives), 1)
        archive = archives[0]
        self.assertIn(str(archive), payload["error"])
        self.assertTrue((archive / "modmanager.db").is_file())
        self.assertTrue((archive / "staging" / "pending.bin").is_file())
        self.assertEqual(self.db_info(archive / "modmanager.db")["settings"].get("max_retries"), "9")
        self.assertFalse(self.db.exists())
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    @unittest.skipIf(os.name == "nt", "POSIX directory/file modes only")
    def test_fresh_dir_archive_dir_and_databases_are_private(self):
        previous = os.umask(0o022)
        try:
            fresh_dir = config.fresh_data_dir(parent=self.temp / "fresh-parent")
            self.assertEqual(fresh_dir.stat().st_mode & 0o700, 0o700)
            self.assertEqual(fresh_dir.stat().st_mode & 0o077, 0)
            _code, _text, payload = self.do_reset(status=200)
        finally:
            os.umask(previous)
        archive = Path(payload["archive_path"])
        for path, wanted in (
            (archive, 0o700),
            (self.db, 0o600),
            (archive / "modmanager.db", 0o600),
        ):
            mode = path.stat().st_mode
            self.assertEqual(mode & wanted, wanted, path)
            self.assertEqual(mode & 0o077, 0, path)
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)

    def test_scan_worker_closes_store_before_publishing_terminal_state(self):
        closed_states: list[dict[str, str]] = []
        api = self.api

        class SpyStore(Store):
            def close(self):
                if threading.current_thread().name.startswith("tsc-scan-"):
                    with api.jobs_lock:
                        closed_states.append({k: v.get("state") for k, v in api.jobs.items()})
                return super().close()

        def wait_job(job_id: str) -> dict:
            deadline = time.time() + 10
            while time.time() < deadline:
                status, text = self.get_job(job_id)
                job = json.loads(text)["job"]
                if job["state"] in ("done", "error"):
                    return job
                time.sleep(0.02)
            self.fail(f"scan job {job_id} did not finish")

        for label, fake_scan in (
            ("done", lambda *a, **k: {
                "routes": 1, "scenarios": 0, "files": 2, "references": 1,
                "warnings": [], "warning_count": 0,
            }),
            ("error", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("synthetic QA scan failure"))),
        ):
            with self.subTest(outcome=label):
                closed_states.clear()
                with patch.object(server_module, "Store", SpyStore), \
                        patch.object(server_module.native_scanner, "scan_routes", side_effect=fake_scan):
                    _code, _text, started = self.request_raw(
                        "POST", "/api/scanner/run",
                        {"route_ids": ["QA_ROUTE"], "include_scenarios": False}, status=200,
                    )
                    job = wait_job(started["job_id"])
                self.assertEqual(job["state"], label)
                self.assertTrue(closed_states, "worker store close was not observed")
                for states in closed_states:
                    self.assertEqual(
                        states.get(started["job_id"]), "running",
                        f"worker published {label} before closing its store",
                    )

    def get_job(self, job_id: str) -> tuple[int, str]:
        code, text, _payload = self.request_raw("GET", f"/api/scanner/jobs/{job_id}", status=200)
        return code, text


class ResetFreshStateQATests(ResetCase):
    def test_new_db_state_and_health_after_reset(self):
        self.do_reset(False, False, status=200)
        state = self.state()
        self.assertIs(state["fresh_start"], True)
        flags = {item["id"]: item["done"] for item in state["checklist"]}
        self.assertEqual(flags, {
            "railworks_root_valid": False,
            "baseline_scan_done": False,
            "library_root_configured": False,
            "no_legacy_adopted_mods": True,
            "first_package_installed": False,
        })
        self.assertEqual(state["summary"]["mods"], 0)
        self.assertEqual(state["summary"]["scanner_scans"], 0)

        _code, _text, health = self.request_raw("GET", "/api/health", status=200)
        self.assertIs(health["ok"], True)
        self.assertEqual(health["version"], "0.7.0")
        self.assertEqual(health["db"], str(self.db))
        self.assertEqual(self.tree_snapshot(self.game), self.game_before)


# ---------------------------------------------------------------------------
# Checklist
# ---------------------------------------------------------------------------

class ChecklistCase(ServerCase):
    CHECKLIST_IDS = [
        "railworks_root_valid",
        "baseline_scan_done",
        "library_root_configured",
        "no_legacy_adopted_mods",
        "first_package_installed",
    ]
    TARGETS = {
        "railworks_root_valid": "settings",
        "baseline_scan_done": "scanner",
        "library_root_configured": "settings",
        "no_legacy_adopted_mods": "mods",
        "first_package_installed": "install",
    }

    def setUp(self):
        super().setUp()
        store = Store(self.db)
        try:
            store.set_setting("fresh_start", "1")
            store.set_setting("railworks_root", str(self.temp / "absent-railworks"))
            store.set_setting("library_roots", "[]")
        finally:
            store.close()

    def set_setting(self, key: str, value: str) -> None:
        store = Store(self.db)
        try:
            store.set_setting(key, value)
        finally:
            store.close()

    def flags(self) -> dict:
        return {item["id"]: item["done"] for item in self.state()["checklist"]}

    def create_mod(self, **fields) -> int:
        store = Store(self.db)
        try:
            return store.create_mod(**fields)
        finally:
            store.close()

    def update_mod(self, mod_id: int, **fields) -> None:
        store = Store(self.db)
        try:
            store.update_mod(mod_id, **fields)
        finally:
            store.close()


class ChecklistQATests(ChecklistCase):
    def test_checklist_shape_ids_targets_labels_and_initial_flags(self):
        state = self.state()
        self.assertIs(state["fresh_start"], True)
        checklist = state["checklist"]
        self.assertEqual([item["id"] for item in checklist], self.CHECKLIST_IDS)
        self.assertEqual(len({item["id"] for item in checklist}), 5)
        for item in checklist:
            self.assertEqual(set(item), {"id", "label", "done", "target"})
            self.assertIsInstance(item["label"], str)
            self.assertTrue(item["label"].strip())
            self.assertIsInstance(item["done"], bool)
            self.assertEqual(item["target"], self.TARGETS[item["id"]])
        self.assertEqual({item["id"]: item["done"] for item in checklist}, {
            "railworks_root_valid": False,
            "baseline_scan_done": False,
            "library_root_configured": False,
            "no_legacy_adopted_mods": True,
            "first_package_installed": False,
        })

    def test_railworks_root_validity_is_computed_live(self):
        self.assertIs(self.flags()["railworks_root_valid"], False)

        content_only = self.temp / "ContentOnlyRW"
        (content_only / "Content" / "Routes").mkdir(parents=True)
        self.set_setting("railworks_root", str(content_only))
        self.assertIs(self.flags()["railworks_root_valid"], True)

        self.set_setting("railworks_root", str(self.game))
        self.assertIs(self.flags()["railworks_root_valid"], True)

        a_file = self.temp / "not-a-folder.txt"
        a_file.write_text("file", encoding="utf-8")
        self.set_setting("railworks_root", str(a_file))
        self.assertIs(self.flags()["railworks_root_valid"], False)

        empty_dir = self.temp / "EmptyRW"
        empty_dir.mkdir()
        self.set_setting("railworks_root", str(empty_dir))
        self.assertIs(self.flags()["railworks_root_valid"], False)

        self.set_setting("railworks_root", str(self.temp / "does-not-exist"))
        self.assertIs(self.flags()["railworks_root_valid"], False)

    def test_baseline_scan_done_tracks_stored_scan_rows(self):
        self.assertIs(self.flags()["baseline_scan_done"], False)
        store = Store(self.db)
        try:
            store.replace_scan({
                "scan_key": "qa-route-1", "kind": 1, "route_id": "QA_ROUTE",
                "scanned_at": "2026-12-24T18:00:00", "files_inspected": 1,
                "references_found": 1,
                "assets": [{
                    "asset_path": "Assets/QA/Thing.bin",
                    "provider": "QAP", "product": "QAPack",
                    "blueprint_id": "BP1",
                }],
            })
        finally:
            store.close()
        self.assertIs(self.flags()["baseline_scan_done"], True)

        store = Store(self.db)
        try:
            store.clear_scans()
        finally:
            store.close()
        self.assertIs(self.flags()["baseline_scan_done"], False)

        store = Store(self.db)
        try:
            store.replace_scan({
                "scan_key": "qa-route-2", "kind": 0, "route_id": "QA_ROUTE_2",
                "scanned_at": "2026-12-24T18:05:00", "files_inspected": 0,
                "references_found": 0, "assets": [],
            })
        finally:
            store.close()
        self.assertIs(self.flags()["baseline_scan_done"], True)

    def test_library_root_configuration_tracks_real_roots(self):
        for value, expected in (
            ("[]", False),
            (json.dumps([""]), False),
            (json.dumps(["   "]), False),
            (json.dumps([str(self.library)]), True),
            (json.dumps([str(self.library), ""]), True),
        ):
            with self.subTest(value=value):
                self.set_setting("library_roots", value)
                self.assertIs(self.flags()["library_root_configured"], expected)

    def test_adopted_and_first_package_transitions(self):
        flags = self.flags()
        self.assertIs(flags["no_legacy_adopted_mods"], True)
        self.assertIs(flags["first_package_installed"], False)

        # An adopted folder-manual mod with status installed still counts as legacy,
        # and must not satisfy "first package installed".
        adopted = self.create_mod(
            uid="qa-adopted-installed", name="QA Adopted Installed",
            source_type="folder-manual", status="installed",
        )
        flags = self.flags()
        self.assertIs(flags["no_legacy_adopted_mods"], False)
        self.assertIs(flags["first_package_installed"], False)

        self.update_mod(adopted, status="uninstalled")
        flags = self.flags()
        self.assertIs(flags["no_legacy_adopted_mods"], True)
        self.assertIs(flags["first_package_installed"], False)

        packaged = self.create_mod(
            uid="qa-package-zip", name="QA Zip Package",
            source_type="zip", status="installed",
        )
        flags = self.flags()
        self.assertIs(flags["no_legacy_adopted_mods"], True)
        self.assertIs(flags["first_package_installed"], True)

        for status, expected in (
            ("failed", False),
            ("partial", True),
            ("installed", True),
            ("removed", False),
            ("uninstalled", False),
        ):
            with self.subTest(zip_status=status):
                self.update_mod(packaged, status=status)
                self.assertIs(self.flags()["first_package_installed"], expected)

        rwp = self.create_mod(
            uid="qa-package-rwp", name="QA RWP Package",
            source_type="rwp", status="installed",
        )
        self.assertIs(self.flags()["first_package_installed"], True)

        legacy = self.create_mod(
            uid="qa-legacy-manual", name="QA Legacy Manual",
            source_type="folder-manual", status="manual",
        )
        flags = self.flags()
        self.assertIs(flags["no_legacy_adopted_mods"], False)
        self.assertIs(flags["first_package_installed"], True)

        self.update_mod(legacy, status="removed")
        self.assertIs(self.flags()["no_legacy_adopted_mods"], True)
        self.assertIs(self.flags()["first_package_installed"], True)
        self.assertTrue(rwp > 0)

    def test_partial_exe_run_only_counts_after_captured_files(self):
        exe_id = self.create_mod(
            uid="qa-exe-cancelled", name="QA Cancelled EXE",
            source_type="exe-run", status="partial",
        )
        self.assertIs(self.flags()["first_package_installed"], False)

        store = Store(self.db)
        try:
            store.add_mod_file(exe_id, "Assets/QA/captured.bin", "0" * 64, 8, "installed")
        finally:
            store.close()
        self.assertIs(self.flags()["first_package_installed"], True)

        zip_id = self.create_mod(
            uid="qa-zip-partial", name="QA Partial Zip",
            source_type="zip", status="partial",
        )
        self.assertTrue(zip_id > exe_id)
        self.assertIs(self.flags()["first_package_installed"], True)

        store = Store(self.db)
        try:
            store.update_mod(exe_id, status="failed")
            store.update_mod(zip_id, status="partial")
        finally:
            store.close()
        self.assertIs(self.flags()["first_package_installed"], True)

    def test_launched_with_fresh_summary_reflects_launch_env(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TSCMM_FRESH_LAUNCH", None)
            self.assertIs(self.state()["summary"]["launched_with_fresh"], False)
            os.environ["TSCMM_FRESH_LAUNCH"] = "1"
            self.assertIs(self.state()["summary"]["launched_with_fresh"], True)
            os.environ["TSCMM_FRESH_LAUNCH"] = "0"
            self.assertIs(self.state()["summary"]["launched_with_fresh"], False)

    def test_fresh_start_flag_boolean_parsing(self):
        for value, expected in (
            ("1", True), ("true", True), ("TRUE", True), (" yes ", True), ("on", True),
            ("0", False), ("false", False), ("no", False), ("off", False),
            ("", False), ("random", False),
        ):
            with self.subTest(value=value):
                self.set_setting("fresh_start", value)
                self.assertIs(self.state()["fresh_start"], expected)

    def test_health_version_is_0_7_0(self):
        self.assertEqual(APP_VERSION, "0.7.0")
        self.assertEqual(tscmod.__version__, "0.7.0")
        _code, _text, health = self.request_raw("GET", "/api/health", status=200)
        self.assertIs(health["ok"], True)
        self.assertEqual(health["version"], "0.7.0")
        self.assertEqual(health["db"], str(self.db))
        state = self.state()
        self.assertEqual(state["config"]["resolved"]["app_version"], "0.7.0")


if __name__ == "__main__":
    unittest.main()
