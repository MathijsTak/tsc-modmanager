"""Sprint 7 Hub reservation expiry with synthetic loopback uploads only."""
from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from hub.server import ConfigError, create_server
from test_hub_server import HubServerCase, TOKEN


def backdate(server, mod_id, hours):
    timestamp = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    stamp = timestamp.isoformat(timespec="seconds").replace("+00:00", "Z")
    with closing(sqlite3.connect(server.store.db_path)) as conn, conn:
        conn.execute(
            "UPDATE mods SET created_at = ?, updated_at = ? WHERE id = ?",
            (stamp, stamp, mod_id),
        )


class ReservationExpiryTests(HubServerCase):
    def test_sweep_preserves_ready_bytes_and_does_not_rebind_dependencies(self):
        required, data = self.reserve(name="Required Pack")
        ready, ready_bytes = self.reserve(name="Ready Route", deps=[required["slug"]])
        self.upload(ready["id"], ready_bytes)
        backdate(self.server, required["id"], 25)
        backdate(self.server, ready["id"], 48)
        before = self.get_mod(ready["id"])
        plan_url = f"/api/mods/{ready['id']}/plan"
        self.assertEqual(self.json_request("GET", plan_url)[2]["not_ready"][0]["id"], required["id"])

        self.assertEqual(self.server.store.expire_stale_reservations(), 1)
        self.assertEqual(self.server.store.expire_stale_reservations(), 0)
        self.assertEqual(self.json_request("GET", f"/api/mods/{required['id']}")[0], 404)
        self.upload(required["id"], data, expect=404)
        replacement, replacement_bytes = self.reserve(name="Required Pack", data=b"other package")
        self.assertNotEqual(replacement["slug"], required["slug"])
        self.upload(replacement["id"], replacement_bytes)

        expected = dict(before, dependencies=[{"slug": required["slug"], "name": "", "missing": True}])
        self.assertEqual(self.get_mod(ready["id"]), expected)
        status, _, downloaded = self.request("GET", ready["upload_url"])
        self.assertEqual((status, downloaded), (200, ready_bytes))
        plan = self.json_request("GET", plan_url)[2]
        self.assertFalse(plan["installable"])
        self.assertEqual(plan["missing"], [{"slug": required["slug"], "name": ""}])
        self.assertEqual(plan["not_ready"], [])

        rerequested, _ = self.reserve(name="Required Pack", data=data)
        self.assertEqual(rerequested["slug"], required["slug"])
        self.assertNotEqual(rerequested["id"], required["id"])
        self.upload(rerequested["id"], data)
        self.assertTrue(self.json_request("GET", plan_url)[2]["installable"])

    def test_fresh_failed_upload_and_same_sha_retry_keep_existing_id(self):
        reserved, data = self.reserve(name="Fresh Pack")
        backdate(self.server, reserved["id"], 1)
        before = self.get_mod(reserved["id"])
        self.upload(reserved["id"], b"x" * len(data), expect=400)
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])
        self.assertEqual(self.server.store.expire_stale_reservations(), 0)
        retried, _ = self.reserve(name="Fresh Pack", data=data)
        self.assertEqual(retried, reserved)
        self.assertEqual(self.get_mod(retried["id"]), before)
        self.upload(retried["id"], data)
        self.assertEqual(self.get_mod(retried["id"])["state"], "ready")

    def test_sweep_skips_anomalous_reserved_row_with_a_package_link(self):
        reserved, _ = self.reserve(name="Linked Pack")
        backdate(self.server, reserved["id"], 25)
        package = self.package_dir() / "linked.zip"
        package.write_bytes(b"existing bytes")
        with closing(sqlite3.connect(self.server.store.db_path)) as conn, conn:
            conn.execute(
                "UPDATE mods SET package_rel = ? WHERE id = ?", (package.name, reserved["id"])
            )
        self.assertEqual(self.server.store.expire_stale_reservations(), 0)
        self.assertEqual(self.get_mod(reserved["id"])["state"], "reserved")
        self.assertEqual(package.read_bytes(), b"existing bytes")

    def test_stale_same_sha_post_allocates_new_id_before_periodic_sweep(self):
        reserved, data = self.reserve(name="Idle Pack")
        backdate(self.server, reserved["id"], 25)
        self.upload(reserved["id"], data, expect=404)
        retried, _ = self.reserve(name="Idle Pack", data=data)
        self.assertNotEqual(retried["id"], reserved["id"])
        self.assertEqual(retried["slug"], reserved["slug"])
        self.assertEqual(self.json_request("GET", f"/api/mods/{reserved['id']}")[0], 404)
        self.upload(retried["id"], data)

    def test_active_stream_stays_pinned_while_another_reservation_expires(self):
        active, data = self.reserve(name="Active Pack")
        idle, _ = self.reserve(name="Idle Pack")
        started = threading.Event()
        make_temp = self.server.store.new_upload_temp

        def announce_temp():
            result = make_temp()
            started.set()
            return result

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        with patch.object(self.server.store, "new_upload_temp", side_effect=announce_temp):
            conn.putrequest("PUT", active["upload_url"])
            conn.putheader("Authorization", f"Bearer {TOKEN}")
            conn.putheader("Content-Length", str(len(data)))
            conn.endheaders(data[:10])
            self.assertTrue(started.wait(5), "upload never reached its temporary file")
            backdate(self.server, active["id"], 25)
            backdate(self.server, idle["id"], 25)

            self.assertEqual(self.server.store.expire_stale_reservations(), 1)
            self.assertEqual(self.get_mod(active["id"])["state"], "reserved")
            self.assertEqual(self.json_request("GET", f"/api/mods/{idle['id']}")[0], 404)
            retried, _ = self.reserve(name="Active Pack", data=data)
            self.assertEqual(retried, active)
            conn.send(data[10:])
            response = conn.getresponse()
            self.assertEqual(response.status, 200, response.read())
            response.close()
        self.assertEqual(self.get_mod(active["id"])["state"], "ready")
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])

    def test_stalled_upload_times_out_cleans_bytes_and_releases_pin(self):
        stalled, data = self.reserve(name="Stalled Pack")
        with patch("hub.server.UPLOAD_IDLE_TIMEOUT_SECONDS", 0.1):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.putrequest("PUT", stalled["upload_url"])
                conn.putheader("Authorization", f"Bearer {TOKEN}")
                conn.putheader("Content-Length", str(len(data)))
                conn.endheaders(data[:10])
                response = conn.getresponse()
                self.assertEqual(response.status, 408, response.read())
                response.close()
            finally:
                conn.close()
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])
        backdate(self.server, stalled["id"], 25)
        self.assertEqual(self.server.store.expire_stale_reservations(), 1)

    def test_server_loop_sweeps_without_incoming_request(self):
        reserved, _ = self.reserve(name="Idle Pack")
        backdate(self.server, reserved["id"], 25)
        swept = threading.Event()
        expire = self.server.store.expire_stale_reservations

        def announce_sweep():
            expire()
            swept.set()

        with patch.object(self.server.store, "expire_stale_reservations", side_effect=announce_sweep):
            self.server._next_reservation_sweep = 0
            self.assertTrue(swept.wait(5), "idle server loop did not run cleanup")
        self.assertEqual(self.json_request("GET", f"/api/mods/{reserved['id']}")[0], 404)

    def test_reopen_sweeps_reservations_using_existing_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            config = dict(host="127.0.0.1", port=0, data_dir=directory, token=TOKEN)
            with create_server(**config) as server:
                first = server.store.create_mod({"filename": "A.zip", "size": 1, "sha256": "1" * 64})
                second = server.store.create_mod({"filename": "B.zip", "size": 1, "sha256": "2" * 64})
                backdate(server, first["id"], 25)
                backdate(server, second["id"], 1)
                # Simulate the schema preceding Sprint 7.
                with closing(sqlite3.connect(server.store.db_path)) as conn, conn:
                    conn.execute("DROP TABLE expired_reservation_slugs")
                    conn.execute("DROP INDEX idx_mods_reservation_age")
            with create_server(**config) as server:
                self.assertIsNone(server.store.get_mod(first["id"]))
                self.assertEqual(server.store.get_mod(second["id"])["state"], "reserved")


class UploadOrphanRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = dict(host="127.0.0.1", port=0, data_dir=directory.name, token=TOKEN)

    @staticmethod
    def make_part(store, contents):
        fd, path = store.new_upload_temp()
        with os.fdopen(fd, "wb") as upload:
            upload.write(contents)
        return Path(path)

    def test_reopen_cleans_only_store_owned_regular_parts(self):
        ready_bytes = b"synthetic ready package"
        ready_sha = hashlib.sha256(ready_bytes).hexdigest()
        with create_server(**self.config) as first:
            store = first.store
            ready = store.create_mod({"filename": "A.zip", "size": len(ready_bytes), "sha256": ready_sha})
            source = self.make_part(store, ready_bytes)
            store.finalize_package(ready["id"], str(source), len(ready_bytes), ready_sha)
            metadata = store.get_mod(ready["id"])
            _, ready_path = store.package_file(ready["id"])
            stale = store.create_mod({"filename": "B.zip", "size": 16, "sha256": "2" * 64})
            backdate(first, stale["id"], 25)
            orphan = self.make_part(store, b"part")
            old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=25)).timestamp()
            os.utime(orphan, (old, old))
            near_misses = [
                store.tmp_dir / "operator.part",
                store.tmp_dir / "upload-short.part",
                store.tmp_dir / "upload-abcdefghi.part",
                store.tmp_dir / "upload-ABCDEF12.part",
                store.tmp_dir / "upload-abcdefgh.part.backup",
                store.packages_dir / "upload-abcdefgh.part",
            ]
            for path in near_misses:
                path.write_bytes(b"leave unchanged")
            matching_directory = store.tmp_dir / "upload-abcd1234.part"
            matching_directory.mkdir()
            child = matching_directory / "upload-abcd4321.part"
            child.write_bytes(b"do not recurse")
            ready_link = store.tmp_dir / "upload-abcd123_.part"
            try:
                os.link(ready_path, ready_link)
            except (OSError, NotImplementedError):
                ready_link = None
        with create_server(**self.config) as reopened:
            self.assertFalse(orphan.exists())
            self.assertIsNone(reopened.store.get_mod(stale["id"]))
            self.assertEqual(reopened.store.get_mod(ready["id"]), metadata)
            self.assertEqual(reopened.store.package_file(ready["id"])[1], ready_path)
            self.assertEqual(ready_path.read_bytes(), ready_bytes)
            for path in near_misses:
                self.assertEqual(path.read_bytes(), b"leave unchanged")
            self.assertEqual(child.read_bytes(), b"do not recurse")
            if ready_link is not None:
                self.assertEqual(ready_link.read_bytes(), ready_bytes)

    def test_reopen_does_not_follow_or_unlink_a_matching_symlink(self):
        with create_server(**self.config) as first:
            orphan = self.make_part(first.store, b"part")
            target = first.store.data_dir / "operator-file"
            target.write_bytes(b"untouched")
            link = first.store.tmp_dir / "upload-abc1234_.part"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation not available")
        with create_server(**self.config):
            self.assertFalse(orphan.exists())
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_bytes(), b"untouched")

    def test_reopen_refuses_redirected_upload_directory(self):
        with create_server(**self.config) as first:
            upload_dir = first.store.tmp_dir
            upload_dir.rmdir()
            target = first.store.data_dir / "operator-directory"
            target.mkdir()
            lookalike = target / "upload-abc12345.part"
            lookalike.write_bytes(b"untouched")
            try:
                upload_dir.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlink creation not available")
        with self.assertRaisesRegex(ConfigError, "upload directory"):
            with create_server(**self.config):
                self.fail("server should not use a redirected staging directory")
        self.assertEqual(list(target.iterdir()), [lookalike])
        self.assertEqual(lookalike.read_bytes(), b"untouched")

    def test_second_instance_cannot_reclaim_live_parts(self):
        with create_server(**self.config) as first:
            part = self.make_part(first.store, b"in flight")
            with self.assertRaisesRegex(ConfigError, "already in use"):
                with create_server(**self.config):
                    self.fail("the same dataset cannot be owned by two Hub instances")
            self.assertEqual(part.read_bytes(), b"in flight")
        with create_server(**self.config):
            self.assertFalse(part.exists())

    def test_reopen_after_process_exits_without_closing_store(self):
        script = (
            "import os, sys\n"
            "from hub.store import HubStore\n"
            "store = HubStore(sys.argv[1])\n"
            "fd, _ = store.new_upload_temp()\n"
            "os.write(fd, b'crash fixture')\n"
            "os._exit(0)\n"
        )
        subprocess.run(
            [sys.executable, "-c", script, self.config["data_dir"]],
            cwd=Path(__file__).resolve().parents[1], check=True, timeout=10,
        )
        upload_dir = Path(self.config["data_dir"]) / "packages" / ".tmp"
        self.assertEqual([path.read_bytes() for path in upload_dir.iterdir()], [b"crash fixture"])
        with create_server(**self.config):
            self.assertEqual(list(upload_dir.iterdir()), [])

    def test_closing_store_keeps_dataset_locked_until_active_upload_unwinds(self):
        with create_server(**self.config) as first:
            store = first.store
            reserved = store.create_mod({"filename": "A.zip", "size": 16, "sha256": "1" * 64})
            with store.package_upload(reserved["id"]):
                part = self.make_part(store, b"in flight")
                first.server_close()
                with self.assertRaisesRegex(ConfigError, "already in use"):
                    with create_server(**self.config):
                        self.fail("a closing Hub still owns its active parts")
                self.assertEqual(part.read_bytes(), b"in flight")
        with create_server(**self.config):
            self.assertFalse(part.exists())

    def test_reopen_continues_after_transient_part_cleanup_failure(self):
        with create_server(**self.config) as first:
            blocked = self.make_part(first.store, b"part")
            removable = self.make_part(first.store, b"another part")
        unlink = os.unlink

        def fail_one(path, *args, **kwargs):
            if Path(path).name == blocked.name:
                raise PermissionError("fixture private detail")
            return unlink(path, *args, **kwargs)

        with patch("hub.store.os.unlink", side_effect=fail_one):
            with self.assertLogs("tscmod.hub", level="WARNING") as logged:
                with create_server(**self.config):
                    self.assertTrue(blocked.is_file())
                    self.assertFalse(removable.exists())
        self.assertNotIn(blocked.name, "\n".join(logged.output))
        self.assertNotIn("fixture private detail", "\n".join(logged.output))
        with create_server(**self.config):
            self.assertFalse(blocked.exists())
