"""Sprint 6 client hub module, local API proxies and hub install orchestration.

Everything runs against loopback stub servers and synthetic ZIP packages in
disposable temp directories. No real hub, token, key or game files.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import tscmod
from tscmod import hub as hub_mod
from tscmod.server import APP_VERSION, serve
from tscmod.store import Store

TOKEN = "qa-hub-token-0123456789abcdef"
SECRET = "qa-settings-secret-token-0123456789"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return path


def package_entry(hub_id: int, slug: str, data: bytes, *, name: str | None = None,
                  version: str = "1.0", filename: str | None = None) -> dict:
    return {
        "id": hub_id,
        "slug": slug,
        "name": name or slug.title(),
        "version": version,
        "provider": "QA",
        "product": slug,
        "category": "freeware",
        "filename": filename or f"{slug}.zip",
        "sha256": sha(data),
        "size": len(data),
    }


class StubHub:
    """Configurable in-process stand-in for the central hub."""

    def __init__(self, token: str = TOKEN):
        self.token = token
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.mods: list[dict] = []
        self.plans: dict[int, dict] = {}
        self.packages: dict[int, bytes] = {}
        self.expected_sha: dict[int, str] = {}
        self.download_checksum: dict[int, str] = {}
        self.download_body: dict[int, bytes] = {}
        self.uploaded: dict[int, bytes] = {}
        self.created_meta: list[dict] = []
        self.next_id = 1
        self.create_status = 201
        self.create_error = "duplicate package"
        self.list_status = 200
        self.list_body: bytes | None = None
        self.health_status = 200
        self.health_body: bytes | None = None
        self.redirect: dict | None = None
        self.download_started = threading.Event()
        self.download_gate: threading.Event | None = None
        self.base_url = ""

    def record(self, method: str, path: str, headers) -> None:
        with self.lock:
            self.requests.append({
                "method": method,
                "path": path,
                "authorization": headers.get("Authorization", ""),
            })

    def request_paths(self, method: str) -> list[str]:
        with self.lock:
            return [r["path"] for r in self.requests if r["method"] == method]


class _HubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep test output clean
        pass

    @property
    def stub(self) -> StubHub:
        return self.server.stub

    def _send(self, status: int, body: bytes = b"", headers: dict | None = None,
              content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"))

    def _authorized(self) -> bool:
        expected = "Bearer " + self.stub.token
        if self.headers.get("Authorization") != expected:
            self._json(401, {"ok": False, "error": "unauthorized"})
            return False
        return True

    def do_GET(self):
        self.stub.record("GET", self.path, self.headers)
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            self._json(200, {"ok": True})
            return
        if not self._authorized():
            return
        redirect = self.stub.redirect
        if redirect and path == redirect["from"]:
            self._send(redirect.get("status", 302), b"", {"Location": redirect["to"]})
            return
        if path == "/mods2":
            self._json(200, {"ok": True, "mods": self.stub.mods})
            return
        if path == "/api/health":
            if self.stub.health_body is not None:
                self._send(self.stub.health_status, self.stub.health_body)
            else:
                self._json(self.stub.health_status, {"ok": True, "version": "0.7.0", "mods": 0, "packages": 0})
            return
        if path == "/api/mods":
            if self.stub.list_body is not None:
                self._send(self.stub.list_status, self.stub.list_body)
            else:
                self._json(self.stub.list_status, {"ok": True, "mods": self.stub.mods})
            return
        match = re.fullmatch(r"/api/mods/(\d+)/plan", path)
        if match:
            hub_id = int(match.group(1))
            plan = self.stub.plans.get(hub_id)
            if plan is None:
                self._json(404, {"ok": False, "error": "mod not found"})
                return
            self._json(200, plan)
            return
        match = re.fullmatch(r"/api/mods/(\d+)/package", path)
        if match:
            hub_id = int(match.group(1))
            payload = self.stub.download_body.get(hub_id, self.stub.packages.get(hub_id))
            if payload is None:
                self._json(404, {"ok": False, "error": "package not found"})
                return
            checksum = self.stub.download_checksum.get(hub_id, sha(payload))
            if self.stub.download_gate is not None:
                self.stub.download_started.set()
                self.stub.download_gate.wait(5)
            self._send(200, payload, {
                "X-Content-SHA256": checksum,
            }, content_type="application/octet-stream")
            return
        match = re.fullmatch(r"/api/mods/(\d+)", path)
        if match:
            hub_id = int(match.group(1))
            for mod in self.stub.mods:
                if mod.get("id") == hub_id:
                    self._json(200, {"ok": True, "mod": mod})
                    return
            self._json(404, {"ok": False, "error": "mod not found"})
            return
        self._json(404, {"ok": False, "error": "unknown endpoint"})

    def do_POST(self):
        self.stub.record("POST", self.path, self.headers)
        if not self._authorized():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path != "/api/mods":
            self._json(404, {"ok": False, "error": "unknown endpoint"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        meta = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        if self.stub.create_status != 201:
            self._json(self.stub.create_status, {"ok": False, "error": self.stub.create_error})
            return
        hub_id = self.stub.next_id
        self.stub.next_id += 1
        self.stub.created_meta.append(meta)
        record = {"id": hub_id, "slug": f"mod-{hub_id}", "name": meta.get("name", ""),
                  "version": meta.get("version", ""), "state": "reserved"}
        self.stub.mods.append(record)
        self._json(201, {"id": hub_id, "slug": record["slug"], "upload_url": f"/api/mods/{hub_id}/package"})

    def do_PUT(self):
        self.stub.record("PUT", self.path, self.headers)
        if not self._authorized():
            return
        path = urllib.parse.urlsplit(self.path).path
        match = re.fullmatch(r"/api/mods/(\d+)/package", path)
        if not match:
            self._json(404, {"ok": False, "error": "unknown endpoint"})
            return
        hub_id = int(match.group(1))
        length = int(self.headers.get("Content-Length") or 0)
        payload = self.rfile.read(length)
        expected = self.stub.expected_sha.get(hub_id)
        if expected is not None and sha(payload) != expected:
            self._json(400, {"ok": False, "error": "checksum mismatch"})
            return
        self.stub.uploaded[hub_id] = payload
        self.stub.packages[hub_id] = payload
        self._json(200, {"ok": True, "mod_id": hub_id})


class StubHubCase(unittest.TestCase):
    def start_hub(self, token: str = TOKEN) -> StubHub:
        stub = StubHub(token)
        server = ThreadingHTTPServer(("127.0.0.1", 0), _HubHandler)
        server.stub = stub
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        stub.base_url = f"http://127.0.0.1:{server.server_port}"
        stub.server = server
        return stub


class HubClientTests(StubHubCase):
    def test_url_validation_and_normalisation(self):
        self.assertEqual(hub_mod.validate_base_url("http://127.0.0.1:8088/"), "http://127.0.0.1:8088")
        self.assertEqual(hub_mod.validate_base_url(" https://hub.example.com/base/ "),
                         "https://hub.example.com/base")
        for bad in ("ftp://hub", "file:///tmp/x", "hub.example.com", "http://user:pw@hub",
                    "http://hub/?token=secret", "http://hub/#frag", "http://hub/a b",
                    "http://hub:notaport"):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    hub_mod.validate_base_url(bad)
        with self.assertRaises(ValueError):
            hub_mod.HubClient("http://127.0.0.1:1", "")
        client = hub_mod.HubClient("http://127.0.0.1:1/", TOKEN)
        self.assertEqual(client.base_url, "http://127.0.0.1:1")

    def test_health_and_list_send_the_bearer_header(self):
        stub = self.start_hub()
        stub.mods = [{"id": 1, "slug": "route", "name": "Route", "state": "ready"}]
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        self.assertEqual(client.health()["version"], "0.7.0")
        self.assertEqual(client.list_mods(), stub.mods)
        self.assertEqual(client.get_mod(1)["id"], 1)
        self.assertTrue(stub.requests)
        for request in stub.requests:
            self.assertEqual(request["authorization"], "Bearer " + TOKEN)

    def test_auth_failure_is_plain_and_token_free(self):
        stub = self.start_hub()
        client = hub_mod.HubClient(stub.base_url, "wrong-token-0123456789")
        with self.assertRaises(hub_mod.HubError) as caught:
            client.list_mods()
        self.assertEqual(caught.exception.status, 401)
        self.assertNotIn("wrong-token", str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_404_500_and_malformed_json(self):
        stub = self.start_hub()
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        with self.assertRaises(hub_mod.HubError) as caught:
            client.get_mod(999)
        self.assertEqual(caught.exception.status, 404)

        stub.list_status = 500
        stub.list_body = b'{"ok": false, "error": "boom"}'
        with self.assertRaises(hub_mod.HubError) as caught:
            client.list_mods()
        self.assertEqual(caught.exception.status, 500)
        self.assertIn("500", str(caught.exception))

        stub.list_status = 200
        stub.list_body = b"{not json"
        with self.assertRaises(hub_mod.HubError) as caught:
            client.list_mods()
        self.assertIn("invalid JSON", str(caught.exception))

    def test_oversized_json_is_refused(self):
        stub = self.start_hub()
        stub.list_body = b'{"mods": "' + b"a" * 4096 + b'"}'
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        with patch.object(hub_mod, "MAX_JSON_BYTES", 1024):
            with self.assertRaises(hub_mod.HubError) as caught:
                client.list_mods()
        self.assertIn("too large", str(caught.exception))

    def test_same_origin_redirect_is_followed(self):
        stub = self.start_hub()
        stub.redirect = {"from": "/api/mods", "to": "/mods2"}
        stub.mods = [{"id": 2, "slug": "two"}]
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        self.assertEqual(client.list_mods(), stub.mods)
        self.assertIn("/mods2", stub.request_paths("GET"))

    def test_cross_origin_redirect_is_refused(self):
        stub = self.start_hub()
        stub.redirect = {"from": "/api/mods", "to": "http://localhost:9/api/mods"}
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        with self.assertRaises(hub_mod.HubError) as caught:
            client.list_mods()
        self.assertIn("different origin", str(caught.exception))

    def test_download_streams_and_verifies(self):
        stub = self.start_hub()
        payload = b"package-bytes" * 100
        stub.packages[4] = payload
        destination = Path(self.tempdir()) / "out" / "package.zip"
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        info = client.download_package(4, destination)
        self.assertEqual(destination.read_bytes(), payload)
        self.assertEqual(info["sha256"], sha(payload))
        self.assertEqual(info["size"], len(payload))

    def test_download_hash_mismatch_removes_the_file(self):
        stub = self.start_hub()
        payload = b"payload" * 50
        stub.packages[5] = payload
        stub.download_checksum[5] = sha(b"different bytes")
        destination = Path(self.tempdir()) / "bad.zip"
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        with self.assertRaises(hub_mod.HubError):
            client.download_package(5, destination)
        self.assertFalse(destination.exists())
        self.assertFalse(destination.with_name("bad.zip.part").exists())

    def test_download_requires_a_checksum_and_enforces_the_size_cap(self):
        stub = self.start_hub()
        payload = b"x" * 2048
        stub.packages[6] = payload
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        destination = Path(self.tempdir()) / "capped.zip"
        with self.assertRaises(hub_mod.HubError):
            client.download_package(6, destination, max_bytes=1024)
        self.assertFalse(destination.exists())

    def test_missing_advertised_checksum_is_refused(self):
        stub = self.start_hub()
        payload = b"x" * 32
        stub.packages[7] = payload
        stub.download_checksum[7] = ""
        # An empty header falls back to the expected argument; without either
        # the client must refuse.
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        with self.assertRaises(hub_mod.HubError):
            client.download_package(7, Path(self.tempdir()) / "none.zip")

    def test_upload_streams_and_rejects_local_hash_changes(self):
        stub = self.start_hub()
        package = make_zip(Path(self.tempdir()) / "pkg.zip", {"Assets/x.txt": b"data"})
        stub.expected_sha[1] = sha(package.read_bytes())
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        client.upload_package(1, package, expected_sha256=sha(package.read_bytes()))
        self.assertEqual(stub.uploaded[1], package.read_bytes())
        with self.assertRaises(hub_mod.HubError):
            client.upload_package(1, package, expected_sha256="0" * 64)

    def test_upload_server_hash_rejection_is_reported(self):
        stub = self.start_hub()
        package = make_zip(Path(self.tempdir()) / "pkg.zip", {"Assets/x.txt": b"data"})
        stub.expected_sha[2] = sha(b"other package")
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        with self.assertRaises(hub_mod.HubError) as caught:
            client.upload_package(2, package)
        self.assertEqual(caught.exception.status, 400)

    def test_plan_and_create(self):
        stub = self.start_hub()
        stub.plans[3] = {"ok": True, "installable": True, "mods": [], "missing": [], "cycle": []}
        client = hub_mod.HubClient(stub.base_url, TOKEN)
        self.assertTrue(client.plan(3)["installable"])
        created = client.create_mod({"filename": "a.zip", "size": 1, "sha256": "0" * 64})
        self.assertEqual(created["id"], 1)
        self.assertEqual(stub.created_meta[0]["filename"], "a.zip")

    def tempdir(self) -> str:
        directory = tempfile.mkdtemp(prefix="tsc-hub-client-")
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        return directory


class LocalApiCase(StubHubCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-hub-api-")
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
        self.server = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port
        self.stub = self.start_hub()

    def raw(self, method: str, path: str, body=None, *, headers: dict | None = None,
            timeout: float = 20):
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        request_headers = {"X-TSC-Local": "1"}
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            connection.request(method, path, payload, request_headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8")
        finally:
            connection.close()
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError:
            data = {"_raw": text}
        return response.status, data, text

    def request(self, method: str, path: str, body=None, *, status: int = 200, headers=None):
        code, data, text = self.raw(method, path, body, headers=headers)
        self.assertEqual(code, status, text)
        return data

    def configure_hub(self, token: str = TOKEN):
        self.store.set_setting("hub_url", self.stub.base_url)
        self.store.set_setting("hub_token", token)


class SettingsRedactionTests(LocalApiCase):
    def test_hub_settings_are_saved_and_the_token_is_redacted(self):
        data = self.request("POST", "/api/settings", {
            "hub_url": self.stub.base_url + "/",
            "hub_token": SECRET,
        })
        settings = data["config"]["settings"]
        self.assertEqual(settings["hub_url"], self.stub.base_url)
        self.assertTrue(settings["hub_token_set"])
        self.assertNotIn("hub_token", settings)
        self.assertEqual(self.store.get_setting("hub_token"), SECRET)

        for path in ("/api/state", "/api/settings", "/api/export"):
            _code, _payload, text = self.raw("GET", path)
            self.assertNotIn(SECRET, text, path)

        activity = self.store.recent_activity(200)
        self.assertNotIn(SECRET, json.dumps(activity))

    def test_blank_token_keeps_the_stored_one_and_clear_removes_it(self):
        self.store.set_setting("hub_token", SECRET)
        data = self.request("POST", "/api/settings", {"hub_token": ""})
        self.assertTrue(data["config"]["settings"]["hub_token_set"])
        self.assertEqual(self.store.get_setting("hub_token"), SECRET)

        data = self.request("POST", "/api/settings", {"hub_token_clear": True})
        self.assertFalse(data["config"]["settings"]["hub_token_set"])
        self.assertEqual(self.store.get_setting("hub_token"), "")

        self.request("POST", "/api/settings", {"hub_token": SECRET, "hub_token_clear": True},
                     status=400)
        self.request("POST", "/api/settings", {"hub_token_clear": "yes"}, status=400)

    def test_hub_url_validation(self):
        self.request("POST", "/api/settings", {"hub_url": "ftp://hub"}, status=400)
        self.request("POST", "/api/settings", {"hub_url": "http://user:pw@hub"}, status=400)
        data = self.request("POST", "/api/settings", {"hub_url": ""})
        self.assertEqual(data["config"]["settings"]["hub_url"], "")


class HubProxyTests(LocalApiCase):
    def test_test_endpoint_success_and_failures(self):
        self.request("POST", "/api/hub/test", {}, status=400)  # nothing configured
        self.configure_hub()
        data = self.request("POST", "/api/hub/test", {})
        self.assertEqual(data, {"ok": True, "version": "0.7.0"})

        self.store.set_setting("hub_token", "wrong-token-0123456789")
        _code, _payload, text = self.raw("POST", "/api/hub/test", {})
        self.assertEqual(_code, 401)
        self.assertNotIn("wrong-token", text)

        self.store.set_setting("hub_url", "http://127.0.0.1:9")
        code, payload, text = self.raw("POST", "/api/hub/test", {})
        self.assertEqual(code, 502, text)
        self.assertEqual(payload["ok"], False)

    def test_mods_and_plan_are_proxied(self):
        self.configure_hub()
        route_data = b"route-package"
        dep_data = b"dep-package"
        dep = package_entry(1, "assetpack", dep_data)
        route = package_entry(2, "route", route_data)
        self.stub.mods = [dep, route]
        self.stub.plans[2] = {
            "ok": True, "installable": True, "mods": [dep, route], "missing": [], "cycle": [],
        }
        data = self.request("GET", "/api/hub/mods")
        self.assertEqual([m["id"] for m in data["mods"]], [1, 2])
        plan = self.request("GET", "/api/hub/mods/2/plan")
        self.assertTrue(plan["installable"])
        self.assertEqual([m["slug"] for m in plan["mods"]], ["assetpack", "route"])
        self.assertEqual(plan["plan"]["mods"][-1]["slug"], "route")
        detail = self.request("GET", "/api/hub/mods/2")
        self.assertEqual(detail["mod"]["id"], 2)

        self.request("GET", "/api/hub/mods/99/plan", status=404)

    def test_tracked_upload_checks_package_and_forwards_reviewed_metadata(self):
        self.configure_hub()
        members = {"Assets/QA/Route/a.bin": b"route"}
        source = make_zip(self.temp / "Private Original.zip", members)
        plan = self.request("POST", "/api/install/preview", {"source": str(source)})["plan"]
        mod_id = self.request("POST", "/api/install/commit", {"token": plan["token"],
                              "name": "Route", "version": "2.0", "category": "freeware"})["result"]["mod_id"]
        review = self.request("POST", "/api/hub/upload/tracked/preview", {"mod_id": mod_id})["review"]
        self.assertEqual(self.stub.requests, [])
        self.stub.next_id = 7
        data = self.request("POST", "/api/hub/upload/tracked", {
            "review_id": review["review_id"], "confirm_rights": True,
        })
        self.assertEqual(data["mod"]["id"], 7)
        meta = self.stub.created_meta[0]
        self.stub.create_status = 409
        self.stub.create_error = "private synthetic Hub error"
        retry = self.request("POST", "/api/hub/upload/tracked/preview", {"mod_id": mod_id})["review"]
        failure = self.request("POST", "/api/hub/upload/tracked", {
            "review_id": retry["review_id"], "confirm_rights": True,
        }, status=409)
        self.assertNotIn(self.stub.create_error, failure["error"])
        self.assertEqual(self.stub.request_paths("PUT"), ["/api/mods/7/package"])
        for field in ("name", "version", "provider", "product", "category"):
            self.assertEqual(meta[field], review[field])
        payload = self.stub.uploaded[7]
        self.assertEqual(meta["filename"], f"tracked-mod-{mod_id}.zip")
        self.assertEqual(meta["size"], len(payload))
        self.assertEqual(meta["sha256"], sha(payload))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, members)

    def test_localisation_parse_endpoint(self):
        try:
            import tscmod.localisation  # noqa: F401
        except ImportError:
            self.skipTest("localisation parser has not landed yet")
        data = self.request("POST", "/api/localisation/parse",
                            {"text": "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"})
        self.assertEqual(data["name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(data["version"], "2.0")
        self.request("POST", "/api/localisation/parse", {}, status=400)
        self.request("POST", "/api/localisation/parse",
                     {"text": "x" * (65 * 1024)}, status=413)


class HubInstallTests(LocalApiCase):
    def build_plan(self, dep_data: bytes, route_data: bytes):
        dep = package_entry(1, "assetpack", dep_data, name="Asset Pack", version="1.0")
        route = package_entry(2, "route", route_data, name="Route", version="2.0")
        self.stub.mods = [dep, route]
        self.stub.packages[1] = dep_data
        self.stub.packages[2] = route_data
        self.stub.plans[2] = {
            "ok": True, "installable": True, "mods": [dep, route], "missing": [], "cycle": [],
        }
        return dep, route

    def test_installs_dependencies_first_and_skips_by_sha_on_rerun(self):
        self.configure_hub()
        dep_data = make_zip(self.temp / "dep.zip", {"Assets/QA/Dep/dep.bin": b"dep"}).read_bytes()
        route_data = make_zip(self.temp / "route.zip", {"Assets/QA/Route/route.bin": b"route"}).read_bytes()
        dep, route = self.build_plan(dep_data, route_data)

        data = self.request("POST", "/api/hub/install", {"id": 2})
        result = data["result"]
        self.assertEqual([m["status"] for m in result["mods"]], ["installed", "installed"])
        self.assertEqual((result["installed"], result["skipped"], result["failed"]), (2, 0, 0))
        self.assertEqual(self.stub.request_paths("GET")[-2:],
                         ["/api/mods/1/package", "/api/mods/2/package"])

        mods = {m["name"]: m for m in self.store.list_mods()}
        self.assertEqual(set(mods), {"Asset Pack", "Route"})
        self.assertEqual(mods["Asset Pack"]["version"], "1.0")
        self.assertEqual(mods["Route"]["source_sha256"], route["sha256"])
        self.assertEqual(mods["Asset Pack"]["source_sha256"], dep["sha256"])
        self.assertTrue((self.game / "Assets/QA/Dep/dep.bin").is_file())
        self.assertTrue((self.game / "Assets/QA/Route/route.bin").is_file())

        downloads_before = self.stub.request_paths("GET").count("/api/mods/1/package")
        again = self.request("POST", "/api/hub/install", {"id": 2})["result"]
        self.assertEqual([m["status"] for m in again["mods"]], ["skipped", "skipped"])
        self.assertEqual((again["installed"], again["skipped"], again["failed"]), (0, 2, 0))
        self.assertEqual(self.stub.request_paths("GET").count("/api/mods/1/package"), downloads_before)
        self.assertEqual(len(self.store.list_mods()), 2)

    def test_missing_and_cycle_are_rejected_before_download(self):
        self.configure_hub()
        self.stub.plans[2] = {
            "ok": True, "installable": False, "mods": [], "cycle": [],
            "missing": [{"slug": "assetpack", "name": "Asset Pack"}],
        }
        code, payload, text = self.raw("POST", "/api/hub/install", {"id": 2})
        self.assertEqual(code, 409, text)
        self.assertIn("assetpack", payload["error"])
        self.assertEqual(self.stub.request_paths("GET"), ["/api/mods/2/plan"])

        self.stub.plans[2] = {
            "ok": True, "installable": False, "mods": [], "missing": [],
            "cycle": ["a", "b", "a"],
        }
        code, payload, text = self.raw("POST", "/api/hub/install", {"id": 2})
        self.assertEqual(code, 409, text)
        self.assertIn("cycle", payload["error"])
        self.assertFalse(any("/package" in p for p in self.stub.request_paths("GET")))
        self.assertEqual(self.store.list_mods(), [])

    def test_pre_download_failure_installs_nothing_and_cleans_temp(self):
        self.configure_hub()
        dep_data = make_zip(self.temp / "dep.zip", {"Assets/QA/Dep/dep.bin": b"dep"}).read_bytes()
        route_data = make_zip(self.temp / "route.zip", {"Assets/QA/Route/route.bin": b"route"}).read_bytes()
        self.build_plan(dep_data, route_data)
        # Same length, different bytes, checksum header still advertises the plan hash.
        self.stub.download_body[2] = b"X" * len(route_data)
        self.stub.download_checksum[2] = sha(route_data)

        created: list[str] = []
        real_mkdtemp = tempfile.mkdtemp

        def fake_mkdtemp(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            created.append(path)
            return path

        with patch("tscmod.server.tempfile.mkdtemp", side_effect=fake_mkdtemp):
            code, payload, text = self.raw("POST", "/api/hub/install", {"id": 2})
        self.assertEqual(code, 200, text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["installed"], 0)
        self.assertEqual(payload["result"]["failed"], 1)
        self.assertIn("checksum", payload["message"].lower())
        self.assertEqual(self.store.list_mods(), [])
        self.assertFalse((self.game / "Assets/QA/Dep/dep.bin").exists())
        self.assertTrue(created)
        self.assertFalse(any(Path(path).exists() for path in created))

    def test_stops_at_first_failure_and_keeps_earlier_installs(self):
        self.configure_hub()
        dep_data = make_zip(self.temp / "dep.zip", {"Assets/QA/Dep/dep.bin": b"dep"}).read_bytes()
        broken_data = b"this is not a zip package"
        route_data = make_zip(self.temp / "route.zip", {"Assets/QA/Route/route.bin": b"route"}).read_bytes()
        dep = package_entry(1, "assetpack", dep_data, name="Asset Pack")
        broken = package_entry(2, "broken", broken_data, name="Broken")
        route = package_entry(3, "route", route_data, name="Route")
        self.stub.mods = [dep, broken, route]
        self.stub.packages.update({1: dep_data, 2: broken_data, 3: route_data})
        self.stub.plans[3] = {
            "ok": True, "installable": True, "mods": [dep, broken, route], "missing": [], "cycle": [],
        }
        code, payload, text = self.raw("POST", "/api/hub/install", {"id": 3})
        self.assertEqual(code, 200, text)
        self.assertTrue(payload["ok"])
        statuses = [m["status"] for m in payload["result"]["mods"]]
        self.assertEqual(statuses, ["installed", "failed", "pending"])
        self.assertEqual(payload["result"]["installed"], 1)
        self.assertEqual([m["name"] for m in self.store.list_mods()], ["Asset Pack"])
        self.assertTrue((self.game / "Assets/QA/Dep/dep.bin").is_file())
        self.assertFalse((self.game / "Assets/QA/Route/route.bin").exists())

    def test_single_flight_returns_409(self):
        self.configure_hub()
        dep_data = make_zip(self.temp / "dep.zip", {"Assets/QA/Dep/dep.bin": b"dep"}).read_bytes()
        route_data = make_zip(self.temp / "route.zip", {"Assets/QA/Route/route.bin": b"route"}).read_bytes()
        self.build_plan(dep_data, route_data)
        self.stub.download_gate = threading.Event()
        self.stub.download_started = threading.Event()
        results: list[tuple] = []

        def worker():
            results.append(self.raw("POST", "/api/hub/install", {"id": 2}))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        self.assertTrue(self.stub.download_started.wait(5))
        code, payload, _text = self.raw("POST", "/api/hub/install", {"id": 2})
        self.assertEqual(code, 409)
        self.assertIn("already running", payload["error"])
        self.stub.download_gate.set()
        thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0][0], 200, results[0][2])

    def test_overrides_are_validated(self):
        self.configure_hub()
        self.request("POST", "/api/hub/install", {"id": 2, "overrides": {"asset_root": "Assets/x"}},
                     status=400)
        self.request("POST", "/api/hub/install", {"id": 2, "overrides": {"key_id": 0}}, status=400)
        self.request("POST", "/api/hub/install", {"id": 2, "overrides": {"key_id": "3"}}, status=400)
        self.request("POST", "/api/hub/install", {"id": 0}, status=400)


class VersionTests(LocalApiCase):
    def test_version_is_0_8_0(self):
        self.assertEqual(APP_VERSION, "0.8.0")
        self.assertEqual(tscmod.__version__, "0.8.0")
        health = self.request("GET", "/api/health")
        self.assertEqual(health["version"], "0.8.0")


if __name__ == "__main__":
    unittest.main()
