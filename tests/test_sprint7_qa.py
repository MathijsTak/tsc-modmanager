"""Independent Sprint 7 acceptance checks using disposable data and loopback HTTP."""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import test_rar_s7 as rar_fixture
from hub.server import serve as serve_hub
from tscmod import server
from tscmod.store import Store


class Sprint7QA(unittest.TestCase):
    active = {
        "Assets/S7QA/Demo/one.bin": b"S7QA first tracked payload\n",
        "Content/Routes/S7QA/second.bin": b"\x00S7QA second tracked payload\xff",
    }
    retired = "Assets/S7QA/Demo/retired.bin"
    untracked = "Assets/S7QA/Demo/untracked.bin"
    auth = "S7QA_SYNTHETIC_HUB_TOKEN_6102"
    review_route = "/api/hub/upload/tracked/preview"
    upload_route = "/api/hub/upload/tracked"

    def setUp(self):
        workspace = tempfile.TemporaryDirectory(prefix="sprint7-independent-")
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        self.local_tmp = self.base / "local-temp"
        self.local_tmp.mkdir()
        self.game = self.base / "S7QA synthetic game"
        (self.game / "Assets").mkdir(parents=True)
        self.data = self.base / "manager-data"
        for patcher in (patch.dict(os.environ, {"TSCMM_DATA": str(self.data)}),
                        patch.object(tempfile, "tempdir", str(self.local_tmp))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(self.data / "qa.sqlite")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")
        self.manager = self._start(server.serve(port=0, db_path=str(self.store.path)))

    def _start(self, httpd):
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.shutdown)
        return httpd

    def _hub(self, name="primary", *, abort_put=None):
        httpd = serve_hub(host="127.0.0.1", port=0, data_dir=str(self.base / name), token=self.auth)
        contacts = []
        local_tmp = self.local_tmp

        class ObservedHubHandler(httpd.RequestHandlerClass):
            def parse_request(self):
                valid = super().parse_request()
                if valid:
                    zip_sizes = tuple(p.stat().st_size for p in local_tmp.rglob("*.zip"))
                    contacts.append((self.command, self.path, zip_sizes))
                return valid

            def do_PUT(self):
                if abort_put is not None and abort_put.is_set():
                    # Close the actual transport without receiving the whole body
                    # or sending an HTTP response to the manager. Not a client mock.
                    self.rfile.read(8)
                    self.close_connection = True
                    return
                return super().do_PUT()

        httpd.RequestHandlerClass = ObservedHubHandler
        return self._start(httpd), contacts

    def _send(self, httpd, method, path, body=None, *, headers=None):
        payload = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request_headers = {"Content-Type": "application/json", **(headers or {})}
        with closing(http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=4)) as conn:
            conn.request(method, path, payload, headers=request_headers)
            with conn.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()

    def _local(self, method, route, body=None, *, status=200, headers=None):
        observed, response_headers, raw = self._send(
            self.manager, method, route, body, headers={"X-TSC-Local": "1", **(headers or {})}
        )
        self.assertEqual(observed, status, raw.decode(errors="replace"))
        response = json.loads(raw)
        self.assertIs(response["ok"], status < 400)
        return response, response_headers, raw

    def _set_hub(self, hub):
        address = f"127.0.0.1:{hub.server_port}"
        self._local("POST", "/api/settings", {"hub_url": "http://" + address, "hub_token": self.auth})
        return address

    def _make_zip(self, name, members):
        path = self.base / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for relative, contents in members.items():
                archive.writestr(relative, contents)
        return path

    def _preview_install(self, source, **options):
        return self._local("POST", "/api/install/preview", {"source": str(source), **options})[0]["plan"]

    def _install_tracked(self):
        source = self._make_zip("S7QA-original.zip", self.active)
        plan = self._preview_install(source)
        self.assertEqual(self.store.list_mods(), [])
        self.assertEqual(list(self.game.rglob("*")), [self.game / "Assets"])
        mod_id = self._local("POST", "/api/install/commit", {"token": plan["token"]})[0]["result"]["mod_id"]
        for relative, content in ((self.retired, b"retired data"), (self.untracked, b"untracked data")):
            (self.game / relative).write_bytes(content)
        self.store.add_mod_file(mod_id, self.retired, hashlib.sha256(b"retired data").hexdigest(), 12, "removed")
        # A different archive now lives at the original source path. Publishing
        # the tracked files must not reopen or reuse this archive.
        self._make_zip(source.name, {"Assets/S7QA/Original/decoy.bin": b"private original decoy"})
        return mod_id

    def _review(self, mod_id):
        response, _, raw = self._local("POST", self.review_route, {"mod_id": mod_id})
        self.assertNotIn(self.auth.encode(), raw)
        self.assertNotIn(os.fsencode(self.game), raw)
        return response["review"]

    def _confirm(self, review, rights=True, *, status=200):
        return self._local("POST", self.upload_route, {"review_id": review["review_id"], "confirm_rights": rights},
                           status=status)[0]

    def _installed_state(self, mod_id):
        detail = self._local("GET", f"/api/mods/{mod_id}")[0]
        contents = {p.relative_to(self.game).as_posix(): p.read_bytes() for p in self.game.rglob("*") if p.is_file()}
        return detail, self.store.mod_files(mod_id, include_removed=True), contents

    def _assert_clean(self, *hubs):
        self.assertEqual(list(self.local_tmp.iterdir()), [])
        staging = self.data / "staging"
        self.assertEqual(list(staging.iterdir()) if staging.exists() else [], [])
        for hub in hubs:
            self.assertEqual(list(hub.store.tmp_dir.iterdir()), [])

    def test_tracked_zip_inspection_and_install_untouched(self):
        mod_id = self._install_tracked()
        hub, contacts = self._hub()
        address = self._set_hub(hub)
        installed_before = self._installed_state(mod_id)
        raw_archive = self._make_zip("S7QA-untracked.zip", {"Assets/S7QA/Raw/decoy.bin": b"not tracked"})
        refusal, _, raw = self._local("POST", "/api/hub/upload",
                                      {"path": str(raw_archive), "confirm_rights": True}, status=400)
        self.assertIn("Installed Mods", refusal["error"])
        self.assertIn("Upload to Hub", refusal["error"])
        self.assertNotIn(os.fsencode(raw_archive), raw)
        self.assertEqual(contacts, [])
        self.assertEqual(hub.store.list_mods(), [])
        review = self._review(mod_id)
        self.assertEqual(contacts, [])
        self._assert_clean(hub)
        self.assertEqual(review["destination"], "http://" + address)
        self.assertEqual(set(review["files"]), set(self.active))
        self.assertEqual(review["file_count"], len(self.active))
        self.assertEqual(review["total_bytes"], sum(map(len, self.active.values())))

        result = self._confirm(review)["mod"]
        writes = [(method, path, zip_sizes) for method, path, zip_sizes in contacts if method in ("POST", "PUT")]
        self.assertEqual(writes, [("POST", "/api/mods", (result["size_bytes"],)),
                                  ("PUT", f"/api/mods/{result['id']}/package", (result["size_bytes"],))])
        self._assert_clean(hub)
        status, _, package = self._send(hub, "GET", f"/api/mods/{result['id']}/package",
                                        headers={"Authorization": "Bearer " + self.auth})
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(package).hexdigest(), result["sha256"])
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertCountEqual(archive.namelist(), self.active)
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, self.active)
        self.assertEqual([(m["id"], m["state"]) for m in hub.store.list_mods()], [(result["id"], "ready")])
        self.assertEqual(self._installed_state(mod_id), installed_before)

    def test_review_withheld_consent_or_abandonment_has_no_hub_contacts(self):
        mod_id = self._install_tracked()
        hub, contacts = self._hub()
        self._set_hub(hub)
        before = self._installed_state(mod_id)
        abandoned = self._review(mod_id)
        # UI cancellation makes no confirmation request; also verify that the
        # backend will not treat a missing/false or truthy non-boolean flag as consent.
        for fields in ({}, {"confirm_rights": False}, {"confirm_rights": "true"}):
            self._local("POST", self.upload_route, {"review_id": abandoned["review_id"], **fields}, status=400)
        self.assertNotEqual(self._review(mod_id)["review_id"], abandoned["review_id"])
        self.assertEqual(contacts, [])
        self.assertEqual(hub.store.list_mods(), [])
        self.assertEqual(self._installed_state(mod_id), before)
        self._assert_clean(hub)

    def test_destination_changed_after_review_blocks_both_hubs(self):
        mod_id = self._install_tracked()
        original, original_contacts = self._hub()
        different, different_contacts = self._hub("replacement")
        self._set_hub(original)
        old_review = self._review(mod_id)
        new_destination = self._set_hub(different)
        self._confirm(old_review, status=409)
        self.assertEqual(self._review(mod_id)["destination"], "http://" + new_destination)
        self.assertEqual(original_contacts, [])
        self.assertEqual(different_contacts, [])
        self.assertEqual(original.store.list_mods(), [])
        self.assertEqual(different.store.list_mods(), [])
        self._assert_clean(original, different)

    def test_missing_or_modified_file_after_review_blocks_initial_reservation(self):
        mod_id = self._install_tracked()
        hub, contacts = self._hub()
        self._set_hub(hub)
        relative = next(iter(self.active))
        target = self.game / relative
        original = self.active[relative]
        stored_files = self.store.mod_files(mod_id, include_removed=True)
        for change in ("missing", "same-size", "different-size"):
            with self.subTest(change=change):
                review = self._review(mod_id)
                stat = target.stat()
                if change == "missing":
                    target.unlink()
                    expected = None
                elif change == "same-size":
                    expected = b"!" * len(original)
                    target.write_bytes(expected)
                    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                else:
                    expected = original + b"!"
                    target.write_bytes(expected)
                try:
                    self._confirm(review, status=409)
                    self._confirm(review, status=409)
                    self.assertEqual(contacts, [])
                    self.assertEqual(hub.store.list_mods(), [])
                    self.assertEqual(self.store.mod_files(mod_id, include_removed=True), stored_files)
                    self.assertEqual(target.read_bytes() if target.exists() else None, expected)
                    self._assert_clean(hub)
                finally:
                    target.write_bytes(original)

    def test_concurrent_replay_can_only_reserve_and_publish_once(self):
        mod_id = self._install_tracked()
        hub, contacts = self._hub()
        self._set_hub(hub)
        review = self._review(mod_id)
        self._confirm(review, rights=False, status=400)
        self._confirm(review, rights=False, status=400)
        self.assertEqual(contacts, [])
        barrier = threading.Barrier(2, timeout=4)

        def confirm():
            barrier.wait()
            return self._send(self.manager, "POST", self.upload_route,
                              {"review_id": review["review_id"], "confirm_rights": True}, headers={"X-TSC-Local": "1"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: confirm(), range(2)))
        self.assertCountEqual([item[0] for item in responses], [200, 409])
        self._confirm(review, status=409)
        self.assertEqual([method for method, _, _ in contacts if method in ("POST", "PUT")], ["POST", "PUT"])
        self.assertEqual([m["state"] for m in hub.store.list_mods()], ["ready"])
        self.assertEqual(len(self.store.list_mods()), 1)
        self._assert_clean(hub)

    def test_interrupted_transfer_keeps_existing_package_and_requires_new_review(self):
        mod_id = self._install_tracked()
        abort_put = threading.Event()
        hub, contacts = self._hub(abort_put=abort_put)
        self._set_hub(hub)
        baseline_source = self._make_zip("S7QA-existing.zip", {"Assets/S7QA/Baseline/asset.bin": b"existing"})
        baseline_bytes = baseline_source.read_bytes()
        auth = {"Authorization": "Bearer " + self.auth}
        # Seed an already published package through the standalone Hub, not the retired Manager route.
        status, _, raw = self._send(hub, "POST", "/api/mods", {
            "name": "S7QA existing package", "filename": baseline_source.name,
            "size": len(baseline_bytes), "sha256": hashlib.sha256(baseline_bytes).hexdigest(),
        }, headers=auth)
        self.assertEqual(status, 201, raw)
        reservation = json.loads(raw)
        self.assertIs(reservation["ok"], True)
        status, _, raw = self._send(hub, "PUT", reservation["upload_url"], baseline_bytes,
                                    headers={**auth, "Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200, raw)
        published = json.loads(raw)
        self.assertIs(published["ok"], True)
        baseline = published["mod"]
        self.assertEqual(baseline["id"], reservation["id"])
        self.assertEqual(baseline["sha256"], hashlib.sha256(baseline_bytes).hexdigest())
        contents_before = self._installed_state(mod_id)
        review = self._review(mod_id)
        self.assertEqual([m["id"] for m in hub.store.list_mods() if m["state"] == "ready"], [baseline["id"]])
        contacts.clear()

        abort_put.set()
        self._confirm(review, status=502)
        self._assert_clean(hub)
        ready = [m for m in hub.store.list_mods() if m["state"] == "ready"]
        self.assertEqual([(m["id"], m["sha256"]) for m in ready], [(baseline["id"], baseline["sha256"])])
        writes = [(method, path) for method, path, _ in contacts if method in ("POST", "PUT")]
        self.assertEqual([method for method, _ in writes], ["POST", "PUT"])
        failed_download, _, _ = self._send(hub, "GET", writes[-1][1], headers=auth)
        self.assertIn(failed_download, (404, 409))
        existing_status, _, existing = self._send(hub, "GET", f"/api/mods/{baseline['id']}/package", headers=auth)
        self.assertEqual(existing_status, 200)
        self.assertEqual(existing, baseline_source.read_bytes())
        before_replay = contacts.copy()
        abort_put.clear()
        self._confirm(review, status=409)
        self.assertEqual(contacts, before_replay)
        successful = self._confirm(self._review(mod_id))["mod"]
        self.assertNotEqual(successful["id"], baseline["id"])
        self.assertCountEqual([m["id"] for m in hub.store.list_mods() if m["state"] == "ready"],
                              [baseline["id"], successful["id"]])
        self.assertEqual(self._installed_state(mod_id), contents_before)
        self._assert_clean(hub)

    def test_http_diagnostics_omit_private_markers_from_actual_preview_and_cancel(self):
        diagnostics_route = "/api/diagnostics"
        self.assertEqual(self._local("GET", diagnostics_route)[0]["events"], [])
        directory = self.base / "S7QA path Ω + 42"
        directory.mkdir()
        source = directory / "S7QA package % ü.zip"
        member = "Assets/S7QA/Demo/S7QA member Ω + %.bin"
        newline = "S7QA log line\r\nS7QA injected line"
        password = "S7QA fake secret + % Ω"
        header = "S7QA custom header + 42"
        url = "https://s7qa.invalid/S7QA%20fake%20URL"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr(member, b"synthetic member")
        plan = self._preview_install(source, password=password)
        self.assertEqual([entry["target"] for entry in plan["files"]], [member])
        self._local("POST", "/api/install/discard", {"token": plan["token"]})
        self._local("POST", "/api/install/preview", {"source": str(source), "expected_sha256": "0" * 64,
                  "password": password}, status=400, headers={"X-S7QA-Probe": header})
        self._local("POST", diagnostics_route, {"event": "queue_cancel", "reason": newline, "source": url,
                    "password": password})

        snapshot, headers, raw = self._local("GET", diagnostics_route + "?url=" + urllib.parse.quote(url, safe=""))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertLessEqual(len(raw), 64 * 1024)
        self.assertEqual([(e["event"], e["outcome"], e["reason"]) for e in snapshot["events"]], [
            ("preview", "ok", "none"), ("discard", "ok", "none"),
            ("preview", "failed", "checksum_mismatch"), ("queue_cancel", "ok", "user_action"),
        ])
        self.assertTrue(all(set(event) == {"time", "event", "outcome", "reason"} for event in snapshot["events"]))
        for marker in (str(directory), directory.name, source.name, member, newline, *newline.splitlines(),
                       password, header, url, plan["token"]):
            for representation in {marker, urllib.parse.quote(marker, safe=""), urllib.parse.quote_plus(marker),
                                   json.dumps(marker, ensure_ascii=True)[1:-1]}:
                self.assertNotIn(representation.encode(), raw)
        self.assertEqual(self.store.list_mods(), [])
        self.assertEqual(list(self.game.rglob("*")), [self.game / "Assets"])
        self._assert_clean()

    def test_real_rar4_and_rar5_http_preview_only_write_to_staging(self):
        tool = server.config.find_sevenzip(self.store, for_rar=True)
        if not tool:
            self.skipTest("full 7z or 7zz with RAR support is not on PATH")
        self._local("POST", "/api/settings", {"sevenzip_path": tool})
        for make_rar in (rar_fixture.synthetic_rar4, rar_fixture.synthetic_rar5):
            with self.subTest(dialect=make_rar.__name__):
                source = self.base / (make_rar.__name__ + ".rar")
                source.write_bytes(make_rar())
                plan = self._preview_install(source)
                self.assertEqual(plan["source_type"], "rar")
                self.assertEqual([entry["target"] for entry in plan["files"]], [rar_fixture.MEMBER])
                stage = self.data / "staging" / plan["token"]
                self.assertEqual({p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()},
                                 {"plan.json", "root/" + rar_fixture.MEMBER})
                self.assertEqual((stage / "root" / rar_fixture.MEMBER).read_bytes(), rar_fixture.PAYLOAD)
                self.assertEqual(list(self.game.rglob("*")), [self.game / "Assets"])
                self.assertEqual(self.store.list_mods(), [])
                self._local("POST", "/api/install/discard", {"token": plan["token"]})
                self.assertFalse(stage.exists())
                self._assert_clean()
        events = self._local("GET", "/api/diagnostics")[0]["events"]
        self.assertEqual([e["reason"] for e in events if e["event"] == "preview"], ["rar_read", "rar_read"])


if __name__ == "__main__":
    unittest.main()
