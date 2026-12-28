"""Sprint 7 manager routes, using only synthetic packages and loopback HTTP."""
from __future__ import annotations

import http.client
import json
import socket
import sys
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from hub.server import serve as serve_hub
from tscmod import diagnostics, scanner, server
from tscmod.containers import ArchivePreviewError, ArchiveReason
from tscmod.store import Store
from tscmod import tracked_package

ASSET_A = "Assets/Synthetic/Alpha/marker.bin"
ASSET_B = "Assets/Synthetic/Beta/marker.bin"


class SupportBufferTests(unittest.TestCase):
    def test_fixed_schema_and_independent_byte_limit(self):
        buffer = diagnostics.Diagnostics()
        buffer.record("private event", diagnostics.Outcome.OK)
        buffer.record(diagnostics.Event.PREVIEW, "private outcome")
        buffer.record(diagnostics.Event.PREVIEW, diagnostics.Outcome.OK, "private reason")
        self.assertEqual(buffer.snapshot(server.APP_VERSION)["events"], [])
        for event in (diagnostics.Event.PREVIEW, diagnostics.Event.DISCARD, diagnostics.Event.QUEUE_SKIP):
            buffer.record(event, diagnostics.Outcome.OK)
        full = buffer.snapshot(server.APP_VERSION)
        last_two = {**full, "events": full["events"][-2:]}
        with patch.object(diagnostics, "MAX_BYTES", len(diagnostics.encode_payload(last_two))):
            self.assertEqual(buffer.snapshot(server.APP_VERSION), last_two)
        self.assertEqual(buffer.snapshot(server.APP_VERSION), full)


class SupportHTTPTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-sprint7-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.game = self.temp / "FAKE_PRIVATE_ROOT"
        (self.game / "Assets").mkdir(parents=True)
        self.data = self.temp / "app-data"
        environment = patch.dict("os.environ", {"TSCMM_DATA": str(self.data)})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = Store(self.data / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("retry_delay", "0")
        self.store.set_setting("max_retries", "0")
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.game))
        self.httpd = server.serve(port=0, db_path=str(self.store.path))
        thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, route, payload=None, *, status=200, headers=None):
        payload = json.dumps(payload).encode() if payload is not None else None
        request_headers = {"X-TSC-Local": "1", "Content-Type": "application/json", **(headers or {})}
        with closing(http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)) as client:
            client.request(method, "/api/" + route, payload, request_headers)
            with client.getresponse() as response:
                raw = response.read()
                response_headers = dict(response.getheaders())
                self.assertEqual(response.status, status, raw.decode(errors="replace"))
        return json.loads(raw), response_headers, raw

    def package(self, asset=ASSET_A, name="FAKE_PRIVATE_PACKAGE.zip", contents=b"synthetic"):
        path = self.temp / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(asset, contents)
        return path

    def preview(self, path, **extra):
        return self.request("POST", "install/preview", {"source": str(path), **extra})[0]["plan"]

    def test_browse_native_multiple_cancel_single_and_folder(self):
        tk_root = Mock()
        dialog = Mock()
        fake_tk = SimpleNamespace(Tk=Mock(return_value=tk_root), filedialog=dialog)
        first, second = str(self.temp / "z z.zip"), str(self.temp / "a.rwp")
        with patch.dict(sys.modules, {"tkinter": fake_tk}):
            for returned in ((first, second), "tcl-list", "", ()):
                with self.subTest(returned=returned):
                    dialog.askopenfilenames.return_value = returned
                    tk_root.tk.splitlist.return_value = (first, second)
                    self.assertEqual(self.request("POST", "browse", {"kind": "files"})[0], {
                        "ok": True, "paths": [first, second] if returned else [],
                    })
            tk_root.tk.splitlist.assert_called_once_with("tcl-list")
            dialog.askopenfilename.return_value = first
            self.assertEqual(self.request("POST", "browse", {"kind": "file"})[0], {"ok": True, "path": first})
            dialog.askopenfilename.return_value = ""
            self.assertEqual(self.request("POST", "browse", {})[0], {"ok": True, "path": ""})
            dialog.askdirectory.return_value = str(self.temp)
            self.assertEqual(self.request("POST", "browse", {"kind": "dir"})[0], {"ok": True, "path": str(self.temp)})
        self.assertEqual(tk_root.destroy.call_count, 7)

    def test_picker_bounds_and_failure_always_destroy_root(self):
        tk_root = Mock()
        dialog = Mock()
        fake_tk = SimpleNamespace(Tk=Mock(return_value=tk_root), filedialog=dialog)
        with patch.dict(sys.modules, {"tkinter": fake_tk}):
            dialog.askopenfilenames.return_value = ["synthetic.zip"] * (server.BROWSE_MAX_FILES + 1)
            self.request("POST", "browse", {"kind": "files"}, status=413)
            dialog.askopenfilenames.return_value = ["x" * (server.BROWSE_MAX_PATH_LENGTH + 1)]
            self.request("POST", "browse", {"kind": "files"}, status=400)
            dialog.askopenfilenames.return_value = ["x" * server.BROWSE_MAX_PATH_LENGTH] * server.BROWSE_MAX_FILES
            self.request("POST", "browse", {"kind": "files"}, status=413)
            dialog.askopenfilenames.side_effect = RuntimeError("FAKE_PRIVATE_DIALOG_ERROR")
            _, _, raw = self.request("POST", "browse", {"kind": "files"}, status=500)
            self.assertNotIn(b"FAKE_PRIVATE_DIALOG_ERROR", raw)
            tk_root.withdraw.side_effect = RuntimeError("FAKE_PRIVATE_DIALOG_ERROR")
            self.request("POST", "browse", {"kind": "files"}, status=500)
        self.assertEqual(tk_root.destroy.call_count, 5)
        with patch.dict(sys.modules, {"tkinter": None}):
            self.request("POST", "browse", {"kind": "files"}, status=501)

    def test_empty_cache_headers_and_local_only(self):
        data, headers, raw = self.request("GET", "diagnostics")
        self.assertEqual(data, {"ok": True, "version": "0.8.0", "events": []})
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(int(headers["Content-Length"]), len(raw))
        for bad in ({"X-TSC-Local": "0"}, {"Origin": "https://synthetic.invalid"}, {"Host": "synthetic.invalid"}, {"Sec-Fetch-Site": "cross-site"}):
            self.request("GET", "diagnostics", status=403, headers=bad)
            self.request("POST", "diagnostics", {"event": "queue_skip"}, status=403, headers=bad)
            self.request("POST", "browse", {"kind": "files"}, status=403, headers=bad)
        self.assertEqual(self.request("GET", "diagnostics")[0]["events"], [])

    def test_recent_events_are_bounded_and_thread_safe(self):
        self.request("POST", "diagnostics", {"event": "queue_cancel"})
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda n: self.request("POST", "diagnostics", {"event": "queue_skip", "path": f"FAKE_PRIVATE_{n}"}), range(205)))
        self.request("POST", "diagnostics", {"event": "queue_cancel"})
        snapshot, _, raw = self.request("GET", "diagnostics")
        events = snapshot["events"]
        self.assertEqual(len(events), diagnostics.MAX_EVENTS)
        self.assertEqual([e["event"] for e in events], ["queue_skip"] * 199 + ["queue_cancel"])
        self.assertEqual([e["time"] for e in events], sorted(e["time"] for e in events))
        self.assertLessEqual(len(raw), diagnostics.MAX_BYTES)
        self.assertNotIn(b"FAKE_PRIVATE", raw)

    def test_preview_commit_discard_use_fixed_diagnostic_events(self):
        key = self.store.add_key("FAKE_PRIVATE_KEY_ID_LABEL", "FAKE_PRIVATE_CREDENTIAL")
        first = self.package()
        plan = self.preview(first, key_id=key)
        self.assertEqual(self.store.list_mods(), [])
        self.assertFalse((self.game / ASSET_A).exists())
        token = plan["token"]
        self.request("POST", "install/discard", {"token": token})
        self.request("POST", "install/commit", {"token": token}, status=404)
        self.assertEqual(self.store.list_mods(), [])
        plan = self.preview(first, key_id=key)
        token = plan["token"]
        result = self.request("POST", "install/commit", {"token": token, "key_id": key})[0]["result"]
        self.request("POST", "install/commit", {"token": token}, status=404)
        self.assertEqual(self.store.get_mod(result["mod_id"])["key_id"], key)
        self.assertEqual((self.game / ASSET_A).read_bytes(), b"synthetic")
        encoded = urllib.parse.quote("FAKE_PRIVATE_TOOL /")
        sentinels = ["FAKE_PRIVATE", token, encoded, "FAKE_PRIVATE_MEMBER_Ω", "FAKE_PRIVATE_URL", "FAKE_PRIVATE_HEADER"]
        with patch.object(server, "analyze", side_effect=ValueError("  ".join(sentinels))):
            _, _, error_raw = self.request("POST", "install/preview", {"source": "synthetic.rar", "password": "FAKE_PRIVATE_CREDENTIAL"},
                                            status=400, headers={"X-Extra": "FAKE_PRIVATE_HEADER"})
            self.assertNotIn(b"FAKE_PRIVATE", error_raw)
        rar_error = ArchivePreviewError(ArchiveReason.RAR_TOOL_MISSING)
        rar_error.args = ("FAKE_PRIVATE_TOOL / FAKE_PRIVATE_CREDENTIAL",)
        with patch.object(server, "analyze", side_effect=rar_error):
            response, _, raw = self.request("POST", "install/preview", {"source": "synthetic.rar"}, status=400)
            self.assertIn("full 7-Zip", response["error"])
            self.assertNotIn(b"FAKE_PRIVATE", raw)
        self.request("POST", "diagnostics", {"event": "preview", "reason": "FAKE_PRIVATE_TOOL"}, status=400)
        self.request("POST", "diagnostics", {"event": "queue_cancel", "arbitrary": "x" * 4096}, status=413)
        self.request("POST", "diagnostics", {"event": "queue_skip", "reason": "FAKE_PRIVATE_TOOL"})
        snapshot, _, raw = self.request("GET", "diagnostics")
        self.assertNotIn(b"FAKE_PRIVATE", raw)
        for secret in sentinels:
            for serialized in (secret, urllib.parse.quote(secret), json.dumps(secret, ensure_ascii=True)[1:-1]):
                self.assertNotIn(serialized.encode(), raw)
        events = snapshot["events"]
        self.assertTrue(all(set(event) == {"event", "outcome", "reason", "time"} for event in events))
        self.assertEqual([(e["event"], e["outcome"], e["reason"]) for e in events], [
            ("preview", "ok", "none"), ("discard", "ok", "none"), ("commit", "failed", "plan_unavailable"),
            ("preview", "ok", "none"), ("commit", "ok", "none"), ("commit", "failed", "plan_unavailable"),
            ("preview", "failed", "preview_failed"), ("preview", "failed", "rar_tool_missing"),
            ("queue_skip", "ok", "user_action"),
        ])

    def test_update_target_cannot_change_and_commit_failure_consumes_token(self):
        first = self.package()
        mod = self.request("POST", "install/commit", {"token": self.preview(first)["token"]})[0]["result"]
        second = self.package(asset=ASSET_B, name="Synthetic Next.rwp")
        candidate = self.preview(second)
        body = {"token": candidate["token"], "update_mod_id": mod["mod_id"]}
        self.request("POST", "install/commit", body, status=400)
        self.request("POST", "install/commit", {"token": candidate["token"]}, status=404)
        self.assertFalse((self.game / ASSET_B).exists())
        candidate = self.preview(second, update_mod_id=mod["mod_id"])
        self.assertEqual(candidate["update"]["mod_id"], mod["mod_id"])
        body = {"token": candidate["token"], "update_mod_id": mod["mod_id"]}
        with patch.object(server, "commit", side_effect=OSError("FAKE_PRIVATE_COMMIT_ERROR")):
            _, _, raw = self.request("POST", "install/commit", body, status=500)
        self.assertNotIn(b"FAKE_PRIVATE_COMMIT_ERROR", raw)
        self.assertFalse((self.data / "staging" / candidate["token"]).exists())
        self.request("POST", "install/commit", body, status=404)
        refreshed = self.preview(second, update_mod_id=mod["mod_id"])
        self.request("POST", "install/commit", {**body, "token": refreshed["token"]})
        self.assertEqual((self.game / ASSET_B).read_bytes(), b"synthetic")

    def test_discarded_and_evicted_previews_signal_no_commit_dispatch(self):
        source = self.package()
        discarded = self.preview(source)["token"]
        self.request("POST", "install/discard", {"token": discarded})
        with patch.object(server, "MAX_INSTALL_PREVIEWS", 1):
            evicted = self.preview(source)["token"]
            active = self.preview(source)["token"]
        self.assertTrue((self.data / "staging" / active / "plan.json").is_file())
        before_mods = self.store.list_mods(include_removed=True)
        before_files = self.store.all_active_mod_files()
        before_activity = self.store.recent_activity(200)
        before_game = sorted(self.game.rglob("*"))
        with patch.object(server, "commit", wraps=server.commit) as dispatch:
            for case, token in (("discarded", discarded), ("evicted", evicted)):
                with self.subTest(case=case):
                    self.assertFalse((self.data / "staging" / token).exists())
                    reply, _, raw = self.request("POST", "install/commit", {"token": token}, status=404)
                    self.assertEqual(reply, {
                        "ok": False, "error": "Install plan expired or not found; analyse the package again.",
                        "code": "install_plan_unavailable",
                    })
                    self.assertNotIn(token.encode(), raw)
            dispatch.assert_not_called()
        self.assertEqual(self.store.list_mods(include_removed=True), before_mods)
        self.assertEqual(self.store.all_active_mod_files(), before_files)
        self.assertEqual(self.store.recent_activity(200), before_activity)
        self.assertEqual(sorted(self.game.rglob("*")), before_game)

    def test_404_after_commit_dispatch_does_not_signal_no_write(self):
        source = self.package()
        token = self.preview(source)["token"]
        real_commit = server.commit

        def write_then_fail(store, token, overrides):
            real_commit(store, token, overrides)
            raise FileNotFoundError("FAKE_PRIVATE_POST_WRITE_PATH")

        with patch.object(server, "commit", side_effect=write_then_fail) as dispatch:
            reply, _, raw = self.request("POST", "install/commit", {"token": token}, status=404)
            dispatch.assert_called_once()
        self.assertEqual(reply, {
            "ok": False, "error": "The install plan or a file became unavailable. Check Installed Mods before trying again.",
        })
        self.assertNotIn(b"FAKE_PRIVATE_POST_WRITE_PATH", raw)
        self.assertEqual((self.game / ASSET_A).read_bytes(), b"synthetic")
        self.assertEqual(len(self.store.list_mods()), 1)

        # The same status and exact text emitted after dispatch is not the signal.
        active = self.preview(source)["token"]
        text = "Install plan expired or not found; analyse the package again."
        with patch.object(server, "commit", side_effect=server.ApiError(text, 404)) as dispatch:
            reply, _, _ = self.request("POST", "install/commit", {"token": active}, status=404)
            dispatch.assert_called_once()
        self.assertEqual(reply, {"ok": False, "error": text})
        other_reply, _, _ = self.request("POST", "not-an-endpoint", {}, status=404)
        self.assertNotIn("code", other_reply)

    def test_duplicate_commit_is_serialized_and_preview_limit_discards_oldest(self):
        with patch.object(server, "MAX_INSTALL_PREVIEWS", 1):
            source = self.package()
            old = self.preview(source)
            current = self.preview(source)
        self.assertFalse((self.data / "staging" / old["token"]).exists())
        self.request("POST", "install/commit", {"token": old["token"]}, status=404)
        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(server, "commit", wraps=server.commit) as commit:
            def submit():
                with closing(http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)) as client:
                    client.request("POST", "/api/install/commit", json.dumps({"token": current["token"]}),
                                   {"X-TSC-Local": "1", "Content-Type": "application/json"})
                    with client.getresponse() as response:
                        response.read()
                        return response.status
            self.assertEqual(sorted(pool.map(lambda _: submit(), range(2))), [200, 404])
            self.assertEqual(commit.call_count, 1)
        self.assertEqual(len(self.store.list_mods()), 1)

    def test_diagnostics_for_preflight_refusals_and_partial_commit(self):
        self.request("POST", "install/preview", {"source": ""}, status=400)
        self.request("POST", "install/preview", {"source": str(self.temp / "FAKE_PRIVATE_MISSING.zip")}, status=404)
        source = self.package()
        self.request("POST", "install/preview", {"source": str(source), "expected_sha256": "0" * 64}, status=400)
        self.assertEqual(list((self.data / "staging").iterdir()), [])
        self.request("POST", "install/discard", {"token": "not-a-plan"}, status=400)
        token = self.preview(source)["token"]
        failure = {"status": "partial", "failed": [{"target": "FAKE_PRIVATE_MEMBER", "status": "FAKE_PRIVATE_FAILURE"}]}
        with patch.object(server, "commit", return_value=failure):
            result = self.request("POST", "install/commit", {"token": token})[0]["result"]
        self.assertEqual(result, failure)
        snapshot, _, raw = self.request("GET", "diagnostics")
        self.assertNotIn(b"FAKE_PRIVATE", raw)
        self.assertEqual([(e["event"], e["outcome"], e["reason"]) for e in snapshot["events"]], [
            ("preview", "failed", "invalid_request"), ("preview", "failed", "source_missing"),
            ("preview", "failed", "checksum_mismatch"), ("discard", "failed", "discard_failed"),
            ("preview", "ok", "none"), ("commit", "partial", "files_failed"),
        ])

    def install_tracked_fixture(self):
        path = self.package()
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr(ASSET_B, b"second tracked member")
        mod = self.request("POST", "install/commit", {"token": self.preview(path)["token"]})[0]["result"]
        private_neighbor = self.game / "Assets/Synthetic/Alpha/FAKE_UNTRACKED.bin"
        private_neighbor.write_bytes(b"synthetic untracked data")
        self.store.add_mod_file(mod["mod_id"], "Assets/Synthetic/Beta/FAKE_INACTIVE.bin", "0" * 64, 1, "removed")
        return mod["mod_id"]

    def start_hub(self):
        secret = "FAKE_PRIVATE_HUB_TOKEN_12345"
        hub = serve_hub(host="127.0.0.1", port=0, data_dir=str(self.temp / "hub-data"), token=secret)
        thread = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(hub.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(hub.shutdown)
        destination = f"127.0.0.1:{hub.server_port}"
        self.store.set_setting("hub_url", "http://" + destination)
        self.store.set_setting("hub_token", secret)
        return hub, secret, destination

    def tracked_review(self, mod_id, *, status=200):
        response, _, raw = self.request("POST", "hub/upload/tracked/preview", {"mod_id": mod_id}, status=status)
        self.assertNotIn(b"FAKE_PRIVATE", raw)
        return response.get("review")

    def tracked_upload(self, review, *, confirm_rights=True, status=200):
        response, _, raw = self.request("POST", "hub/upload/tracked", {
            "review_id": review["review_id"], "confirm_rights": confirm_rights,
        }, status=status)
        self.assertNotIn(b"FAKE_PRIVATE", raw)
        return response

    def test_tracked_review_then_explicit_upload_to_test_hub(self):
        mod_id = self.install_tracked_fixture()
        self.tracked_review(mod_id, status=400)
        hub, token, destination = self.start_hub()
        installed = self.store.get_mod(mod_id)
        with patch.object(server.hub_mod.HubClient, "_request", side_effect=AssertionError("review attempted a network call")):
            review = self.tracked_review(mod_id)
            self.tracked_upload(review, confirm_rights=False, status=400)
            self.tracked_upload(review, confirm_rights=1, status=400)
            self.assertEqual(hub.store.list_mods(), [])
        self.assertEqual(set(review), {"id", "name", "version", "provider", "product", "category", "file_count", "total_bytes",
                                       "files", "files_truncated", "destination", "review_id"})
        self.assertEqual(review["destination"], "http://" + destination)
        self.assertEqual(review["files"], [ASSET_A, ASSET_B])
        self.assertEqual(review["file_count"], 2)
        self.assertEqual(review["total_bytes"], len(b"syntheticsecond tracked member"))
        self.assertFalse(review["files_truncated"])
        with patch.object(server, "_hub_upload", wraps=server._hub_upload) as upload:
            result = self.tracked_upload(review)["mod"]
            staged = Path(upload.call_args.args[1]["path"])
        self.assertFalse(staged.parent.exists())
        self.tracked_upload(review, status=409)
        self.assertEqual(self.store.get_mod(mod_id), installed)
        self.assertEqual(len(hub.store.list_mods()), 1)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(list(hub.store.tmp_dir.iterdir()), [])
        target = self.temp / "downloaded-package.zip"
        client = server.hub_mod.HubClient("http://" + destination, token)
        client.download_package(result["id"], target, expected_sha256=result["sha256"])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), [ASSET_A, ASSET_B])
            self.assertEqual(archive.read(ASSET_A), b"synthetic")
            self.assertEqual(archive.read(ASSET_B), b"second tracked member")

    def test_tracked_stale_or_expired_review_never_contacts_hub(self):
        mod_id = self.install_tracked_fixture()
        hub, token, destination = self.start_hub()
        with patch.object(server.hub_mod.HubClient, "_request", side_effect=AssertionError("stale review contacted Hub")):
            review = self.tracked_review(mod_id)
            self.store.set_setting("hub_url", "http://" + destination + "/different")
            self.tracked_upload(review, status=409)
            self.store.set_setting("hub_url", "http://" + destination)
            self.tracked_upload(review, status=409)
            review = self.tracked_review(mod_id)
            self.store.set_setting("hub_token", "FAKE_PRIVATE_OTHER_TOKEN_12345")
            self.tracked_upload(review, status=409)
            self.store.set_setting("hub_token", token)
            with patch.object(server, "TRACKED_REVIEW_TTL_SECONDS", 0):
                review = self.tracked_review(mod_id)
            self.tracked_upload(review, status=409)
            with patch.object(server, "MAX_TRACKED_REVIEWS", 1):
                evicted = self.tracked_review(mod_id)
                active = self.tracked_review(mod_id)
            self.tracked_upload(evicted, status=409)
            (self.game / ASSET_A).write_bytes(b"different")  # same length
            self.tracked_upload(active, status=409)
            (self.game / ASSET_A).unlink()
            self.tracked_review(mod_id, status=409)
        self.assertEqual(hub.store.list_mods(), [])

    def test_toggling_hub_settings_invalidates_prior_review_even_after_restore(self):
        mod_id = self.install_tracked_fixture()
        hub, _, destination = self.start_hub()
        review = self.tracked_review(mod_id)
        self.request("POST", "settings", {"hub_url": "http://" + destination + "/different"})
        self.request("POST", "settings", {"hub_url": "http://" + destination})
        with patch.object(server.hub_mod.HubClient, "_request", side_effect=AssertionError("invalidated review contacted Hub")):
            self.tracked_upload(review, status=409)
        self.assertEqual(hub.store.list_mods(), [])

    def test_tracked_metadata_change_after_staging_does_not_publish(self):
        mod_id = self.install_tracked_fixture()
        hub, _, _ = self.start_hub()
        review = self.tracked_review(mod_id)
        name_before = review["name"]
        stage_tracked = tracked_package.stage_tracked

        @contextmanager
        def change_after_staging(store, *args):
            with stage_tracked(store, *args) as staged:
                store.update_mod(mod_id, name="FAKE_PRIVATE_LATER_NAME")
                yield staged

        with (patch.object(tracked_package, "stage_tracked", side_effect=change_after_staging),
              patch.object(server, "_hub_upload", side_effect=AssertionError("changed metadata attempted upload")) as upload):
            self.tracked_upload(review, status=409)
            upload.assert_not_called()
        self.assertNotEqual(self.store.get_mod(mod_id)["name"], name_before)
        self.assertEqual(hub.store.list_mods(), [])
        self.tracked_upload(review, status=409)

    def test_tracked_transfer_failure_is_not_replayed_and_removes_local_zip(self):
        mod_id = self.install_tracked_fixture()
        hub, auth, _ = self.start_hub()
        review = self.tracked_review(mod_id)

        def interrupted_transfer(mod_id, path, *, expected_sha256, expected_size):
            with closing(http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=5)) as client:
                client.request("PUT", f"/api/mods/{mod_id}/package", path.read_bytes()[:8], {
                    "Content-Type": "application/octet-stream", "Content-Length": str(expected_size),
                    "Authorization": "Bearer " + auth,
                })
                client.sock.shutdown(socket.SHUT_WR)
                with client.getresponse() as response:
                    response.read()
                    self.assertEqual(response.status, 400)
            raise server.hub_mod.HubError("FAKE_PRIVATE_TRANSFER_FAILURE")

        with patch.object(server.hub_mod.HubClient, "upload_package", side_effect=interrupted_transfer) as transfer:
            self.tracked_upload(review, status=502)
        staged = transfer.call_args.args[1]
        self.assertFalse(staged.parent.exists())
        self.tracked_upload(review, status=409)
        self.assertFalse([mod for mod in hub.store.list_mods() if mod["state"] == "ready"])
        self.assertEqual(list(hub.store.tmp_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
