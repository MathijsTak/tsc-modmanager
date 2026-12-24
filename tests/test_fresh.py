"""Sprint 4 Fresh Start tests: launcher, reset API, archive, checklist."""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import app
from tscmod import config, fresh
from tscmod.server import APP_VERSION, serve
from tscmod.store import Store


DUMMY_KEY = "DUMMY-KEY-SYNTHETIC-0001"
FRESH_NAME = re.compile(r"^TscModManager-Fresh-\d{8}-\d{6}(-\d+)?$")
ARCHIVE_NAME = re.compile(r"^archive-\d{8}-\d{6}(-\d+)?$")


class FakeServer:
    def __init__(self, db_path: str, port: int):
        self.db_path = db_path
        self.server_port = port

    def serve_forever(self, poll_interval: float = 0.3) -> None:
        return None

    def server_close(self) -> None:
        return None


class LauncherTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-fresh-launch-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        env = patch.dict("os.environ", {"TSCMM_DATA": str(self.temp / "normal" / "TscModManager")})
        env.start()
        self.addCleanup(env.stop)
        self.calls: list[dict] = []

    def fake_serve(self, port=8765, host="127.0.0.1", db_path=None):
        path = db_path or str(config.db_path())
        Store(path).close()
        self.calls.append({"port": port, "host": host, "db_path": path})
        return FakeServer(path, port)

    def run_app(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with patch("tscmod.server.serve", side_effect=self.fake_serve), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = app.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_fresh_default_parent_names_dir_sets_flag_and_banner(self):
        started = datetime.now(timezone.utc).replace(microsecond=0)
        code, out, err = self.run_app(["--fresh", "--no-browser"])
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        target = Path(os.environ["TSCMM_DATA"])
        self.assertTrue(FRESH_NAME.match(target.name), target.name)
        self.assertEqual(target.parent, self.temp / "normal")
        self.assertTrue(target.is_dir())
        stamp = datetime.strptime(target.name.removeprefix("TscModManager-Fresh-"), "%Y%m%d-%H%M%S")
        delta = abs((stamp.replace(tzinfo=timezone.utc) - started).total_seconds())
        self.assertLessEqual(delta, 5)
        db = target / "modmanager.db"
        self.assertTrue(db.is_file())
        store = Store(db)
        try:
            self.assertEqual(store.get_setting("fresh_start"), "1")
        finally:
            store.close()
        self.assertEqual(self.calls[0]["db_path"], str(db))
        self.assertEqual(os.environ.get("TSCMM_FRESH_LAUNCH"), "1")
        self.assertIn(str(target), out)
        self.assertIn(str(db), out)
        # The parent directory itself never became the database target.
        self.assertFalse((target.parent / "modmanager.db").exists())

    def test_fresh_with_data_uses_data_as_parent_not_target(self):
        parent = self.temp / "Explicit Parent"
        code, out, err = self.run_app(["--fresh", "--data", str(parent), "--no-browser"])
        self.assertEqual(code, 0, err)
        target = Path(os.environ["TSCMM_DATA"])
        self.assertEqual(target.parent, parent.resolve())
        self.assertNotEqual(target, parent.resolve())
        self.assertTrue(FRESH_NAME.match(target.name), target.name)
        self.assertFalse((parent / "modmanager.db").exists())
        self.assertTrue((target / "modmanager.db").is_file())
        self.assertIn(str(target), out)
        store = Store(target / "modmanager.db")
        try:
            self.assertEqual(store.get_setting("fresh_start"), "1")
        finally:
            store.close()

    def test_data_only_behaves_as_before(self):
        custom = self.temp / "Custom Data"
        code, _out, err = self.run_app(["--data", str(custom), "--no-browser"])
        self.assertEqual(code, 0, err)
        self.assertEqual(os.environ["TSCMM_DATA"], os.path.abspath(custom))
        self.assertEqual(self.calls[0]["db_path"], str(custom / "modmanager.db"))
        self.assertTrue((custom / "modmanager.db").is_file())
        self.assertFalse(any(FRESH_NAME.match(p.name) for p in self.temp.rglob("*") if p.is_dir()))
        store = Store(custom / "modmanager.db")
        try:
            self.assertEqual(store.get_setting("fresh_start"), "0")
        finally:
            store.close()

    def test_fresh_mkdir_failure_is_nonzero_and_never_starts_server(self):
        not_a_dir = self.temp / "not-a-dir"
        not_a_dir.write_text("file", encoding="utf-8")
        code, _out, err = self.run_app(["--fresh", "--data", str(not_a_dir), "--no-browser"])
        self.assertNotEqual(code, 0)
        self.assertIn("Fresh Start data directory", err)
        self.assertEqual(self.calls, [])


class NamingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-fresh-name-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        env = patch.dict("os.environ", {"TSCMM_DATA": str(self.temp / "manager")})
        env.start()
        self.addCleanup(env.stop)

    def test_fresh_data_dir_utc_name_and_collision_suffix(self):
        now = datetime(2026, 12, 24, 18, 8, 9, tzinfo=timezone.utc)
        first = config.fresh_data_dir(parent=self.temp, now=now)
        second = config.fresh_data_dir(parent=self.temp, now=now)
        third = config.fresh_data_dir(parent=self.temp, now=now)
        self.assertEqual(first.name, "TscModManager-Fresh-20261224-180809")
        self.assertEqual(second.name, "TscModManager-Fresh-20261224-180809-2")
        self.assertEqual(third.name, "TscModManager-Fresh-20261224-180809-3")
        self.assertEqual(len({first, second, third}), 3)
        for path in (first, second, third):
            self.assertTrue(path.is_dir())
            self.assertEqual(list(path.iterdir()), [])

    def test_data_parent_uses_normal_parent_or_override_parent(self):
        self.assertEqual(config.data_parent(), self.temp)
        override = self.temp / "elsewhere" / "TscModManager"
        with patch.dict("os.environ", {"TSCMM_DATA": str(override)}):
            self.assertEqual(config.data_parent(), override.parent)

    def test_archive_dir_name_and_collision_suffix(self):
        now = datetime(2026, 12, 24, 18, 8, 9, tzinfo=timezone.utc)
        first = fresh.create_archive_dir(self.temp, now=now)
        second = fresh.create_archive_dir(self.temp, now=now)
        self.assertEqual(first.name, "archive-20261224-180809")
        self.assertEqual(second.name, "archive-20261224-180809-2")
        self.assertTrue(ARCHIVE_NAME.match(first.name))
        self.assertTrue(first.is_dir() and second.is_dir())

    def test_archive_sources_include_journal_wal_and_shm(self):
        db = self.temp / "manager" / "modmanager.db"
        names = [p.name for p in fresh._archive_sources(db, self.temp / "manager")]
        self.assertIn("modmanager.db-journal", names)
        self.assertIn("modmanager.db-wal", names)
        self.assertIn("modmanager.db-shm", names)
        self.assertLess(names.index("modmanager.db-journal"), names.index("modmanager.db"))
        self.assertEqual(names[-1], "modmanager.db")
        self.assertIn("staging", names)
        self.assertIn("backups", names)
        self.assertIn("trash", names)


class ResetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-fresh-reset-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        self.data = self.temp / "Manager Data"
        self.db = self.data / "modmanager.db"
        self.game = self.temp / "Fake RailWorks"
        (self.game / "Assets" / "Synthetic").mkdir(parents=True)
        (self.game / "Content" / "Routes").mkdir(parents=True)
        (self.game / "Assets" / "Synthetic" / "sentinel.bin").write_bytes(b"synthetic asset")
        (self.game / "sentinel-game-file.txt").write_text("do not touch", encoding="utf-8")
        self.lib = self.temp / "Library"
        self.lib.mkdir()
        self.env = patch.dict("os.environ", {"TSCMM_DATA": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.api = serve(port=0, host="127.0.0.1", db_path=str(self.db))
        self.addCleanup(self.api.server_close)
        self.thread = threading.Thread(
            target=self.api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.seed_manager()
        self.game_before = self.snapshot_tree(self.game)

    def stop_server(self):
        self.api.shutdown()
        self.thread.join(timeout=5)

    def snapshot_tree(self, root: Path) -> dict:
        result = {}
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_dir():
                result[rel] = ("dir", None)
            else:
                result[rel] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
        return result

    def seed_manager(self, *, fresh_start="0", retries="7", key_value=DUMMY_KEY, key_label="Synthetic Vendor"):
        store = Store(self.db)
        try:
            for existing in store.list_keys():
                store.delete_key(existing["id"])
            store.set_setting("railworks_root", str(self.game))
            store.set_setting("library_roots", json.dumps([str(self.lib)]))
            store.set_setting("max_retries", retries)
            store.set_setting("fresh_start", fresh_start)
            if key_value:
                store.add_key(key_label, key_value, "Synthetic Section", "dummy fixture")
            store.create_mod(
                uid="old-adopted", name="Old Adopted", source_type="folder-manual",
                status="manual",
            )
            store.log("seed", "synthetic seed row")
        finally:
            store.close()
        for sub, filename, payload in (
            ("staging", "pending.txt", b"staged payload"),
            ("backups", "backup.txt", b"backup payload"),
            ("trash", "trashed.txt", b"trash payload"),
        ):
            target = self.data / sub / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)

    def request(self, method: str, path: str, data=None, *, status=200) -> dict:
        with closing(http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=10)) as client:
            body = None if data is None else json.dumps(data).encode("utf-8")
            client.request(method, path, body, {"Content-Type": "application/json", "X-TSC-Local": "1"})
            with client.getresponse() as response:
                raw = response.read()
                self.assertEqual(response.status, status, raw.decode("utf-8", errors="replace"))
                return json.loads(raw)

    def reset_request(self, keep_settings: bool, keep_keys: bool, *, status=200) -> dict:
        return self.request(
            "POST", "/api/fresh/reset",
            {"confirm": "FRESH", "keep_settings": keep_settings, "keep_keys": keep_keys},
            status=status,
        )

    def archive_dirs(self) -> list[Path]:
        if not self.data.exists():
            return []
        return sorted(p for p in self.data.iterdir() if p.is_dir() and p.name.startswith("archive-"))

    def read_db(self, path: Path) -> dict:
        with closing(sqlite3.connect(path)) as conn:
            return {
                "settings": dict(conn.execute("SELECT key,value FROM settings").fetchall()),
                "keys": conn.execute("SELECT label,value FROM keys ORDER BY id").fetchall(),
                "mods": conn.execute("SELECT name,source_type,status FROM mods ORDER BY id").fetchall(),
            }

    def test_validation_rejects_bad_confirm_and_non_bool_flags(self):
        good = {"confirm": "FRESH", "keep_settings": False, "keep_keys": False}
        cases = [
            {k: v for k, v in good.items() if k != "confirm"},
            {**good, "confirm": "fresh"},
            {**good, "confirm": "FRESH "},
            {**good, "confirm": 1},
            {**good, "keep_settings": 0},
            {**good, "keep_settings": 1},
            {**good, "keep_settings": "true"},
            {**good, "keep_keys": 0},
            {**good, "keep_keys": "false"},
            {k: v for k, v in good.items() if k != "keep_keys"},
            {k: v for k, v in good.items() if k != "keep_settings"},
        ]
        for body in cases:
            with self.subTest(body=body):
                payload = self.request("POST", "/api/fresh/reset", body, status=400)
                self.assertFalse(payload["ok"])
                self.assertIn("error", payload)
        self.assertEqual(self.archive_dirs(), [])
        self.assertTrue((self.data / "staging" / "pending.txt").is_file())
        self.assertTrue(self.db.is_file())
        state = Store(self.db)
        try:
            self.assertEqual(state.get_setting("max_retries"), "7")
            self.assertEqual(len(state.list_keys()), 1)
        finally:
            state.close()
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_running_scan_job_blocks_with_409_and_finished_job_allows(self):
        with self.api.jobs_lock:
            self.api.jobs["test-job"] = {"id": "test-job", "state": "running"}
        payload = self.reset_request(False, False, status=409)
        self.assertIn("scan", payload["error"].lower())
        self.assertEqual(self.archive_dirs(), [])
        self.assertTrue((self.data / "staging" / "pending.txt").is_file())
        store = Store(self.db)
        try:
            self.assertEqual(store.get_setting("max_retries"), "7")
            self.assertEqual(len(store.list_keys()), 1)
        finally:
            store.close()
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

        with self.api.jobs_lock:
            self.api.jobs["test-job"]["state"] = "done"
        ok = self.reset_request(False, False)
        self.assertEqual(len(self.archive_dirs()), 1)
        self.assertTrue(Path(ok["archive_path"]).is_dir())

    def test_reset_archives_everything_creates_fresh_db_and_never_touches_game(self):
        old_archive = self.data / "archive-19991231-235959"
        old_archive.mkdir(parents=True)
        (old_archive / "keep.txt").write_text("older archive must survive", encoding="utf-8")
        payload = self.reset_request(False, False)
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
        self.assertTrue((self.data / "modmanager.db").is_file())
        for rel in ("modmanager.db", "staging/pending.txt", "backups/backup.txt", "trash/trashed.txt"):
            self.assertTrue((archive / rel).is_file(), rel)
        for name in ("staging", "backups", "trash"):
            self.assertFalse((self.data / name).exists(), name)
        self.assertEqual((archive / "staging" / "pending.txt").read_bytes(), b"staged payload")
        self.assertTrue((old_archive / "keep.txt").is_file())
        self.assertEqual((old_archive / "keep.txt").read_text(encoding="utf-8"), "older archive must survive")

        old = self.read_db(archive / "modmanager.db")
        self.assertEqual(old["settings"]["max_retries"], "7")
        self.assertEqual(old["settings"]["railworks_root"], str(self.game))
        self.assertEqual(old["keys"], [("Synthetic Vendor", DUMMY_KEY)])
        self.assertEqual(old["mods"], [("Old Adopted", "folder-manual", "manual")])

        store = Store(self.db)
        try:
            self.assertEqual(store.get_setting("fresh_start"), "1")
            self.assertTrue(fresh.is_fresh(store))
            self.assertEqual(store.get_setting("max_retries"), "5")
            self.assertNotIn("max_retries", store.stored_settings())
            self.assertNotEqual(store.get_setting("railworks_root"), str(self.game))
            self.assertEqual(store.list_keys(), [])
            self.assertEqual(store.list_mods(), [])
            activity = store.recent_activity(20)
            reset_rows = [row for row in activity if row["action"] == "fresh.reset"]
            self.assertEqual(len(reset_rows), 1)
            self.assertIn(str(archive), reset_rows[0]["detail"])
            self.assertIn("kept_settings=False", reset_rows[0]["detail"])
            for row in activity:
                self.assertNotIn(DUMMY_KEY, row["detail"])
        finally:
            store.close()
        self.assertNotIn(DUMMY_KEY, json.dumps(payload))
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_reset_skips_absent_staging_backups_trash(self):
        for name in ("staging", "backups", "trash"):
            shutil.rmtree(self.data / name)
        payload = self.reset_request(False, False)
        archive = Path(payload["archive_path"])
        self.assertTrue((archive / "modmanager.db").is_file())
        for name in ("staging", "backups", "trash"):
            self.assertFalse((archive / name).exists(), name)
        self.assertTrue(self.db.is_file())
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_keep_settings_and_keys_combinations(self):
        combos = [(False, False), (True, False), (False, True), (True, True)]
        archives = []
        for index, (keep_settings, keep_keys) in enumerate(combos):
            with self.subTest(keep_settings=keep_settings, keep_keys=keep_keys):
                retries = f"{10 + index}"
                self.seed_manager(
                    fresh_start="0", retries=retries,
                    key_value=f"DUMMY-KEY-COMBO-{index}", key_label=f"Vendor {index}",
                )
                payload = self.reset_request(keep_settings, keep_keys)
                self.assertEqual(
                    set(payload),
                    {"archive_path", "database_path", "kept_settings", "kept_keys"},
                )
                self.assertIs(payload["kept_settings"], keep_settings)
                self.assertIs(payload["kept_keys"], keep_keys)
                archive = Path(payload["archive_path"])
                archives.append(archive)
                self.assertTrue((archive / "modmanager.db").is_file())
                self.assertTrue((archive / "staging" / "pending.txt").is_file())
                store = Store(self.db)
                try:
                    self.assertEqual(store.get_setting("fresh_start"), "1")
                    if keep_settings:
                        self.assertEqual(store.get_setting("max_retries"), retries)
                        self.assertEqual(store.get_setting("railworks_root"), str(self.game))
                        self.assertEqual(
                            config.parse_library_roots(store.get_setting("library_roots")),
                            [str(self.lib)],
                        )
                        self.assertEqual(store.stored_settings().get("fresh_start"), "1")
                    else:
                        self.assertEqual(store.get_setting("max_retries"), "5")
                        self.assertNotIn("max_retries", store.stored_settings())
                    keys = store.list_keys()
                    if keep_keys:
                        self.assertEqual(
                            [(k["label"], k["value"]) for k in keys],
                            [(f"Vendor {index}", f"DUMMY-KEY-COMBO-{index}")],
                        )
                    else:
                        self.assertEqual(keys, [])
                finally:
                    store.close()
                self.assertNotIn(DUMMY_KEY, json.dumps(payload))
                self.assertNotIn(f"DUMMY-KEY-COMBO-{index}", json.dumps(payload))
        self.assertEqual(len(set(archives)), len(combos))
        for archive in archives:
            self.assertTrue(archive.is_dir())
            self.assertTrue((archive / "modmanager.db").is_file())
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_stale_journal_is_archived_with_db(self):
        journal = self.data / "modmanager.db-journal"
        real_store = Store(self.db)
        test = self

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
                journal.write_bytes(b"synthetic hot journal")

        payload = fresh.reset(JournalStore(), keep_settings=False, keep_keys=False)
        archive = Path(payload["archive_path"])
        self.assertTrue((archive / "modmanager.db-journal").is_file())
        self.assertFalse(journal.exists())
        self.assertTrue(self.db.is_file())
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_overlapping_railworks_root_is_refused_without_changes(self):
        cases = [
            str(self.temp),                  # railworks root contains the data dir
            str(self.data),                  # railworks root equals the data dir
            str(self.data / "Game Tree"),    # railworks root inside the data dir
        ]
        for root in cases:
            with self.subTest(root=root):
                store = Store(self.db)
                try:
                    store.set_setting("railworks_root", root)
                finally:
                    store.close()
                payload = self.reset_request(True, True, status=400)
                self.assertFalse(payload["ok"])
                self.assertIn("RailWorks", payload["error"])
                self.assertEqual(self.archive_dirs(), [])
                self.assertTrue((self.data / "staging" / "pending.txt").is_file())
                store = Store(self.db)
                try:
                    self.assertEqual(store.get_setting("max_retries"), "7")
                    self.assertEqual(len(store.list_keys()), 1)
                    self.assertEqual(store.get_setting("railworks_root"), root)
                finally:
                    store.close()
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_temp_db_build_failure_leaves_old_db_active(self):
        real_store = fresh.Store

        def flaky_store(path=None):
            if path is not None and str(path).endswith(".new"):
                raise OSError("synthetic temp build failure")
            return real_store(path)

        with patch("tscmod.fresh.Store", side_effect=flaky_store):
            payload = self.reset_request(True, True, status=500)
        self.assertIn("synthetic temp build failure", payload["error"])
        self.assertTrue(self.db.is_file())
        self.assertFalse((self.data / "modmanager.db.new").exists())
        self.assertTrue((self.data / "staging" / "pending.txt").is_file())
        store = Store(self.db)
        try:
            self.assertEqual(store.get_setting("max_retries"), "7")
            self.assertEqual(len(store.list_keys()), 1)
        finally:
            store.close()
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    @unittest.skipIf(os.name == "nt", "POSIX directory/file modes only")
    def test_archive_dir_0700_and_new_db_0600(self):
        payload = self.reset_request(False, False)
        archive = Path(payload["archive_path"])
        self.assertEqual(archive.stat().st_mode & 0o077, 0)
        self.assertEqual(self.db.stat().st_mode & 0o077, 0)
        self.assertTrue(self.db.stat().st_mode & 0o600 == 0o600)
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)

    def test_partial_archive_failure_rolls_back_and_keeps_active_db(self):
        real_move = shutil.move
        failed = {"done": False}

        def flaky_move(src, dst):
            if Path(src).name == "modmanager.db" and not failed["done"]:
                failed["done"] = True
                raise OSError("synthetic archive failure")
            return real_move(src, dst)

        with patch("tscmod.fresh.shutil.move", side_effect=flaky_move):
            payload = self.reset_request(False, False, status=500)
        self.assertIn("Archiving failed", payload["error"])
        self.assertTrue(failed["done"])
        self.assertTrue(self.db.is_file())
        for rel in ("staging/pending.txt", "backups/backup.txt", "trash/trashed.txt"):
            self.assertTrue((self.data / rel).is_file(), rel)
        store = Store(self.db)
        try:
            self.assertEqual(store.get_setting("max_retries"), "7")
            self.assertEqual(len(store.list_keys()), 1)
        finally:
            store.close()
        for archive in self.archive_dirs():
            self.assertEqual(list(archive.rglob("*")), [])
        self.assertEqual(self.snapshot_tree(self.game), self.game_before)


class ChecklistTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-fresh-check-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        self.data = self.temp / "Manager Data"
        self.db = self.data / "modmanager.db"
        self.game = self.temp / "Fake RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        self.lib = self.temp / "Library"
        self.lib.mkdir()
        self.env = patch.dict("os.environ", {"TSCMM_DATA": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.api = serve(port=0, host="127.0.0.1", db_path=str(self.db))
        self.addCleanup(self.api.server_close)
        self.thread = threading.Thread(
            target=self.api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self.stop_server)
        store = Store(self.db)
        try:
            store.set_setting("fresh_start", "1")
        finally:
            store.close()

    def stop_server(self):
        self.api.shutdown()
        self.thread.join(timeout=5)

    def state(self) -> dict:
        with closing(http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=10)) as client:
            client.request("GET", "/api/state", None, {"X-TSC-Local": "1"})
            with client.getresponse() as response:
                raw = response.read()
                self.assertEqual(response.status, 200, raw.decode("utf-8", errors="replace"))
                return json.loads(raw)

    def by_id(self, state: dict) -> dict:
        return {item["id"]: item for item in state["checklist"]}

    def test_checklist_computed_live_from_state(self):
        state = self.state()
        self.assertIs(state["fresh_start"], True)
        self.assertEqual(
            [item["id"] for item in state["checklist"]],
            [
                "railworks_root_valid",
                "baseline_scan_done",
                "library_root_configured",
                "no_legacy_adopted_mods",
                "first_package_installed",
            ],
        )
        for item in state["checklist"]:
            self.assertEqual(set(item), {"id", "label", "done", "target"})
            self.assertTrue(item["label"])
            self.assertIsInstance(item["done"], bool)
        items = self.by_id(state)
        self.assertEqual(items["railworks_root_valid"]["target"], "settings")
        self.assertEqual(items["baseline_scan_done"]["target"], "scanner")
        self.assertEqual(items["library_root_configured"]["target"], "settings")
        self.assertEqual(items["no_legacy_adopted_mods"]["target"], "mods")
        self.assertEqual(items["first_package_installed"]["target"], "install")
        self.assertIs(items["railworks_root_valid"]["done"], False)
        self.assertIs(items["baseline_scan_done"]["done"], False)
        self.assertIs(items["library_root_configured"]["done"], False)
        self.assertIs(items["no_legacy_adopted_mods"]["done"], True)
        self.assertIs(items["first_package_installed"]["done"], False)

        store = Store(self.db)
        try:
            store.set_setting("railworks_root", str(self.game))
            store.set_setting("library_roots", json.dumps([str(self.lib)]))
            store.replace_scan({
                "scan_key": "route-synthetic", "kind": 1, "route_id": "ROUTE1",
                "scanned_at": "2026-12-24T18:00:00", "files_inspected": 0,
                "references_found": 0, "assets": [],
            })
        finally:
            store.close()
        items = self.by_id(self.state())
        self.assertIs(items["railworks_root_valid"]["done"], True)
        self.assertIs(items["baseline_scan_done"]["done"], True)
        self.assertIs(items["library_root_configured"]["done"], True)
        self.assertIs(items["no_legacy_adopted_mods"]["done"], True)
        self.assertIs(items["first_package_installed"]["done"], False)

        store = Store(self.db)
        try:
            adopted_id = store.create_mod(
                uid="adopt-1", name="Legacy Adopt", source_type="folder-manual", status="manual",
            )
            installed_id = store.create_mod(
                uid="pkg-1", name="Installed Package", source_type="zip", status="installed",
            )
            store.create_mod(
                uid="failed-1", name="Failed Package", source_type="rwp", status="failed",
            )
        finally:
            store.close()
        items = self.by_id(self.state())
        self.assertIs(items["no_legacy_adopted_mods"]["done"], False)
        self.assertIs(items["first_package_installed"]["done"], True)

        store = Store(self.db)
        try:
            store.update_mod(adopted_id, status="uninstalled")
            store.update_mod(installed_id, status="partial")
        finally:
            store.close()
        items = self.by_id(self.state())
        self.assertIs(items["no_legacy_adopted_mods"]["done"], True)
        self.assertIs(items["first_package_installed"]["done"], True)

        store = Store(self.db)
        try:
            store.update_mod(installed_id, status="failed")
        finally:
            store.close()
        items = self.by_id(self.state())
        self.assertIs(items["first_package_installed"]["done"], False)

        # A cancelled EXE installer leaves a partial exe-run mod with zero files.
        store = Store(self.db)
        try:
            cancelled_id = store.create_mod(
                uid="exe-cancelled", name="Cancelled EXE", source_type="exe-run", status="partial",
            )
        finally:
            store.close()
        items = self.by_id(self.state())
        self.assertIs(items["first_package_installed"]["done"], False)

        store = Store(self.db)
        try:
            store.add_mod_file(cancelled_id, "Assets/Example/a.bin", "abc", 1, "installed")
        finally:
            store.close()
        items = self.by_id(self.state())
        self.assertIs(items["first_package_installed"]["done"], True)

        store = Store(self.db)
        try:
            store.update_mod(cancelled_id, status="failed")
        finally:
            store.close()

        store = Store(self.db)
        try:
            store.clear_scans()
            store.set_setting("fresh_start", "0")
        finally:
            store.close()
        state = self.state()
        self.assertIs(state["fresh_start"], False)
        self.assertIs(self.by_id(state)["baseline_scan_done"]["done"], False)

    def test_state_summary_launched_with_fresh_flag(self):
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("TSCMM_FRESH_LAUNCH", None)
            self.assertIs(self.state()["summary"]["launched_with_fresh"], False)
            os.environ["TSCMM_FRESH_LAUNCH"] = "1"
            self.assertIs(self.state()["summary"]["launched_with_fresh"], True)
            os.environ["TSCMM_FRESH_LAUNCH"] = "0"
            self.assertIs(self.state()["summary"]["launched_with_fresh"], False)

    def test_fresh_start_boolean_variants(self):
        for value, expected in (("1", True), ("0", False), ("true", True), ("false", False), ("", False)):
            with self.subTest(value=value):
                store = Store(self.db)
                try:
                    store.set_setting("fresh_start", value)
                finally:
                    store.close()
                self.assertIs(self.state()["fresh_start"], expected)

    def test_version_is_0_4_0_and_health_reports_it(self):
        self.assertEqual(APP_VERSION, "0.4.0")
        with closing(http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=10)) as client:
            client.request("GET", "/api/health", None, {"X-TSC-Local": "1"})
            with client.getresponse() as response:
                payload = json.loads(response.read())
        self.assertEqual(payload["version"], "0.4.0")
        import tscmod
        self.assertEqual(tscmod.__version__, "0.4.0")


if __name__ == "__main__":
    unittest.main()
