"""Sprint 6 independent QA tests.

These tests are deliberately written against the public behaviour rather than
the implementation helpers: localisation parsing, the standalone hub over real
HTTP, the local manager's hub proxies/install orchestration and stored-key
preview redaction. Everything uses disposable temp directories, ephemeral
loopback ports and synthetic ZIP/package bytes; no real packages, keys, game
files or network beyond loopback are involved.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import logging
import os
import re
import socket
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import hub
import tscmod
from hub import HUB_VERSION
from hub.server import ConfigError, create_server
from tscmod import hub as hub_mod
from tscmod import localisation
from tscmod.server import APP_VERSION, serve
from tscmod.store import Store

REPO_ROOT = Path(__file__).resolve().parents[1]
HUB_TOKEN = "sprint6-qa-hub-token-0123456789abcdef"
WRONG_TOKEN = "sprint6-qa-wrong-token-fedcba9876543210"
KEY_SECRET = "SPRINT6-QA-STORED-KEY-9c1d4e77"
ONE_OFF = "SPRINT6-QA-ONE-OFF-5a2b8c31"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blob(label: str, size: int = 2048) -> bytes:
    seed = hashlib.sha256(label.encode("utf-8")).digest()
    prefix = b"PK\x03\x04"
    body = (seed * ((size // len(seed)) + 1))[: max(0, size - len(prefix))]
    return (prefix + body)[:size]


def write_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return path


class LocalisationQATests(unittest.TestCase):
    """Parser examples, fallback precedence and false-positive versions."""

    def test_required_name_version_examples(self):
        cases = [
            ("[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht",
             "Apeldoorn -> Amersfoort -> Utrecht", "2.0",
             ["Apeldoorn", "Amersfoort", "Utrecht"]),
            ("'t Hart van Nederland V2.0", "'t Hart van Nederland", "2.0",
             ["'t Hart van Nederland"]),
            ("[v1.2.3] Foo", "Foo", "1.2.3", ["Foo"]),
            ("Foo", "Foo", "", ["Foo"]),
            ("V2.0", "", "2.0", []),
            ("Village Line", "Village Line", "", ["Village Line"]),
        ]
        for text, name, version, segments in cases:
            with self.subTest(text=text):
                parsed = localisation.parse_display_string(text)
                self.assertEqual(parsed["name"], name)
                self.assertEqual(parsed["version"], version)
                self.assertEqual(parsed["segments"], segments)
                self.assertIn("raw", parsed)
                self.assertIn("english", parsed)

    def test_additional_bracket_and_trailing_forms(self):
        cases = [
            ("[V 2.0] Foo", "Foo", "2.0"),
            ("[Version 2.0] Foo", "Foo", "2.0"),
            ("[2.0] Foo", "Foo", "2.0"),
            ("Route Name Version 2.0", "Route Name", "2.0"),
            ("Route Name v2.0", "Route Name", "2.0"),
        ]
        for text, name, version in cases:
            with self.subTest(text=text):
                parsed = localisation.parse_display_string(text)
                self.assertEqual((parsed["name"], parsed["version"]),
                                 (name, version))

    def test_english_fallback_precedence(self):
        parsed = localisation.parse_fragment({
            "de": "Deutsch V9.0",
            "en-US": "Yankee V3.0",
            "en": "English V2.0",
            "english": "Spelled English V1.0",
        })
        self.assertEqual(parsed["language_used"], "en")
        self.assertFalse(parsed["fallback_used"])
        self.assertEqual(parsed["name"], "English")
        self.assertEqual(parsed["version"], "2.0")

        regional = localisation.parse_fragment([
            {"language": "de", "text": "Deutsch"},
            {"language": "EN-au", "text": "Aussie V4.0"},
            {"language": "en-gb", "text": "British V5.0"},
        ])
        self.assertEqual(regional["language_used"], "EN-au")
        self.assertFalse(regional["fallback_used"])
        self.assertEqual(regional["name"], "Aussie")

        spelled = localisation.parse_fragment({"english": "Plain English"})
        self.assertEqual(spelled["language_used"], "english")
        self.assertFalse(spelled["fallback_used"])
        self.assertEqual(spelled["name"], "Plain English")

        german_only = localisation.parse_fragment({"de": "Nur Deutsch V1.0"})
        self.assertEqual(german_only["language_used"], "de")
        self.assertTrue(german_only["fallback_used"])
        self.assertEqual(german_only["name"], "Nur Deutsch")

    def test_whitespace_only_languages_are_ignored(self):
        parsed = localisation.parse_fragment({"en": "   \t", "de": "Deutsch"})
        self.assertEqual(parsed["language_used"], "de")
        self.assertTrue(parsed["fallback_used"])

        empty = localisation.parse_fragment({"en": " ", "nl": "\n"})
        self.assertEqual(empty["name"], "")
        self.assertEqual(empty["english"], "")
        self.assertFalse(empty["fallback_used"])

    def test_false_positive_versions_are_not_invented(self):
        cases = [
            "Village",
            "Village Line",
            "V2 Route",
            "Route V2X",
            "Route 2024",
            "Route 2.0",
            "Version One",
        ]
        for text in cases:
            with self.subTest(text=text):
                parsed = localisation.parse_display_string(text)
                self.assertEqual(parsed["version"], "", parsed)
                self.assertEqual(parsed["name"], text)

        first = localisation.parse_display_string("[V2.0] -> Alpha -> Beta")
        again = localisation.parse_display_string(first["name"])
        self.assertEqual(again["version"], "")
        self.assertEqual(again["name"], "Alpha -> Beta")

    def test_block_input_comments_quotes_and_malformed_lines(self):
        block = """
        cUserLocalisedString
        {
            // Dutch first
            nl = "Apeldoorn -> Amersfoort -> Utrecht"
            # English wins
            en = "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"
            this line is malformed
            de = Dorf
        }
        """
        parsed = localisation.parse_fragment(block)
        self.assertEqual(parsed["language_used"], "en")
        self.assertFalse(parsed["fallback_used"])
        self.assertEqual(parsed["name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(parsed["version"], "2.0")

        without_header = 'en = "Only English"\nfoo = "not a language tag"\n'
        parsed = localisation.parse_fragment(without_header)
        self.assertEqual(parsed["name"], "Only English")

    def test_unicode_normalisation_and_whitespace_collapse(self):
        parsed = localisation.parse_fragment({"en": "  Cafe\u0301   Route   V1.0  "})
        self.assertEqual(parsed["name"], "Caf\u00e9 Route")
        self.assertEqual(parsed["version"], "1.0")
        self.assertEqual(parsed["english"], "Caf\u00e9 Route V1.0")
        self.assertNotIn("  ", parsed["name"])

    def test_arbitrary_input_never_raises(self):
        for source in (None, 0, 3.5, True, object(), b"", b"\xff",
                       [], {}, [None, 1], {"en": 3}, {"en": None}):
            with self.subTest(source=repr(source)):
                parsed = localisation.parse_fragment(source)
                self.assertIsInstance(parsed, dict)
                self.assertIn("name", parsed)
                self.assertIn("version", parsed)


class HubServerQATests(unittest.TestCase):
    """Real standalone hub over HTTP: auth, storage, plans and persistence."""

    max_upload_mb = 1

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tsc-s6-hub-qa-")
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / "hub-data"
        self.server = create_server(
            host="127.0.0.1", port=0, data_dir=str(self.data_dir),
            token=HUB_TOKEN, max_upload_mb=self.max_upload_mb,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self._stop, self.server, self.thread)

    @staticmethod
    def _stop(server, thread):
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    def request(self, method, path, body=None, *, headers=None, token=HUB_TOKEN):
        merged = dict(headers or {})
        if token is not None:
            merged["Authorization"] = "Bearer " + token
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            merged.setdefault("Content-Type", "application/json")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=body, headers=merged)
            response = connection.getresponse()
            raw = response.read()
            return response.status, dict(response.getheaders()), raw
        finally:
            connection.close()

    def json_request(self, method, path, body=None, *, headers=None,
                     token=HUB_TOKEN, status=200):
        code, response_headers, raw = self.request(
            method, path, body, headers=headers, token=token
        )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.fail(f"Expected JSON, got status {code}: {raw[:200]!r}")
        self.assertEqual(code, status, (payload, raw[:500]))
        return payload, response_headers

    def create_mod(self, name, data, *, filename=None, deps=(), localised=None,
                   expect=201, **extra):
        payload = {
            "filename": filename or f"{re.sub(r'[^A-Za-z0-9]+', '-', name).strip('-')}.zip",
            "size": len(data),
            "sha256": sha256(data),
            "name": name,
            "version": "1.0",
            "dependencies": list(deps),
        }
        if localised is not None:
            payload["localised"] = localised
        payload.update(extra)
        created, _ = self.json_request("POST", "/api/mods", payload, status=expect)
        return created

    def upload(self, mod_id, data, *, status=200):
        payload, headers = self.json_request(
            "PUT", f"/api/mods/{mod_id}/package", body=data,
            headers={"Content-Type": "application/octet-stream"}, status=status,
        )
        return payload, headers

    def reserve_and_upload(self, name, data, *, deps=(), localised=None):
        created = self.create_mod(name, data, deps=deps, localised=localised)
        self.upload(created["id"], data)
        return created

    def test_healthz_is_public_and_api_requires_the_bearer_token(self):
        code, headers, raw = self.request("GET", "/healthz", token=None)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw), {"ok": True})
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

        for token in (None, WRONG_TOKEN):
            code, headers, raw = self.request("GET", "/api/health", token=token)
            self.assertEqual(code, 401)
            text = raw.decode("utf-8", "replace")
            self.assertNotIn(HUB_TOKEN, text)
            self.assertNotIn(WRONG_TOKEN, text)
            self.assertIn("WWW-Authenticate", headers)
            self.assertNotIn("Access-Control-Allow-Origin", headers)

        # A token in the query string never substitutes for the header.
        code, _, raw = self.request(
            "GET", f"/api/health?token={HUB_TOKEN}", token=None
        )
        self.assertEqual(code, 401)
        self.assertNotIn(HUB_TOKEN, raw.decode("utf-8", "replace"))

    def test_token_is_absent_from_logs_errors_and_bodies(self):
        logger = logging.getLogger("tscmod.hub")
        previous_level = logger.level
        logger.setLevel(logging.INFO)
        messages: list[str] = []

        class Capture(logging.Handler):
            def emit(self, record):
                messages.append(record.getMessage())

        handler = Capture()
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, previous_level)

        self.request("GET", f"/api/health?token={HUB_TOKEN}")
        self.request("GET", f"/api/health?token={HUB_TOKEN}", token=None)
        self.request("GET", f"/api/mods?token={WRONG_TOKEN}", token=WRONG_TOKEN)
        body = self.reserve_and_upload("Log Safe", blob("log-safe"))
        self.json_request("GET", f"/api/mods/{body['id']}", token=WRONG_TOKEN, status=401)

        joined = "\n".join(messages)
        self.assertNotIn(HUB_TOKEN, joined)
        self.assertNotIn(WRONG_TOKEN, joined)
        self.assertNotIn(str(self.data_dir), joined)
        for path in ("/api/health", "/api/mods"):
            self.assertIn(path, joined)

    def test_create_upload_list_download_and_duplicate(self):
        data = blob("lifecycle")
        created = self.create_mod(
            "Lifecycle Route", data, filename="Lifecycle Route.zip",
            deps=["missing-dep"],
            localised="[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht",
        )
        self.assertTrue(created["upload_url"].endswith("/package"))

        detail, _ = self.json_request("GET", f"/api/mods/{created['id']}")
        self.assertEqual(detail["name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(detail["version"], "2.0")
        self.assertEqual(detail["localised_raw"],
                         "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(detail["state"], "reserved")
        self.assertEqual(detail["dependencies"],
                         [{"slug": "missing-dep", "name": "", "missing": True}])

        # Reserved records cannot be downloaded yet.
        code, _, _ = self.request("GET", f"/api/mods/{created['id']}/package")
        self.assertEqual(code, 404)

        uploaded, upload_headers = self.upload(created["id"], data)
        self.assertEqual(uploaded["mod"]["state"], "ready")
        self.assertEqual(upload_headers.get("X-Content-Type-Options"), "nosniff")

        code, headers, raw = self.request("GET", f"/api/mods/{created['id']}/package")
        self.assertEqual(code, 200)
        self.assertEqual(raw, data)
        self.assertEqual(headers.get("X-Content-SHA256"), sha256(data))
        self.assertEqual(headers.get("Content-Length"), str(len(data)))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertNotIn(str(self.data_dir), "".join(
            f"{key}: {value}\n" for key, value in headers.items()
        ))
        self.assertNotIn(str(self.data_dir), raw.decode("latin-1"))

        mods, _ = self.json_request("GET", "/api/mods")
        self.assertEqual(len(mods["mods"]), 1)
        self.assertEqual(mods["mods"][0]["id"], created["id"])
        self.assertNotIn("localised_raw", mods["mods"][0])

        duplicate = self.create_mod(
            "Lifecycle Copy", data, filename="Lifecycle Copy.zip", expect=409
        )
        self.assertIn("error", duplicate)

        health, _ = self.json_request("GET", "/api/health")
        self.assertEqual(health["version"], "0.6.0")
        self.assertEqual((health["mods"], health["packages"]), (1, 1))
        self.assertNotIn(str(self.data_dir), json.dumps(health))

        stored = list((self.data_dir / "packages").rglob("*" + ".zip"))
        self.assertTrue(any(path.read_bytes() == data for path in stored))

    def test_upload_hash_mismatch_keeps_reservation_and_leaves_no_partial(self):
        data = blob("hash-check")
        created = self.create_mod("Hash Check", data)
        altered = bytearray(data)
        altered[-1] ^= 0xFF
        code, _, raw = self.request(
            "PUT", f"/api/mods/{created['id']}/package", body=bytes(altered),
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(code, 400, raw[:300])
        self.assertIn("SHA-256", raw.decode("utf-8", "replace"))

        detail, _ = self.json_request("GET", f"/api/mods/{created['id']}")
        self.assertEqual(detail["state"], "reserved")
        temp_dir = self.data_dir / "packages" / ".tmp"
        self.assertEqual(list(temp_dir.glob("*")), [])

        self.upload(created["id"], data)
        code, _, _ = self.request(
            "PUT", f"/api/mods/{created['id']}/package", body=data,
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(code, 409)

    def test_traversal_and_unsafe_filenames_are_rejected(self):
        unsafe = [
            "../escape.zip",
            "..\\escape.zip",
            "sub/dir.zip",
            "sub\\dir.zip",
            "C:\\temp\\escape.zip",
            "CON.zip",
            "package.txt",
            ".hidden.zip",
            "name..zip",
            "trailing.zip ",
        ]
        for index, filename in enumerate(unsafe):
            with self.subTest(filename=filename):
                data = blob(f"unsafe-{index}")
                payload = {
                    "filename": filename,
                    "size": len(data),
                    "sha256": sha256(data),
                    "name": f"Unsafe {index}",
                    "dependencies": [],
                }
                body, _ = self.json_request(
                    "POST", "/api/mods", payload, status=400
                )
                self.assertIn("error", body)

        # Authenticated traversal-like API paths and static paths stay 404.
        for path in (
            "/api/mods/../../hub.db/package",
            "/api/mods/..%2f..%2fhub.db/package",
            "/../hub.db",
            "/..%2fhub.db",
        ):
            with self.subTest(path=path):
                code, _, _ = self.request("GET", path)
                self.assertIn(code, (400, 404))

    def test_oversize_metadata_and_upload_are_refused(self):
        too_big = self.max_upload_mb * 1024 * 1024 + 1
        payload = {
            "filename": "TooBig.zip",
            "size": too_big,
            "sha256": "a" * 64,
            "name": "Too Big",
        }
        body, _ = self.json_request("POST", "/api/mods", payload, status=413)
        self.assertIn("error", body)

        exact = blob("max-size", self.max_upload_mb * 1024 * 1024)
        created = self.create_mod("Max Size", exact)
        code, _, raw = self.request(
            "PUT", f"/api/mods/{created['id']}/package", body=exact + b"x",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(code, 413, raw[:300])

    def test_plan_dependency_first_deduplicated_missing_and_cycle(self):
        asset = blob("asset")
        base = blob("base")
        route = blob("route")
        asset_mod = self.reserve_and_upload("Asset Pack", asset)
        base_mod = self.reserve_and_upload(
            "Base Pack", base, deps=[asset_mod["slug"]]
        )
        route_mod = self.reserve_and_upload(
            "Route Pack", route, deps=[base_mod["slug"], asset_mod["slug"]]
        )

        plan, _ = self.json_request("GET", f"/api/mods/{route_mod['id']}/plan")
        self.assertTrue(plan["installable"])
        self.assertEqual(plan["missing"], [])
        self.assertEqual(plan["cycle"], [])
        self.assertEqual([item["slug"] for item in plan["mods"]],
                         [asset_mod["slug"], base_mod["slug"], route_mod["slug"]])
        self.assertEqual(plan["mods"][-1]["id"], route_mod["id"])

        missing = self.reserve_and_upload(
            "Missing Route", blob("missing-route"), deps=["ghost-mod"]
        )
        missing_plan, _ = self.json_request("GET", f"/api/mods/{missing['id']}/plan")
        self.assertFalse(missing_plan["installable"])
        self.assertEqual([item["slug"] for item in missing_plan["missing"]],
                         ["ghost-mod"])

        # A cycle needs both edges; create the first record with a dependency
        # on the slug the second record will get.
        first = self.create_mod(
            "Ring First", blob("ring-first"), deps=["ring-second"], expect=201
        )
        second = self.create_mod(
            "Ring Second", blob("ring-second"), deps=[first["slug"]], expect=201
        )
        self.assertEqual(second["slug"], "ring-second")
        ring_plan, _ = self.json_request("GET", f"/api/mods/{first['id']}/plan")
        self.assertFalse(ring_plan["installable"])
        self.assertEqual(set(ring_plan["cycle"]),
                         {"ring-first", "ring-second"})

        self_dep = self.create_mod(
            "Self Ref", blob("self-ref"), deps=["self-ref"], expect=400
        )
        self.assertIn("error", self_dep)

    def test_reserved_plan_is_not_installable_until_packages_exist(self):
        dep_data = blob("qa-pending-dep")
        route_data = blob("qa-pending-route")
        dep = self.create_mod("QA Pending Dep", dep_data)
        route = self.create_mod("QA Pending Route", route_data, deps=[dep["slug"]])
        self.upload(route["id"], route_data)

        plan, _ = self.json_request("GET", f"/api/mods/{route['id']}/plan")
        self.assertFalse(plan["installable"])
        self.assertEqual(plan["missing"], [])
        self.assertEqual(plan["cycle"], [])
        self.assertEqual(
            plan["not_ready"],
            [{"id": dep["id"], "slug": dep["slug"],
              "name": "QA Pending Dep", "state": "reserved"}],
        )

        solo_data = blob("qa-reserved-solo")
        solo = self.create_mod("QA Reserved Solo", solo_data)
        solo_plan, _ = self.json_request("GET", f"/api/mods/{solo['id']}/plan")
        self.assertFalse(solo_plan["installable"])
        self.assertEqual([item["slug"] for item in solo_plan["not_ready"]],
                         [solo["slug"]])

        self.upload(dep["id"], dep_data)
        ready_plan, _ = self.json_request("GET", f"/api/mods/{route['id']}/plan")
        self.assertTrue(ready_plan["installable"])
        self.assertEqual(ready_plan["not_ready"], [])

    def test_placeholder_env_example_token_is_refused(self):
        example = (REPO_ROOT / "hub" / ".env.example").read_text(encoding="utf-8")
        placeholder = next(
            line.split("=", 1)[1].strip()
            for line in example.splitlines()
            if line.startswith("TSCMM_HUB_TOKEN=")
        )
        self.assertTrue(placeholder.lower().startswith("replace-with"))
        with tempfile.TemporaryDirectory(prefix="tsc-s6-token-qa-") as tmp:
            with self.assertRaises(ConfigError) as ctx:
                create_server(host="127.0.0.1", port=0, data_dir=tmp, token=placeholder)
            self.assertIn("placeholder", str(ctx.exception).lower())
            self.assertNotIn(placeholder, str(ctx.exception))

    def test_auth_error_with_unread_body_marks_the_connection_closed(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request(
                "POST", "/api/mods",
                body=json.dumps({"filename": "qa.zip"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            raw = response.read()
            self.assertEqual(response.status, 401)
            self.assertEqual(response.getheader("Connection"), "close")
            self.assertNotIn(HUB_TOKEN, raw.decode("utf-8", "replace"))
        finally:
            connection.close()

        # A fresh connection is unaffected; the rejected body was not parsed as
        # a request line on a reused HTTP/1.1 connection.
        code, _, raw = self.request("GET", "/healthz", token=None)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw), {"ok": True})

    def test_persistence_across_restart_and_manager_db_untouched(self):
        manager_dir = Path(self.tmp.name) / "manager-data"
        manager = Store(manager_dir / "modmanager.sqlite3")
        manager.set_setting("railworks_root", str(Path(self.tmp.name) / "RailWorks"))
        manager.set_setting("unrelated", "keep-me")
        manager.close()
        before = {
            path.name: path.read_bytes()
            for path in manager_dir.iterdir()
            if path.is_file()
        }

        data = blob("persist")
        created = self.reserve_and_upload(
            "Persistent Route", data, localised="Persistent Route V3.0"
        )
        self.assertEqual(created["slug"], "persistent-route")

        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

        after = {
            path.name: path.read_bytes()
            for path in manager_dir.iterdir()
            if path.is_file()
        }
        self.assertEqual(after, before)

        # WAL is enabled and the schema survives reopening.
        connection = sqlite3.connect(str(self.data_dir / "hub.db"))
        try:
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            columns = {row[1] for row in connection.execute("PRAGMA table_info(mods)")}
        finally:
            connection.close()
        self.assertEqual(mode.lower(), "wal")
        for column in ("slug", "parsed_name", "parsed_version", "localised_raw",
                       "dependencies_json", "state", "sha256", "package_rel"):
            self.assertIn(column, columns)

        restarted = create_server(
            host="127.0.0.1", port=0, data_dir=str(self.data_dir),
            token=HUB_TOKEN, max_upload_mb=self.max_upload_mb,
        )
        self.port = restarted.server_address[1]
        thread = threading.Thread(
            target=restarted.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        self.addCleanup(self._stop, restarted, thread)

        listed, _ = self.json_request("GET", "/api/mods")
        self.assertEqual(len(listed["mods"]), 1)
        self.assertEqual(listed["mods"][0]["name"], "Persistent Route")
        self.assertEqual(listed["mods"][0]["version"], "3.0")
        code, headers, raw = self.request(
            "GET", f"/api/mods/{created['id']}/package"
        )
        self.assertEqual(code, 200)
        self.assertEqual(raw, data)
        self.assertEqual(headers.get("X-Content-SHA256"), sha256(data))


class LocalApiQACase(unittest.TestCase):
    """Shared harness for the local manager server plus a real hub server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tsc-s6-client-qa-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.game = self.root / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.root / "manager-data")})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.root / "manager-data" / "modmanager.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")

        self.manager = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        manager_thread = threading.Thread(
            target=self.manager.serve_forever, daemon=True
        )
        manager_thread.start()
        self.addCleanup(self._stop, self.manager, manager_thread)
        self.manager_port = self.manager.server_port

        self.hub = create_server(
            host="127.0.0.1", port=0, data_dir=str(self.root / "hub-data"),
            token=HUB_TOKEN, max_upload_mb=8,
        )
        hub_thread = threading.Thread(
            target=self.hub.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        hub_thread.start()
        self.addCleanup(self._stop, self.hub, hub_thread)
        self.hub_port = self.hub.server_address[1]
        self.hub_url = f"http://127.0.0.1:{self.hub_port}"

    @staticmethod
    def _stop(server, thread):
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    def local_raw(self, method, path, body=None, *, headers=None, timeout=30):
        merged = {"X-TSC-Local": "1"}
        merged.update(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            merged.setdefault("Content-Type", "application/json")
        elif method in ("POST", "PUT") and body is None:
            body = b"{}"
            merged.setdefault("Content-Type", "application/json")
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.manager_port, timeout=timeout
        )
        try:
            connection.request(method, path, body=body, headers=merged)
            response = connection.getresponse()
            raw = response.read()
            return response.status, raw
        finally:
            connection.close()

    def local(self, method, path, body=None, *, status=200, headers=None):
        code, raw = self.local_raw(method, path, body, headers=headers)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.fail(f"Expected JSON from {path}, status {code}: {raw[:300]!r}")
        self.assertEqual(code, status, (payload, raw[:500]))
        return payload

    def local_quiet(self, method, path, body=None, *, status=200):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code, raw = self.local_raw(method, path, body)
        self.assertEqual(code, status, raw[:500])
        payload = json.loads(raw.decode("utf-8"))
        return payload, out.getvalue() + raw.decode("utf-8", "replace")

    def configure_hub(self, *, token=HUB_TOKEN, url=None):
        data = self.local("POST", "/api/settings", {
            "hub_url": url or self.hub_url,
            "hub_token": token,
        })
        return data

    def hub_json(self, method, path, body=None, *, token=HUB_TOKEN, status=200):
        headers = {"Authorization": "Bearer " + token}
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.hub_port, timeout=30
        )
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
        finally:
            connection.close()
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        self.assertEqual(response.status, status, (payload, raw[:500]))
        return payload

    def upload_local(self, path: Path, *, extra=None, status=200):
        body = {"path": str(path)}
        body.update(extra or {})
        return self.local("POST", "/api/hub/upload", body, status=status)


