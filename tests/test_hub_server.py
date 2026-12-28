"""Sprint 6 hub server tests.

Everything runs against disposable temp data directories, an ephemeral
loopback port and synthetic package bytes. No real mod packages, no TrueNAS
dataset and no network beyond loopback are used.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import hub
from hub import HUB_VERSION
from hub.server import ConfigError, create_server

TOKEN = "S6-HUB-TEST-TOKEN-0123456789abcdef"
WRONG_TOKEN = "S6-HUB-WRONG-TOKEN-0123456789abcdef"
MAX_UPLOAD_MB = 1
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
REPO_ROOT = Path(__file__).resolve().parents[1]


def fake_package(label: str, size: int = 256) -> bytes:
    seed = hashlib.sha256(label.encode("utf-8")).digest()
    return b"PK\x03\x04" + (seed * ((size // len(seed)) + 1))[:size]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class HubServerCase(unittest.TestCase):
    max_upload_mb = MAX_UPLOAD_MB

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = create_server(
            host="127.0.0.1",
            port=0,
            data_dir=self.tmp.name,
            token=TOKEN,
            max_upload_mb=self.max_upload_mb,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server, self.server, self.thread)

    @staticmethod
    def _stop_server(server, thread):
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    # -- HTTP helpers ------------------------------------------------------

    def request(self, method, path, body=None, headers=None, token=TOKEN, send_auth=True):
        merged = dict(headers or {})
        if send_auth and token is not None:
            merged["Authorization"] = f"Bearer {token}"
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            merged.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(method, path, body=body, headers=merged)
            response = conn.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            conn.close()

    def json_request(self, method, path, body=None, headers=None, token=TOKEN, send_auth=True):
        status, response_headers, raw = self.request(
            method, path, body=body, headers=headers, token=token, send_auth=send_auth
        )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.fail(f"Expected JSON, got {raw[:200]!r}")
        return status, response_headers, payload

    def reserve(self, name="Asset Pack", filename="AssetPack.zip", data=None, deps=None, extra=None, expect=201):
        if data is None:
            data = fake_package(name)
        payload = {
            "filename": filename,
            "size": len(data),
            "sha256": sha256(data),
            "name": name,
            "version": "1.0",
            "dependencies": list(deps or []),
        }
        if extra:
            payload.update(extra)
        status, _, body = self.json_request("POST", "/api/mods", payload)
        self.assertEqual(status, expect, body)
        return body, data

    def upload(self, mod_id, data, expect=200, headers=None):
        merged = {"Content-Type": "application/octet-stream"}
        if headers:
            merged.update(headers)
        status, response_headers, body = self.json_request(
            "PUT", f"/api/mods/{mod_id}/package", body=data, headers=merged
        )
        if expect is not None:
            self.assertEqual(status, expect, body)
        return status, response_headers, body

    def get_mod(self, mod_id):
        status, _, body = self.json_request("GET", f"/api/mods/{mod_id}")
        self.assertEqual(status, 200, body)
        return body

    def list_mods(self):
        status, _, body = self.json_request("GET", "/api/mods")
        self.assertEqual(status, 200, body)
        self.assertIs(body["ok"], True)
        return body["mods"]

    def package_dir(self) -> Path:
        return Path(self.tmp.name) / "packages"

    def temp_upload_dir(self) -> Path:
        return self.package_dir() / ".tmp"

    def raw_exchange(self, request_bytes: bytes) -> bytes:
        """Send raw bytes on one socket and read until the server closes."""
        import socket

        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(request_bytes)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)

    def pipelined_error(self, method, path, body, headers=None, token=TOKEN) -> bytes:
        """Send an error-triggering request with a body, then a GET /healthz on the same socket."""
        merged = {
            "Host": f"127.0.0.1:{self.port}",
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        if token is not None:
            merged["Authorization"] = f"Bearer {token}"
        merged.update(headers or {})
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(
            f"{key}: {value}\r\n" for key, value in merged.items()
        ) + "\r\n"
        follow = (
            f"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            "Connection: close\r\n\r\n"
        )
        return self.raw_exchange(head.encode("utf-8") + body + follow.encode("utf-8"))


class ConfigurationTests(unittest.TestCase):
    def test_version_is_0_8_0(self):
        self.assertEqual(HUB_VERSION, "0.8.0")
        self.assertEqual(hub.HUB_VERSION, "0.8.0")
        self.assertEqual(hub.MIN_TOKEN_LENGTH, 16)
        self.assertEqual(hub.DEFAULT_DATA_DIR, "/data")
        self.assertEqual(hub.DEFAULT_MAX_UPLOAD_MB, 2048)

    def test_token_is_required_and_minimum_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            for token in ("", "short", "fifteen-chars-x"):
                with self.subTest(token=token):
                    with self.assertRaises(ConfigError) as ctx:
                        create_server(host="127.0.0.1", port=0, data_dir=tmp, token=token)
                    self.assertNotIn(token or "unused", str(ctx.exception))
                    self.assertIn("16", str(ctx.exception))

    def test_token_from_environment_must_be_present(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TSCMM_HUB_TOKEN": ""}, clear=False):
            with self.assertRaises(ConfigError):
                create_server(host="127.0.0.1", port=0, data_dir=tmp, token=None)

    def test_token_with_whitespace_is_refused_without_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            token = "sixteen-chars-with space"
            with self.assertRaises(ConfigError) as ctx:
                create_server(host="127.0.0.1", port=0, data_dir=tmp, token=token)
            self.assertNotIn(token, str(ctx.exception))

    def test_placeholder_token_from_env_example_is_refused(self):
        example = (REPO_ROOT / "hub" / ".env.example").read_text(encoding="utf-8")
        placeholder = next(
            line.split("=", 1)[1].strip()
            for line in example.splitlines()
            if line.startswith("TSCMM_HUB_TOKEN=")
        )
        self.assertTrue(placeholder.lower().startswith("replace-with"))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError) as ctx:
                create_server(host="127.0.0.1", port=0, data_dir=tmp, token=placeholder)
            self.assertIn("placeholder", str(ctx.exception).lower())
            self.assertNotIn(placeholder, str(ctx.exception))
            with self.assertRaises(ConfigError):
                create_server(
                    host="127.0.0.1", port=0, data_dir=tmp,
                    token="REPLACE-WITH-" + "x" * 24,
                )
            with patch.dict(os.environ, {"TSCMM_HUB_TOKEN": placeholder}, clear=False):
                with self.assertRaises(ConfigError):
                    create_server(host="127.0.0.1", port=0, data_dir=tmp, token=None)

    def test_environment_data_dir_and_token_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"TSCMM_HUB_TOKEN": TOKEN, "TSCMM_HUB_DATA_DIR": tmp, "TSCMM_HUB_MAX_UPLOAD_MB": "3"}
            with patch.dict(os.environ, env, clear=False):
                server = create_server(host="127.0.0.1", port=0)
            try:
                self.assertEqual(Path(server.store.data_dir), Path(tmp))
                self.assertEqual(server.max_upload_bytes, 3 * 1024 * 1024)
                self.assertTrue((Path(tmp) / "hub.db").is_file())
                self.assertTrue((Path(tmp) / "packages").is_dir())
            finally:
                server.server_close()

    def test_invalid_upload_limit_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"TSCMM_HUB_MAX_UPLOAD_MB": "zero"}, clear=False
        ):
            with self.assertRaises(ConfigError):
                create_server(host="127.0.0.1", port=0, data_dir=tmp, token=TOKEN)

    def test_unwritable_data_dir_is_refused_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocking_file = Path(tmp) / "not-a-dir"
            blocking_file.write_bytes(b"x")
            with self.assertRaises(ConfigError) as ctx:
                create_server(host="127.0.0.1", port=0, data_dir=str(blocking_file), token=TOKEN)
            self.assertIn("not writable", str(ctx.exception).lower())
            self.assertNotIn(tmp, str(ctx.exception))

    def test_failed_bind_closes_store_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            holder = create_server(host="127.0.0.1", port=0, data_dir=tmp, token=TOKEN)
            port = holder.server_address[1]
            try:
                with self.assertRaises(ConfigError):
                    create_server(host="127.0.0.1", port=port, data_dir=tmp, token=TOKEN)
            finally:
                holder.server_close()

    def test_at_least_sixteen_character_token_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = create_server(host="127.0.0.1", port=0, data_dir=tmp, token="sixteen-chars-ok")
            try:
                self.assertEqual(server.token, "sixteen-chars-ok")
            finally:
                server.server_close()

    def test_module_startup_refuses_short_token_without_echoing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["TSCMM_HUB_TOKEN"] = "short-secret"
            env["TSCMM_HUB_DATA_DIR"] = tmp
            env["TSCMM_HUB_PORT"] = "0"
            proc = subprocess.run(
                [sys.executable, "-m", "hub.server"],
                cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("16", proc.stderr)
            self.assertNotIn("short-secret", proc.stderr)
            self.assertNotIn("short-secret", proc.stdout)


class AuthAndHeadersTests(HubServerCase):
    def test_healthz_is_public_and_minimal(self):
        for token, send in ((None, False), (WRONG_TOKEN, True)):
            with self.subTest(token=token):
                status, headers, body = self.json_request("GET", "/healthz", token=token, send_auth=send)
                self.assertEqual(status, 200)
                self.assertEqual(body, {"ok": True})
                self.assertNotIn("version", body)
                self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
                self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
                self.assertEqual(headers.get("X-Frame-Options"), "DENY")
                self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_api_requires_bearer_token(self):
        cases = [
            {"token": None, "send_auth": False},
            {"token": None, "send_auth": False, "headers": {"Authorization": "Basic dXNlcjpwYXNz"}},
            {"token": WRONG_TOKEN},
            {"token": TOKEN[:-1]},
            {"token": TOKEN + "x"},
        ]
        for case in cases:
            with self.subTest(case=case):
                status, headers, body = self.json_request(
                    "GET", "/api/mods", token=case.get("token"), send_auth=case.get("send_auth", True),
                    headers=case.get("headers"),
                )
                self.assertEqual(status, 401)
                self.assertEqual(body, {"ok": False, "error": "Unauthorized"})
                self.assertIn("Bearer", headers.get("WWW-Authenticate", ""))
                self.assertNotIn(TOKEN, json.dumps(body))
                self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_auth_applies_to_every_api_route_and_method(self):
        for method, path in (
            ("GET", "/api/health"),
            ("GET", "/api/mods"),
            ("POST", "/api/mods"),
            ("GET", "/api/mods/1"),
            ("GET", "/api/mods/1/plan"),
            ("GET", "/api/mods/1/package"),
            ("PUT", "/api/mods/1/package"),
            ("GET", "/api/unknown"),
        ):
            with self.subTest(method=method, path=path):
                status, _, _ = self.json_request(method, path, token=None, send_auth=False)
                self.assertEqual(status, 401)

    def test_health_requires_auth_and_reports_no_paths(self):
        status, _, body = self.json_request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True, "version": HUB_VERSION, "mods": 0, "packages": 0})
        serialized = json.dumps(body)
        self.assertNotIn(TOKEN, serialized)
        self.assertNotIn(self.tmp.name, serialized)
        self.assertNotIn("hub.db", serialized)

    def test_options_has_no_cors_headers(self):
        status, headers, _ = self.json_request("OPTIONS", "/api/mods")
        self.assertEqual(status, 405)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertNotIn("Access-Control-Allow-Headers", headers)

    def test_static_ui_is_public_but_contains_no_data(self):
        status, headers, raw = self.request("GET", "/", token=None, send_auth=False)
        self.assertIn(status, (200, 404))
        self.assertNotIn(TOKEN.encode(), raw)
        if status == 200:
            self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        status, _, _ = self.json_request("GET", "/api/mods")
        self.assertEqual(status, 200)
        self.assertEqual(self.list_mods(), [])

    def test_token_never_appears_in_logs_or_errors(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger = logging.getLogger("tscmod.hub")
        original_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        try:
            # Query string carrying a secret and a wrong bearer header must not be logged.
            status, _, body = self.json_request(
                "GET", f"/api/mods?token={TOKEN}&x=1", token=WRONG_TOKEN
            )
            self.assertEqual(status, 401)
            self.assertNotIn(TOKEN, json.dumps(body))
            self.assertNotIn(WRONG_TOKEN, json.dumps(body))
            self.assertNotIn(TOKEN, stream.getvalue())
            self.assertNotIn(WRONG_TOKEN, stream.getvalue())
            self.assertNotIn("token=", stream.getvalue())

            # An authenticated bad request must not log the header or data paths.
            status, _, body = self.json_request("POST", "/api/mods", {"filename": "../bad.zip"})
            self.assertEqual(status, 400)
            self.assertNotIn(TOKEN, json.dumps(body))
            self.assertNotIn(TOKEN, stream.getvalue())
            self.assertNotIn(self.tmp.name, stream.getvalue())

            status, _, body = self.json_request("GET", "/api/health")
            self.assertEqual(status, 200)
            self.assertNotIn(TOKEN, stream.getvalue())
            self.assertNotIn("token=", stream.getvalue())
        finally:
            logger.removeHandler(handler)
            logger.setLevel(original_level)

    def test_unknown_api_route_is_404_with_auth(self):
        status, _, body = self.json_request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])

    def test_foreign_methods_are_rejected_with_allow(self):
        status, headers, _ = self.json_request("DELETE", "/api/mods")
        self.assertEqual(status, 405)
        self.assertEqual(headers.get("Allow"), "GET, POST")
        status, _, _ = self.json_request("POST", "/api/mods")
        self.assertEqual(status, 400)  # empty JSON object, not a crash


class KeepAliveHygieneTests(HubServerCase):
    def test_auth_error_with_body_closes_connection(self):
        body = json.dumps({"filename": "Asset.zip"}).encode("utf-8")
        raw = self.pipelined_error("POST", "/api/mods", body, token=None)
        self.assertIn(b" 401 ", raw.split(b"\r\n", 1)[0])
        self.assertEqual(raw.count(b"HTTP/1.1 "), 1)
        self.assertNotIn(b" 501 ", raw)
        self.assertNotIn(b" 200 ", raw)
        self.assertIn(b"Connection: close", raw)

    def test_sequential_requests_after_auth_error_on_one_connection(self):
        body = json.dumps({"filename": "Asset.zip"}).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(
                "POST", "/api/mods", body=body, headers={"Content-Type": "application/json"}
            )
            response = conn.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            self.assertEqual(response.status, 401)
            self.assertEqual(payload["error"], "Unauthorized")
            self.assertEqual(response.getheader("Connection"), "close")

            # http.client reconnects because the previous response closed the socket.
            conn.request("GET", "/healthz")
            again = conn.getresponse()
            self.assertEqual(again.status, 200)
            self.assertEqual(json.loads(again.read().decode("utf-8")), {"ok": True})
        finally:
            conn.close()

    def test_conflict_method_and_not_found_with_body_close_connection(self):
        created, data = self.reserve(name="Ready Mod", filename="ReadyMod.zip")
        self.upload(created["id"], data)
        json_body = json.dumps({"value": 1}).encode("utf-8")
        cases = (
            (
                "PUT", f"/api/mods/{created['id']}/package", data,
                {"Content-Type": "application/octet-stream"}, 409,
            ),
            ("POST", "/api/not-a-route", json_body, {}, 404),
            ("POST", "/healthz", json_body, {}, 405),
        )
        for method, path, body, headers, expected in cases:
            with self.subTest(method=method, path=path):
                raw = self.pipelined_error(method, path, body, headers=headers)
                self.assertIn(f" {expected} ".encode(), raw.split(b"\r\n", 1)[0])
                self.assertEqual(raw.count(b"HTTP/1.1 "), 1)
                self.assertNotIn(b" 501 ", raw)
                self.assertIn(b"Connection: close", raw)

                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
                try:
                    merged = dict(headers)
                    merged["Authorization"] = f"Bearer {TOKEN}"
                    conn.request(method, path, body=body, headers=merged)
                    response = conn.getresponse()
                    response.read()
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.getheader("Connection"), "close")

                    conn.request("GET", "/healthz")
                    after = conn.getresponse()
                    self.assertEqual(after.status, 200)
                    after.read()
                finally:
                    conn.close()

    def test_body_read_before_error_keeps_connection_usable(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(
                "POST", "/api/mods", body=b"{not json",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {TOKEN}",
                },
            )
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            self.assertNotEqual(response.getheader("Connection"), "close")
            response.read()

            conn.request("GET", "/healthz")
            after = conn.getresponse()
            self.assertEqual(after.status, 200)
            after.read()
        finally:
            conn.close()


class ModLifecycleTests(HubServerCase):
    def test_create_upload_list_detail_download(self):
        data = fake_package("asset-pack", 4096)
        created, _ = self.reserve(name="Asset Pack", filename="AssetPack.zip", data=data)
        self.assertEqual(set(created), {"ok", "id", "slug", "upload_url"})
        self.assertIs(created["ok"], True)
        self.assertEqual(created["slug"], "asset-pack")
        mod_id = created["id"]
        self.assertEqual(created["upload_url"], f"/api/mods/{mod_id}/package")

        detail = self.get_mod(mod_id)
        self.assertEqual(detail["state"], "reserved")
        self.assertEqual(detail["upload_url"], f"/api/mods/{mod_id}/package")
        self.assertEqual(detail["sha256"], sha256(data))
        self.assertEqual(detail["size_bytes"], len(data))
        self.assertEqual(detail["dependencies"], [])

        # No package bytes exist before the upload.
        status, _, body = self.json_request("GET", f"/api/mods/{mod_id}/package")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])

        status, _, result = self.upload(mod_id, data)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["mod"]["state"], "ready")
        self.assertNotIn("upload_url", result["mod"])

        detail = self.get_mod(mod_id)
        self.assertEqual(detail["state"], "ready")
        self.assertNotIn("upload_url", detail)
        self.assertEqual(detail["parsed_name"], "")
        self.assertEqual(detail["localised_raw"], "")

        mods = self.list_mods()
        self.assertEqual(len(mods), 1)
        self.assertEqual(mods[0]["id"], mod_id)
        self.assertEqual(mods[0]["name"], "Asset Pack")
        self.assertEqual(mods[0]["version"], "1.0")
        self.assertEqual(mods[0]["state"], "ready")
        self.assertNotIn("localised_raw", mods[0])
        self.assertNotIn("package_rel", mods[0])

        status, headers, raw = self.request("GET", f"/api/mods/{mod_id}/package")
        self.assertEqual(status, 200)
        self.assertEqual(raw, data)
        self.assertEqual(headers.get("Content-Type"), "application/octet-stream")
        self.assertEqual(headers.get("Content-Length"), str(len(data)))
        self.assertEqual(headers.get("X-Content-SHA256"), sha256(data))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertIn("AssetPack.zip", headers.get("Content-Disposition", ""))
        self.assertNotIn(self.tmp.name, json.dumps(headers))

        status, _, health = self.json_request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["mods"], 1)
        self.assertEqual(health["packages"], 1)

        # Package was stored under packages/<prefix>/<sha>.<ext>, no temp leftovers.
        expected = self.package_dir() / sha256(data)[:2] / f"{sha256(data)}.zip"
        self.assertTrue(expected.is_file())
        self.assertEqual(expected.read_bytes(), data)
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])

        # Uploading again into a ready record is a conflict.
        status, _, body = self.json_request(
            "PUT", f"/api/mods/{mod_id}/package", body=data,
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(status, 409)
        self.assertFalse(body["ok"])

    def test_plan_returns_200_and_selected_last_without_dependencies(self):
        created, data = self.reserve(name="Solo Mod", filename="SoloMod.zip")
        self.upload(created["id"], data)
        status, _, plan = self.json_request("GET", f"/api/mods/{created['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["ok"], True)
        self.assertIs(plan["installable"], True)
        self.assertEqual([m["slug"] for m in plan["mods"]], ["solo-mod"])
        self.assertEqual(plan["missing"], [])
        self.assertEqual(plan["cycle"], [])
        self.assertEqual(plan["not_ready"], [])
        self.assertNotIn("package_rel", plan["mods"][0])
        self.assertNotIn("localised_raw", plan["mods"][0])

    def test_unknown_mod_routes_are_404(self):
        for method, path in (
            ("GET", "/api/mods/9999"),
            ("GET", "/api/mods/99999999999999999999999999"),
            ("GET", "/api/mods/9999/plan"),
            ("GET", "/api/mods/9999/package"),
            ("PUT", "/api/mods/9999/package"),
        ):
            with self.subTest(method=method, path=path):
                status, _, body = self.json_request(method, path, body=b"x" if method == "PUT" else None)
                self.assertEqual(status, 404)
                self.assertFalse(body["ok"])

    def test_mod_lookup_by_slug_is_supported(self):
        created, _ = self.reserve(name="Sluggy", filename="Sluggy.zip")
        status, _, body = self.json_request("GET", f"/api/mods/{created['slug']}")
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], created["id"])

    def test_slug_collision_gets_a_short_stable_suffix(self):
        first, _ = self.reserve(name="Scenic Route", filename="First.zip", data=fake_package("scene-1"))
        second, _ = self.reserve(name="Scenic Route", filename="Second.zip", data=fake_package("scene-2"))
        self.assertEqual(first["slug"], "scenic-route")
        self.assertNotEqual(second["slug"], first["slug"])
        self.assertTrue(second["slug"].startswith("scenic-route-"))
        self.assertEqual(second["slug"], f"scenic-route-{sha256(fake_package('scene-2'))[:8]}")
        self.assertLessEqual(len(second["slug"]), 64)

    def test_filename_validation_rejects_traversal_and_unsafe_names(self):
        bad_names = [
            "../evil.zip", "..\\evil.zip", "sub/dir/evil.zip", "sub\\dir\\evil.zip",
            "..", ".", "", "   ", "evil.txt", "evil", ".hidden.zip", "evil.zip.",
            " evil.zip", "CON.zip", "nul.zip", "LPT1.rar", "evil\x00.zip", "evil\n.zip",
            "a" * 181 + ".zip",
        ]
        for index, filename in enumerate(bad_names):
            with self.subTest(filename=filename):
                data = fake_package(f"bad-{index}")
                payload = {
                    "filename": filename,
                    "size": len(data),
                    "sha256": sha256(data),
                    "name": "Bad",
                    "version": "1.0",
                }
                status, _, body = self.json_request("POST", "/api/mods", payload)
                self.assertEqual(status, 400, (filename, body))
                self.assertFalse(body["ok"])
        self.assertEqual(self.list_mods(), [])

    def test_allowed_extensions_are_accepted(self):
        for index, ext in enumerate((".zip", ".rwp", ".rpk", ".rdp", ".exe", ".7z", ".rar")):
            with self.subTest(ext=ext):
                self.reserve(name=f"Ext {index}", filename=f"package{ext}")
        self.assertEqual(len(self.list_mods()), 7)

    def test_metadata_type_and_length_validation(self):
        good = fake_package("validation")
        base = {
            "filename": "Valid.zip", "size": len(good), "sha256": sha256(good),
            "name": "Valid", "version": "1.0", "provider": "P", "product": "T",
            "category": "route", "dependencies": [],
        }
        bad_payloads = [
            {**base, "filename": None},
            {**base, "size": "12"},
            {**base, "size": True},
            {**base, "size": 0},
            {**base, "size": -1},
            {**base, "sha256": "abc"},
            {**base, "sha256": "Z" * 64},
            {**base, "sha256": 123},
            {**base, "name": 5},
            {**base, "name": "x" * 201},
            {**base, "version": "1" * 81},
            {**base, "provider": "p" * 121},
            {**base, "product": "t" * 121},
            {**base, "category": "c" * 61},
            {**base, "dependencies": "asset-pack"},
            {**base, "dependencies": ["Bad Slug!"]},
            {**base, "dependencies": [123]},
            {**base, "localised": 7},
            {**base, "localised": "[" + "x" * 9000 + "]"},
            {**base, "name": "Bad\x00Name"},
        ]
        for index, payload in enumerate(bad_payloads):
            with self.subTest(index=index):
                status, _, body = self.json_request("POST", "/api/mods", payload)
                self.assertEqual(status, 400, (index, body))
                self.assertFalse(body["ok"])
        self.assertEqual(self.list_mods(), [])

    def test_invalid_json_and_non_object_bodies_are_rejected(self):
        status, _, raw = self.request(
            "POST", "/api/mods", body=b"{not json", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertFalse(json.loads(raw)["ok"])
        status, _, body = self.json_request("POST", "/api/mods", body=[1, 2, 3])
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        status, _, body = self.json_request("POST", "/api/mods", body=b"\xff\xfe")
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])

    def test_json_body_cap_is_enforced(self):
        status, _, raw = self.request(
            "POST", "/api/mods", body=b"{}",
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(1024 * 1024 + 10),
            },
        )
        self.assertEqual(status, 413)
        self.assertFalse(json.loads(raw)["ok"])


class UploadVerificationTests(HubServerCase):
    def test_sha_mismatch_leaves_no_partial_file_and_keeps_reservation(self):
        created, data = self.reserve(name="Hash Check", filename="HashCheck.zip")
        mod_id = created["id"]
        tampered = bytearray(data)
        tampered[10] ^= 0xFF
        tampered = bytes(tampered)
        self.assertNotEqual(sha256(tampered), sha256(data))

        status, _, body = self.upload(mod_id, tampered, expect=400)
        self.assertFalse(body["ok"])
        self.assertIn("SHA-256", body["error"])
        self.assertEqual(self.get_mod(mod_id)["state"], "reserved")
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])
        prefix_dir = self.package_dir() / sha256(data)[:2]
        self.assertFalse(prefix_dir.exists())

        # Re-posting the same metadata finds the existing reservation instead of a 409.
        retried, _ = self.reserve(name="Hash Check", filename="HashCheck.zip", data=data)
        self.assertEqual(retried["id"], mod_id)
        self.assertEqual(retried["slug"], created["slug"])
        self.assertEqual(retried["upload_url"], created["upload_url"])
        self.assertEqual(self.get_mod(mod_id)["state"], "reserved")
        self.assertEqual(len(self.list_mods()), 1)

        # The reservation is still usable with the original bytes.
        self.upload(mod_id, data, expect=200)
        self.assertEqual(self.get_mod(mod_id)["state"], "ready")
        # A ready duplicate is still a conflict.
        status, _, body = self.json_request(
            "POST", "/api/mods",
            {
                "filename": "HashCheck2.zip", "size": len(data), "sha256": sha256(data),
                "name": "Hash Check Two", "version": "1.0", "dependencies": [],
            },
        )
        self.assertEqual(status, 409)
        self.assertFalse(body["ok"])
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])

    def test_content_length_mismatch_is_rejected(self):
        created, data = self.reserve(name="Length Check", filename="LengthCheck.zip")
        mod_id = created["id"]
        status, _, body = self.json_request(
            "PUT", f"/api/mods/{mod_id}/package", body=b"",
            headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(data) - 1)},
        )
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertEqual(self.get_mod(mod_id)["state"], "reserved")
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])

    def test_oversize_upload_is_rejected_with_413(self):
        created, data = self.reserve(name="Oversize", filename="Oversize.zip")
        mod_id = created["id"]
        status, _, body = self.json_request(
            "PUT", f"/api/mods/{mod_id}/package", body=b"",
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(MAX_UPLOAD_BYTES + 1),
            },
        )
        self.assertEqual(status, 413)
        self.assertFalse(body["ok"])
        self.assertEqual(self.get_mod(mod_id)["state"], "reserved")
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])

    def test_create_oversize_metadata_is_rejected(self):
        data = fake_package("too-big")
        status, _, body = self.json_request(
            "POST", "/api/mods",
            {
                "filename": "TooBig.zip", "size": MAX_UPLOAD_BYTES + 1,
                "sha256": sha256(data), "name": "Too Big", "version": "1.0",
            },
        )
        self.assertEqual(status, 413)
        self.assertFalse(body["ok"])
        self.assertEqual(self.list_mods(), [])

    def test_duplicate_sha_returns_existing_reserved_reservation(self):
        first, data = self.reserve(name="First Mod", filename="FirstMod.zip")
        payload = {
            "filename": "SecondMod.zip", "size": len(data), "sha256": sha256(data),
            "name": "Second Mod", "version": "1.0", "dependencies": [],
        }
        status, _, body = self.json_request("POST", "/api/mods", payload)
        self.assertEqual(status, 201, body)
        self.assertIs(body["ok"], True)
        self.assertEqual(body["id"], first["id"])
        self.assertEqual(body["slug"], first["slug"])
        self.assertEqual(body["upload_url"], first["upload_url"])
        self.assertEqual(set(body), {"ok", "id", "slug", "upload_url"})
        self.assertEqual(len(self.list_mods()), 1)
        self.assertEqual(self.list_mods()[0]["id"], first["id"])
        self.assertEqual(self.list_mods()[0]["state"], "reserved")

        # The returned upload URL resumes the interrupted upload.
        self.upload(body["id"], data, expect=200)
        self.assertEqual(self.get_mod(first["id"])["state"], "ready")
        status, _, duplicate = self.json_request("POST", "/api/mods", payload)
        self.assertEqual(status, 409)
        self.assertFalse(duplicate["ok"])
        self.assertEqual(len(self.list_mods()), 1)

    def test_upload_with_shorter_body_keeps_reservation(self):
        created, data = self.reserve(name="Short Body", filename="ShortBody.zip")
        mod_id = created["id"]
        # Send the full declared Content-Length but cut the socket short by lying to the client code:
        # use a raw socket so the server sees EOF mid-body.
        import socket

        request = (
            f"PUT /api/mods/{mod_id}/package HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {TOKEN}\r\n"
            f"Content-Type: application/octet-stream\r\n"
            f"Content-Length: {len(data)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode() + data[:50]
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(request)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        raw = b"".join(chunks)
        self.assertIn(b" 400 ", raw.split(b"\r\n", 1)[0])
        self.assertEqual(self.get_mod(mod_id)["state"], "reserved")
        self.assertEqual(list(self.temp_upload_dir().iterdir()), [])
        self.assertTrue(self.get_mod(mod_id)["upload_url"].endswith("/package"))


class DependencyPlanTests(HubServerCase):
    def test_list_resolves_existing_and_missing_dependencies(self):
        dep, _ = self.reserve(name="Asset Pack", filename="AssetPack.zip")
        route, _ = self.reserve(name="Scenic Route", filename="Route.zip", deps=[dep["slug"]])
        orphan, _ = self.reserve(name="Orphan Route", filename="Orphan.zip", deps=["ghost-pack"])

        mods = {m["slug"]: m for m in self.list_mods()}
        self.assertEqual(
            mods[route["slug"]]["dependencies"],
            [{"slug": "asset-pack", "name": "Asset Pack", "missing": False}],
        )
        self.assertEqual(
            mods[orphan["slug"]]["dependencies"],
            [{"slug": "ghost-pack", "name": "", "missing": True}],
        )
        self.assertEqual(mods[dep["slug"]]["dependencies"], [])

    def test_plan_is_dependency_first_deduplicated_and_selected_last(self):
        core, core_data = self.reserve(name="Core Assets", filename="Core.zip")
        middle, middle_data = self.reserve(
            name="Middle Pack", filename="Middle.zip", deps=[core["slug"]]
        )
        top, top_data = self.reserve(
            name="Top Route", filename="Top.zip", deps=[middle["slug"], core["slug"]]
        )
        for mod, data in ((core, core_data), (middle, middle_data), (top, top_data)):
            self.upload(mod["id"], data)
        status, _, plan = self.json_request("GET", f"/api/mods/{top['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["ok"], True)
        self.assertIs(plan["installable"], True)
        self.assertEqual([m["slug"] for m in plan["mods"]], ["core-assets", "middle-pack", "top-route"])
        self.assertEqual(plan["missing"], [])
        self.assertEqual(plan["cycle"], [])
        self.assertEqual(plan["not_ready"], [])

    def test_plan_marks_reserved_selected_mod_not_installable(self):
        created, _ = self.reserve(name="Reserved Solo", filename="ReservedSolo.zip")
        status, _, plan = self.json_request("GET", f"/api/mods/{created['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["installable"], False)
        self.assertEqual(plan["missing"], [])
        self.assertEqual(plan["cycle"], [])
        self.assertEqual(
            plan["not_ready"],
            [
                {
                    "id": created["id"],
                    "slug": "reserved-solo",
                    "name": "Reserved Solo",
                    "state": "reserved",
                }
            ],
        )

    def test_plan_marks_reserved_dependency_not_installable(self):
        dep, dep_data = self.reserve(name="Pending Dep", filename="PendingDep.zip")
        route, route_data = self.reserve(
            name="Needs Pending", filename="NeedsPending.zip", deps=[dep["slug"]]
        )
        self.upload(route["id"], route_data)
        status, _, plan = self.json_request("GET", f"/api/mods/{route['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["installable"], False)
        self.assertEqual([m["slug"] for m in plan["mods"]], ["pending-dep", "needs-pending"])
        self.assertEqual(
            plan["not_ready"],
            [
                {
                    "id": dep["id"],
                    "slug": "pending-dep",
                    "name": "Pending Dep",
                    "state": "reserved",
                }
            ],
        )

        self.upload(dep["id"], dep_data)
        status, _, ready_plan = self.json_request("GET", f"/api/mods/{route['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(ready_plan["installable"], True)
        self.assertEqual(ready_plan["not_ready"], [])

    def test_plan_reports_missing_dependency(self):
        orphan, _ = self.reserve(name="Needs Ghost", filename="NeedsGhost.zip", deps=["ghost-pack"])
        status, _, plan = self.json_request("GET", f"/api/mods/{orphan['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["installable"], False)
        self.assertEqual(plan["missing"], [{"slug": "ghost-pack", "name": ""}])
        self.assertEqual([m["slug"] for m in plan["mods"]], ["needs-ghost"])
        self.assertEqual(plan["cycle"], [])

    def test_self_dependency_is_rejected(self):
        with self.subTest("explicit self slug"):
            data = fake_package("self")
            payload = {
                "filename": "SelfMod.zip", "size": len(data), "sha256": sha256(data),
                "name": "Self Mod", "version": "1.0", "dependencies": ["self-mod"],
            }
            status, _, body = self.json_request("POST", "/api/mods", payload)
            self.assertEqual(status, 400)
            self.assertIn("itself", body["error"])
        with self.subTest("explicit name with localised override"):
            data = fake_package("self-localised")
            payload = {
                "filename": "Whatever.zip", "size": len(data), "sha256": sha256(data),
                "name": "Placeholder", "version": "1.0", "localised": "Loop Line V2.0",
                "dependencies": ["loop-line"],
            }
            status, _, body = self.json_request("POST", "/api/mods", payload)
            self.assertEqual(status, 400)
        self.assertEqual(self.list_mods(), [])

    def test_two_mod_cycle_is_reported(self):
        alpha, _ = self.reserve(name="Alpha Route", filename="Alpha.zip", deps=["beta-route"])
        beta, _ = self.reserve(name="Beta Route", filename="Beta.zip", deps=["alpha-route"])
        status, _, plan = self.json_request("GET", f"/api/mods/{alpha['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["installable"], False)
        self.assertEqual(set(plan["cycle"]), {"alpha-route", "beta-route"})
        self.assertEqual(plan["missing"], [])
        # Same result regardless of which member of the cycle is selected.
        status, _, beta_plan = self.json_request("GET", f"/api/mods/{beta['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(beta_plan["installable"], False)
        self.assertEqual(set(beta_plan["cycle"]), {"alpha-route", "beta-route"})

    def test_three_mod_cycle_is_reported(self):
        self.reserve(name="One Route", filename="One.zip", deps=["three-route"])
        self.reserve(name="Two Route", filename="Two.zip", deps=["one-route"])
        three, _ = self.reserve(name="Three Route", filename="Three.zip", deps=["two-route"])
        status, _, plan = self.json_request("GET", f"/api/mods/{three['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["installable"], False)
        self.assertEqual(set(plan["cycle"]), {"one-route", "two-route", "three-route"})

    def test_plan_works_for_slug_reference(self):
        top, _ = self.reserve(name="Slug Plan", filename="SlugPlan.zip")
        status, _, plan = self.json_request("GET", f"/api/mods/{top['slug']}/plan")
        self.assertEqual(status, 200)
        self.assertEqual([m["slug"] for m in plan["mods"]], ["slug-plan"])

    def test_dependencies_are_deduplicated_and_order_preserved(self):
        first, _ = self.reserve(name="First Dep", filename="FirstDep.zip")
        second, _ = self.reserve(name="Second Dep", filename="SecondDep.zip")
        top, _ = self.reserve(
            name="Top", filename="Top.zip",
            deps=[second["slug"], first["slug"], second["slug"], first["slug"]],
        )
        status, _, plan = self.json_request("GET", f"/api/mods/{top['id']}/plan")
        self.assertEqual(status, 200)
        self.assertEqual([m["slug"] for m in plan["mods"]], ["second-dep", "first-dep", "top"])
        mods = {m["slug"]: m for m in self.list_mods()}
        self.assertEqual(
            [d["slug"] for d in mods["top"]["dependencies"]], ["second-dep", "first-dep"]
        )

    def test_dependency_added_later_stops_being_missing(self):
        route, route_data = self.reserve(name="Late Route", filename="Late.zip", deps=["late-dep"])
        mods = {m["slug"]: m for m in self.list_mods()}
        self.assertTrue(mods["late-route"]["dependencies"][0]["missing"])
        self.reserve(name="Late Dep", filename="LateDep.zip")
        mods = {m["slug"]: m for m in self.list_mods()}
        self.assertEqual(
            mods["late-route"]["dependencies"],
            [{"slug": "late-dep", "name": "Late Dep", "missing": False}],
        )
        # Both are still reserved, so the plan is not installable yet.
        status, _, pending_plan = self.json_request("GET", f"/api/mods/{route['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(pending_plan["installable"], False)
        self.assertEqual(
            {item["slug"] for item in pending_plan["not_ready"]},
            {"late-dep", "late-route"},
        )

        late_dep, late_dep_data = self.reserve(name="Late Dep", filename="LateDep.zip")
        self.upload(late_dep["id"], late_dep_data)
        self.upload(route["id"], route_data)
        status, _, plan = self.json_request("GET", f"/api/mods/{route['id']}/plan")
        self.assertEqual(status, 200)
        self.assertIs(plan["installable"], True)
        self.assertEqual([m["slug"] for m in plan["mods"]], ["late-dep", "late-route"])
        self.assertEqual(plan["not_ready"], [])


class LocalisationMetadataTests(HubServerCase):
    def test_localisation_name_and_version_override_explicit_fields(self):
        created, _ = self.reserve(
            name="Ignored Name", filename="Apeldoorn.zip",
            extra={"version": "9.9", "localised": "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"},
        )
        detail = self.get_mod(created["id"])
        self.assertEqual(detail["name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(detail["version"], "2.0")
        self.assertEqual(detail["parsed_name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(detail["parsed_version"], "2.0")
        self.assertEqual(
            detail["localised_raw"], "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"
        )
        self.assertEqual(self.list_mods()[0]["name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(self.list_mods()[0]["version"], "2.0")

    def test_trailing_version_and_apostrophe_are_preserved(self):
        created, _ = self.reserve(
            name="", filename="Hart.zip", extra={"localised": "'t Hart van Nederland V2.0"},
        )
        detail = self.get_mod(created["id"])
        self.assertEqual(detail["name"], "'t Hart van Nederland")
        self.assertEqual(detail["version"], "2.0")
        self.assertEqual(detail["slug"], "t-hart-van-nederland")

    def test_localisation_mapping_uses_english_fallback_without_error(self):
        created, _ = self.reserve(
            name="Explicit", filename="Fallback.zip",
            extra={"localised": {"de": "Nur Deutsch V1.5"}},
        )
        detail = self.get_mod(created["id"])
        self.assertEqual(detail["name"], "Nur Deutsch")
        self.assertEqual(detail["version"], "1.5")
        self.assertEqual(detail["parsed_version"], "1.5")
        self.assertTrue(detail["localised_raw"].startswith("{"))

    def test_localisation_without_version_falls_back_to_explicit_fields(self):
        created, _ = self.reserve(
            name="Explicit Name", filename="NoVersion.zip",
            extra={"version": "3.1", "localised": "Just A Name"},
        )
        detail = self.get_mod(created["id"])
        self.assertEqual(detail["name"], "Just A Name")
        self.assertEqual(detail["version"], "3.1")
        self.assertEqual(detail["parsed_name"], "Just A Name")
        self.assertEqual(detail["parsed_version"], "")

    def test_uuid_and_unicode_names_are_kept_and_slug_is_stable(self):
        created, _ = self.reserve(
            name="", filename="Utretch.zip", extra={"localised": "Maastricht -> Utrecht V3.2"},
        )
        detail = self.get_mod(created["id"])
        self.assertEqual(detail["name"], "Maastricht -> Utrecht")
        self.assertEqual(detail["version"], "3.2")
        self.assertEqual(detail["slug"], "maastricht-utrecht")


class PersistenceTests(unittest.TestCase):
    def test_metadata_and_packages_survive_restart_with_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = fake_package("persisted", 2048)

            def start():
                server = create_server(
                    host="127.0.0.1", port=0, data_dir=tmp, token=TOKEN, max_upload_mb=MAX_UPLOAD_MB
                )
                thread = threading.Thread(
                    target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
                )
                thread.start()
                return server, thread, server.server_address[1]

            def stop(server, thread):
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()

            server1, thread1, port1 = start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port1, timeout=10)
                payload = {
                    "filename": "Persist.zip", "size": len(data), "sha256": sha256(data),
                    "name": "Persist Me", "version": "1.0", "dependencies": [],
                }
                conn.request(
                    "POST", "/api/mods", body=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"},
                )
                response = conn.getresponse()
                body = json.loads(response.read())
                self.assertEqual(response.status, 201)
                mod_id = body["id"]
                conn.close()

                conn = http.client.HTTPConnection("127.0.0.1", port1, timeout=10)
                conn.request(
                    "PUT", f"/api/mods/{mod_id}/package", body=data,
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Authorization": f"Bearer {TOKEN}",
                    },
                )
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, 200)
                conn.close()
            finally:
                stop(server1, thread1)

            # WAL is configured on the hub DB.
            db = sqlite3.connect(str(Path(tmp) / "hub.db"))
            try:
                mode = db.execute("PRAGMA journal_mode").fetchone()[0]
            finally:
                db.close()
            self.assertEqual(str(mode).lower(), "wal")

            server2, thread2, port2 = start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port2, timeout=10)
                conn.request("GET", "/api/mods", headers={"Authorization": f"Bearer {TOKEN}"})
                response = conn.getresponse()
                listing = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(len(listing["mods"]), 1)
                self.assertEqual(listing["mods"][0]["state"], "ready")
                self.assertEqual(listing["mods"][0]["name"], "Persist Me")
                self.assertEqual(listing["mods"][0]["sha256"], sha256(data))
                conn.close()

                conn = http.client.HTTPConnection("127.0.0.1", port2, timeout=10)
                conn.request(
                    "GET", f"/api/mods/{mod_id}/package",
                    headers={"Authorization": f"Bearer {TOKEN}"},
                )
                response = conn.getresponse()
                downloaded = response.read()
                self.assertEqual(response.status, 200)
                self.assertEqual(downloaded, data)
                self.assertEqual(response.getheader("X-Content-SHA256"), sha256(data))
                conn.close()
            finally:
                stop(server2, thread2)


if __name__ == "__main__":
    unittest.main()