class HubProxyAndUploadQATests(LocalApiQACase):
    def test_hub_settings_are_redacted_and_clearable(self):
        data = self.configure_hub()
        settings = data["config"]["settings"]
        self.assertEqual(settings["hub_url"], self.hub_url)
        self.assertIs(settings["hub_token_set"], True)
        self.assertNotIn("hub_token", settings)
        self.assertNotIn(HUB_TOKEN, json.dumps(data))

        state = self.local("GET", "/api/state")
        self.assertEqual(state["config"]["settings"]["hub_token_set"], True)
        self.assertNotIn(HUB_TOKEN, json.dumps(state))
        settings_body = self.local("GET", "/api/settings")
        self.assertNotIn(HUB_TOKEN, json.dumps(settings_body))
        self.assertNotIn(HUB_TOKEN, json.dumps(self.local("GET", "/api/activity")))

        kept = self.local("POST", "/api/settings", {"hub_token": ""})
        self.assertIs(kept["config"]["settings"]["hub_token_set"], True)
        cleared = self.local("POST", "/api/settings", {"hub_token_clear": True})
        self.assertIs(cleared["config"]["settings"]["hub_token_set"], False)

    def test_test_connection_and_proxy_errors_are_plain_and_token_free(self):
        self.configure_hub().get("ok")
        health = self.local("POST", "/api/hub/test")
        self.assertIs(health["ok"], True)
        self.assertEqual(health["version"], "0.6.0")

        self.local("POST", "/api/settings", {"hub_token": WRONG_TOKEN})
        body, output = self.local_quiet("POST", "/api/hub/test", status=401)
        self.assertIn("401", json.dumps(body))
        self.assertNotIn(WRONG_TOKEN, output)
        body, output = self.local_quiet("GET", "/api/hub/mods", status=502)
        self.assertNotIn(WRONG_TOKEN, output)

        # Find a port with nothing listening and point the manager at it.
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
        probe.close()
        self.configure_hub(url=f"http://127.0.0.1:{dead_port}")
        body, output = self.local_quiet("POST", "/api/hub/test", status=502)
        self.assertNotIn(HUB_TOKEN, output)
        body, output = self.local_quiet("GET", "/api/hub/mods", status=502)
        self.assertNotIn(HUB_TOKEN, output)

    def test_upload_retries_an_existing_reserved_reservation(self):
        self.configure_hub()
        package = write_zip(
            self.root / "Uploads" / "Retry Reservation.zip",
            {"Assets/QA/Retry/a.bin": b"retry reservation"},
        )
        data = package.read_bytes()
        reserved = self.hub_json("POST", "/api/mods", {
            "filename": package.name,
            "size": len(data),
            "sha256": sha256(data),
            "name": "Retry Reservation",
            "version": "1.0",
            "dependencies": [],
        }, status=201)
        detail = self.hub_json("GET", f"/api/mods/{reserved['id']}")
        self.assertEqual(detail["state"], "reserved")

        response = self.upload_local(package)
        self.assertEqual(response["mod"]["id"], reserved["id"])
        self.assertEqual(response["mod"]["state"], "ready")
        remote = self.local("GET", "/api/hub/mods")["mods"]
        self.assertEqual([item["id"] for item in remote], [reserved["id"]])
        self.assertEqual(remote[0]["state"], "ready")

    def test_upload_parses_localisation_and_lists_remote_mod(self):
        self.configure_hub()
        package = write_zip(
            self.root / "Uploads" / "Localised Route.zip",
            {"Assets/QA/Localised/route.bin": b"localised route"},
        )
        response = self.upload_local(package, extra={
            "name": "Ignored explicit name",
            "version": "9.9",
            "provider": "QA",
            "category": "freeware",
            "localised": "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht",
        })
        mod = response["mod"]
        self.assertEqual(mod["name"], "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(mod["version"], "2.0")
        self.assertEqual(mod["state"], "ready")
        self.assertEqual(mod["sha256"], sha256(package.read_bytes()))

        remote = self.local("GET", "/api/hub/mods")
        self.assertEqual([item["id"] for item in remote["mods"]], [mod["id"]])
        self.assertEqual(remote["mods"][0]["name"],
                         "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertNotIn(HUB_TOKEN, json.dumps(remote))
        self.assertEqual(self.store.list_mods(), [])

        activity = self.local("GET", "/api/activity")
        text = json.dumps(activity)
        self.assertIn(package.name, text)
        self.assertNotIn(HUB_TOKEN, text)

        # The proxied plan and detail endpoints expose no token or package bytes.
        plan = self.local("GET", f"/api/hub/mods/{mod['id']}/plan")
        self.assertEqual([item["id"] for item in plan["mods"]], [mod["id"]])
        detail = self.local("GET", f"/api/hub/mods/{mod['id']}")
        self.assertEqual(detail["mod"]["id"], mod["id"])
        self.assertNotIn(HUB_TOKEN, json.dumps(detail))

    def test_upload_rejects_duplicate_bad_extension_missing_and_symlink(self):
        self.configure_hub()
        package = write_zip(
            self.root / "Uploads" / "Duplicate.zip",
            {"Assets/QA/Duplicate/a.bin": b"duplicate"},
        )
        first = self.upload_local(package)
        duplicate, output = self.local_quiet(
            "POST", "/api/hub/upload", {"path": str(package)}, status=409
        )
        self.assertIn("error", duplicate)
        self.assertNotIn(HUB_TOKEN, output)

        text_file = self.root / "Uploads" / "not-a-package.txt"
        text_file.write_text("not a package", encoding="utf-8")
        bad, _ = self.local_quiet(
            "POST", "/api/hub/upload", {"path": str(text_file)}, status=400
        )
        self.assertIn("Unsupported package type", bad["error"])

        missing, _ = self.local_quiet(
            "POST", "/api/hub/upload",
            {"path": str(self.root / "Uploads" / "absent.zip")}, status=400
        )
        self.assertIn("not found", missing["error"].lower())

        link = self.root / "Uploads" / "link.zip"
        link.symlink_to(package)
        symlink, _ = self.local_quiet(
            "POST", "/api/hub/upload", {"path": str(link)}, status=400
        )
        self.assertIn("not a link", symlink["error"])

        # Invalid dependency metadata is rejected before any hub write.
        second = write_zip(
            self.root / "Uploads" / "Second.zip",
            {"Assets/QA/Second/a.bin": b"second"},
        )
        invalid, _ = self.local_quiet(
            "POST", "/api/hub/upload",
            {"path": str(second), "dependencies": "asset-pack"}, status=400
        )
        self.assertIn("dependencies", invalid["error"])
        self.assertEqual(len(self.local("GET", "/api/hub/mods")["mods"]), 1)

    def test_localisation_parse_endpoint(self):
        parsed = self.local("POST", "/api/localisation/parse", {
            "text": "'t Hart van Nederland V2.0",
        })
        self.assertEqual(parsed["name"], "'t Hart van Nederland")
        self.assertEqual(parsed["version"], "2.0")
        self.assertFalse(parsed["fallback_used"])

        fallback = self.local("POST", "/api/localisation/parse", {
            "fragments": {"de": "Nur Deutsch", "en": "   "},
        })
        self.assertEqual(fallback["name"], "Nur Deutsch")
        self.assertTrue(fallback["fallback_used"])
        self.assertEqual(fallback["language_used"], "de")


class HubInstallQATests(LocalApiQACase):
    def upload_pair(self):
        dep = write_zip(
            self.root / "Install" / "AssetPack.zip",
            {"Assets/QA/AssetPack/marker.bin": b"asset pack"},
        )
        route = write_zip(
            self.root / "Install" / "Route.zip",
            {"Assets/QA/Route/marker.bin": b"route"},
        )
        dep_mod = self.upload_local(dep, extra={
            "localised": "[V1.0] Asset Pack",
        })["mod"]
        route_mod = self.upload_local(route, extra={
            "dependencies": [dep_mod["slug"]],
            "localised": "[V2.0] Route",
        })["mod"]
        return dep, route, dep_mod, route_mod

    def test_install_order_and_skip_by_sha_on_rerun(self):
        self.configure_hub()
        dep, route, dep_mod, route_mod = self.upload_pair()

        plan = self.local("GET", f"/api/hub/mods/{route_mod['id']}/plan")
        self.assertEqual([item["slug"] for item in plan["mods"]],
                         [dep_mod["slug"], route_mod["slug"]])
        self.assertFalse(plan["mods"][0]["installed"])
        self.assertFalse(plan["mods"][1]["installed"])

        result = self.local("POST", "/api/hub/install", {"id": route_mod["id"]})["result"]
        self.assertEqual([item["status"] for item in result["mods"]],
                         ["installed", "installed"])
        self.assertEqual((result["installed"], result["skipped"], result["failed"]),
                         (2, 0, 0))
        self.assertEqual([item["slug"] for item in result["mods"]],
                         [dep_mod["slug"], route_mod["slug"]])
        self.assertTrue((self.game / "Assets/QA/AssetPack/marker.bin").is_file())
        self.assertTrue((self.game / "Assets/QA/Route/marker.bin").is_file())

        local_mods = {mod["name"]: mod for mod in self.store.list_mods()}
        self.assertEqual(set(local_mods), {"Asset Pack", "Route"})
        self.assertEqual(local_mods["Asset Pack"]["source_sha256"],
                         sha256(dep.read_bytes()))
        self.assertEqual(local_mods["Route"]["source_sha256"],
                         sha256(route.read_bytes()))

        second = self.local("POST", "/api/hub/install", {"id": route_mod["id"]})["result"]
        self.assertEqual([item["status"] for item in second["mods"]],
                         ["skipped", "skipped"])
        self.assertEqual((second["installed"], second["skipped"], second["failed"]),
                         (0, 2, 0))
        self.assertEqual(len(self.store.list_mods()), 2)

    def test_install_stops_at_first_failure_and_keeps_earlier_install(self):
        self.configure_hub()
        good = write_zip(
            self.root / "Install" / "GoodPack.zip",
            {"Assets/QA/GoodPack/marker.bin": b"good pack"},
        )
        broken = self.root / "Install" / "BrokenPack.zip"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_bytes(b"this is not a zip archive")
        selected = write_zip(
            self.root / "Install" / "StopRoute.zip",
            {"Assets/QA/StopRoute/marker.bin": b"stop route"},
        )
        good_mod = self.upload_local(good, extra={
            "localised": "[V1.0] Good Pack",
        })["mod"]
        broken_mod = self.upload_local(broken, extra={
            "localised": "[V1.0] Broken Pack",
        })["mod"]
        route_mod = self.upload_local(selected, extra={
            "dependencies": [good_mod["slug"], broken_mod["slug"]],
            "localised": "[V3.0] Stop Route",
        })["mod"]

        created: list[str] = []
        real_mkdtemp = tempfile.mkdtemp

        def tracking_mkdtemp(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            created.append(path)
            return path

        with patch("tscmod.server.tempfile.mkdtemp", side_effect=tracking_mkdtemp):
            response = self.local("POST", "/api/hub/install", {"id": route_mod["id"]})

        result = response["result"]
        self.assertEqual([item["status"] for item in result["mods"]],
                         ["installed", "failed", "pending"])
        self.assertEqual((result["installed"], result["failed"]), (1, 1))
        self.assertIn("Broken Pack", response.get("message", ""))
        self.assertEqual([mod["name"] for mod in self.store.list_mods()],
                         ["Good Pack"])
        self.assertTrue((self.game / "Assets/QA/GoodPack/marker.bin").is_file())
        self.assertFalse((self.game / "Assets/QA/StopRoute/marker.bin").exists())
        self.assertTrue(created)
        self.assertFalse(any(Path(path).exists() for path in created))

    def test_install_rejects_missing_dependencies_before_download(self):
        self.configure_hub()
        package = write_zip(
            self.root / "Install" / "MissingRoute.zip",
            {"Assets/QA/MissingRoute/marker.bin": b"missing"},
        )
        mod = self.upload_local(package, extra={
            "dependencies": ["ghost-dependency"],
            "localised": "[V1.0] Missing Route",
        })["mod"]
        response, output = self.local_quiet(
            "POST", "/api/hub/install", {"id": mod["id"]}, status=409
        )
        self.assertIn("ghost-dependency", response["error"])
        self.assertNotIn(HUB_TOKEN, output)
        self.assertEqual(self.store.list_mods(), [])
        self.assertFalse((self.game / "Assets/QA/MissingRoute/marker.bin").exists())


class StoredKeyPreviewQATests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tsc-s6-key-qa-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.game = self.root / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.root / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.root / "data" / "modmanager.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")
        self.key_id = self.store.add_key("Vendor route", KEY_SECRET, "Routes", "QA")
        self.server = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self._stop, self.server, thread)
        self.port = self.server.server_port

    @staticmethod
    def _stop(server, thread):
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    def request(self, method, path, body=None):
        headers = {"X-TSC-Local": "1"}
        if body is not None:
            body = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read().decode("utf-8", "replace")
        finally:
            connection.close()
        return response.status, raw

    def request_quiet(self, method, path, body=None):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            status, raw = self.request(method, path, body)
        payload = json.loads(raw) if raw else {}
        return status, payload, out.getvalue() + raw

    def test_key_id_preview_resolves_without_leaking_the_value(self):
        calls: list[dict] = []

        def fake_analyze(store, source, *, overrides=None):
            calls.append(dict(overrides or {}))
            return {
                "token": "k" * 32,
                "source_sha256": "1" * 64,
                "warnings": ["The supplied key/password was used only to read this package; it is not stored."],
                "detected": {},
                "files": [],
                "entries": [],
            }

        with patch("tscmod.server.analyze", fake_analyze):
            status, payload, output = self.request_quiet(
                "POST", "/api/install/preview",
                {"source": "synthetic-route.zip", "key_id": self.key_id},
            )
        self.assertEqual(status, 200, output[:500])
        self.assertEqual(payload["key_id"], self.key_id)
        self.assertEqual(calls[0]["password"], KEY_SECRET)
        self.assertNotIn(KEY_SECRET, output)
        self.assertNotIn(KEY_SECRET, json.dumps(self.store.recent_activity(200)))
        self.assertEqual(self.store.get_key(self.key_id)["value"], KEY_SECRET)

        keys, parsed_keys, keys_text = self.request_quiet("GET", "/api/keys")
        self.assertEqual(keys, 200)
        self.assertNotIn(KEY_SECRET, keys_text)
        self.assertTrue(parsed_keys["keys"])
        self.assertEqual([row["value"] for row in self.store.list_keys()], [KEY_SECRET])

    def test_key_source_validation_rejects_ambiguity_and_bad_ids(self):
        calls: list[dict] = []

        def fake_analyze(store, source, *, overrides=None):
            calls.append(dict(overrides or {}))
            return {"token": "k" * 32, "source_sha256": "2" * 64,
                    "warnings": [], "detected": {}, "files": [], "entries": []}

        cases = [
            {"source": "x.zip", "key_id": self.key_id, "password": ONE_OFF},
            {"source": "x.zip", "key_id": self.key_id + 1000},
            {"source": "x.zip", "key_id": "1"},
            {"source": "x.zip", "key_id": 1.0},
            {"source": "x.zip", "key_id": True},
            {"source": "x.zip", "key_id": 0},
            {"source": "x.zip", "key_id": -3},
            {"source": "x.zip", "key_id": [1]},
        ]
        with patch("tscmod.server.analyze", fake_analyze):
            for body in cases:
                with self.subTest(body=body):
                    status, payload, output = self.request_quiet(
                        "POST", "/api/install/preview", body
                    )
                    self.assertEqual(status, 400, output[:300])
                    self.assertNotIn(KEY_SECRET, output)
                    self.assertNotIn(ONE_OFF, output)
        self.assertEqual(calls, [])

        activity = json.dumps(self.store.recent_activity(200))
        self.assertNotIn(KEY_SECRET, activity)

    def test_one_off_password_and_commit_link_do_not_expose_values(self):
        source = write_zip(
            self.root / "KeyedRoute.zip",
            {"Assets/QA/Keyed/marker.bin": b"keyed route"},
        )
        preview, payload, roundtrip = self.request_quiet(
            "POST", "/api/install/preview",
            {"source": str(source), "password": ONE_OFF},
        )
        self.assertEqual(preview, 200)
        self.assertNotIn("key_id", payload)
        self.assertNotIn(ONE_OFF, roundtrip)

        commit, commit_payload, commit_roundtrip = self.request_quiet(
            "POST", "/api/install/commit",
            {"token": payload["plan"]["token"], "name": "One Off Route"},
        )
        self.assertEqual(commit, 200)
        mod = self.store.get_mod(commit_payload["result"]["mod_id"])
        self.assertIsNone(mod["key_id"])
        self.assertNotIn(ONE_OFF, json.dumps(mod))
        self.assertNotIn(ONE_OFF, json.dumps(self.store.recent_activity(200)))

        keyed = write_zip(
            self.root / "StoredKeyRoute.zip",
            {"Assets/QA/StoredKey/marker.bin": b"stored key route"},
        )
        preview2, payload2, preview2_text = self.request_quiet(
            "POST", "/api/install/preview",
            {"source": str(keyed), "key_id": self.key_id},
        )
        self.assertEqual(preview2, 200)
        self.assertEqual(payload2["key_id"], self.key_id)
        self.assertNotIn(KEY_SECRET, preview2_text)
        commit2, commit2_payload, output2 = self.request_quiet(
            "POST", "/api/install/commit",
            {"token": payload2["plan"]["token"], "key_id": self.key_id,
             "name": "Stored Key Route"},
        )
        self.assertEqual(commit2, 200)
        mod2 = self.store.get_mod(commit2_payload["result"]["mod_id"])
        self.assertEqual(mod2["key_id"], self.key_id)
        self.assertNotIn(KEY_SECRET, json.dumps(mod2))
        self.assertNotIn(KEY_SECRET, json.dumps(self.store.recent_activity(200)))
        self.assertEqual(self.store.get_key(self.key_id)["value"], KEY_SECRET)


class VersionQATests(unittest.TestCase):
    def test_all_version_surfaces_are_0_6_0(self):
        self.assertEqual(APP_VERSION, "0.6.0")
        self.assertEqual(tscmod.__version__, "0.6.0")
        self.assertEqual(HUB_VERSION, "0.6.0")
        self.assertEqual(hub.HUB_VERSION, "0.6.0")
        source = (REPO_ROOT / "tools" / "make_release.py").read_text(encoding="utf-8")
        self.assertRegex(source, r'(?m)^VERSION = "0\.6\.0"$')

    def test_local_and_hub_health_report_the_version(self):
        tmp = tempfile.TemporaryDirectory(prefix="tsc-s6-version-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = patch.dict(os.environ, {"TSCMM_DATA": str(root / "data")})
        env.start()
        self.addCleanup(env.stop)
        store = Store(root / "data" / "modmanager.sqlite3")
        self.addCleanup(store.close)
        local = serve(port=0, host="127.0.0.1", db_path=str(store.path))
        thread = threading.Thread(target=local.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (local.shutdown(), thread.join(timeout=5), local.server_close()))
        hub_server = create_server(
            host="127.0.0.1", port=0, data_dir=str(root / "hub"), token=HUB_TOKEN
        )
        hub_thread = threading.Thread(
            target=hub_server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        hub_thread.start()
        self.addCleanup(
            lambda: (hub_server.shutdown(), hub_thread.join(timeout=5),
                     hub_server.server_close())
        )

        connection = http.client.HTTPConnection("127.0.0.1", local.server_port, timeout=20)
        try:
            connection.request("GET", "/api/health", headers={"X-TSC-Local": "1"})
            response = connection.getresponse()
            local_health = json.loads(response.read())
        finally:
            connection.close()
        self.assertEqual(local_health["version"], "0.6.0")

        connection = http.client.HTTPConnection(
            "127.0.0.1", hub_server.server_address[1], timeout=20
        )
        try:
            connection.request("GET", "/api/health", headers={
                "Authorization": "Bearer " + HUB_TOKEN,
            })
            response = connection.getresponse()
            hub_health = json.loads(response.read())
        finally:
            connection.close()
        self.assertEqual(hub_health["version"], "0.6.0")


if __name__ == "__main__":
    unittest.main()
