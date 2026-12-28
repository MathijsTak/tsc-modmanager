"""Tests for the built-in GUI scanner and RailWorks root diagnostics."""
from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tscmod import config, installer, native_scanner, scanner
from tscmod.server import serve
from tscmod.store import Store

ASSET = "Assets/Test/Mod/asset.bin"
ABSENT = "Assets/Test/Mod/absent.bin"


def blueprint_xml(blueprint: str) -> str:
    return (
        "<cBlueprintLibrary><cAbsoluteBlueprintID>"
        f"<Provider>Test</Provider><Product>Mod</Product><BlueprintID>{blueprint}</BlueprintID>"
        "</cAbsoluteBlueprintID></cBlueprintLibrary>"
    )


class NativeScannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="tsc-native-")
        self.addCleanup(self.tmp_obj.cleanup)
        self.tmp = Path(self.tmp_obj.name)
        self.game = self.tmp / "RailWorks"
        (self.game / "Assets" / "Test" / "Mod").mkdir(parents=True)
        (self.game / ASSET).write_bytes(b"asset")
        route = self.game / "Content" / "Routes" / "ROUTE1"
        (route / "Networks").mkdir(parents=True)
        (route / "Scenarios" / "SC1").mkdir(parents=True)
        (route / "RouteProperties.xml").write_text("<cRouteProperties><DisplayName>Test Route</DisplayName></cRouteProperties>", encoding="utf-8")
        (route / "Networks" / "tracks.bin").write_text(blueprint_xml("asset"), encoding="utf-8")
        (route / "Scenarios" / "SC1" / "ScenarioProperties.xml").write_text(
            "<cScenarioProperties><DisplayName>Test Scenario</DisplayName><ScenarioClass>Standard</ScenarioClass></cScenarioProperties>",
            encoding="utf-8",
        )
        (route / "Scenarios" / "SC1" / "data.bin").write_text(
            blueprint_xml("absent"), encoding="utf-8"
        )
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.tmp / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.tmp / "data" / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.game))

    def test_root_diagnostics_and_recognition(self):
        self.assertTrue(config.inspect_railworks(str(self.game))["valid"])
        invalid = self.tmp / "not-railworks"
        invalid.mkdir()
        result = config.inspect_railworks(str(invalid))
        self.assertFalse(result["valid"])
        self.assertTrue(result["exists"])
        self.assertIn("neither Assets", result["message"])
        self.assertFalse(config.inspect_railworks(str(self.tmp / "missing"))["valid"])

    def test_builtin_scanner_produces_route_scenario_and_aggregate(self):
        result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((result["routes"], result["scenarios"]), (1, 1))
        self.assertEqual(result["references"], 2)
        scans = {s["kind"]: s for s in self.store.list_scans()}
        self.assertEqual(set(scans), {0, 1, 2})
        detail = scanner.route_detail(self.store, "ROUTE1")
        self.assertEqual(detail["name"], "Test Route")
        self.assertEqual(set(detail["missing_assets"]), {ABSENT})
        rows = {(r["kind_label"], r["asset_path"]): r for r in detail["rows"]}
        self.assertEqual(rows[("Route", ASSET)]["state"], "unmanaged")
        self.assertEqual(rows[("Scenario", ABSENT)]["state"], "missing")
        overview = scanner.build_overview(self.store)
        missing = {m["asset_path"]: m for m in overview["missing"]}
        self.assertEqual(missing[ABSENT]["ref_count"], 1)
        # Rescanning replaces the route's scans instead of accumulating them.
        native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual(len(self.store.list_scans()), 3)

    def test_nested_packed_route_beats_directory_placeholder_but_not_mixed_loose_route(self):
        routes = self.game / "Content" / "Routes"

        def pack(directory):
            directory.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(directory / "MainContent.ap", "w") as archive:
                archive.writestr("RouteProperties.xml", "<RouteName>Packed Name</RouteName>")
                archive.writestr("Networks/Tracks.bin", blueprint_xml("packed-track"))
                archive.writestr("Scenarios/PACKED/ScenarioProperties.xml", "<ScenarioName>Packed Scenario</ScenarioName>")
                archive.writestr("Scenarios/PACKED/Scenario.bin", blueprint_xml("packed-scenario"))

        pack(routes / "PackedOnly")
        pack(routes / "ROUTE1")  # Existing fixture contains real loose route and scenario data.
        (routes / "PackedOnly" / "Scenarios" / "Placeholder").mkdir(parents=True)
        tiles_only = routes / "LooseTiles" / "Networks"
        tiles_only.mkdir(parents=True)
        (tiles_only / "Track.bin").write_text(blueprint_xml("loose-track"), encoding="utf-8")
        pack(tiles_only.parent)  # Loose tracks without loose route metadata are still genuine.

        listed = {route.route_id: route for route in native_scanner.list_routes(str(self.game))}
        self.assertEqual(set(listed), {"PackedOnly", "ROUTE1", "LooseTiles"})
        self.assertTrue(listed["PackedOnly"].is_packed)
        self.assertEqual(listed["PackedOnly"].name, "Packed Name")
        self.assertFalse(listed["ROUTE1"].is_packed)
        self.assertEqual(listed["ROUTE1"].name, "Test Route")
        self.assertFalse(listed["LooseTiles"].is_packed)

        result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((result["routes"], result["scenarios"]), (3, 2))
        self.assertEqual({(row["route_id"], row["scenario_id"], row["asset_path"])
                          for row in self.store.all_scan_assets() if row["kind"] in {0, 1}},
                         {("PackedOnly", "", "Assets/Test/Mod/packed-track.bin"),
                          ("PackedOnly", "PACKED", "Assets/Test/Mod/packed-scenario.bin"),
                          ("ROUTE1", "", ASSET), ("ROUTE1", "SC1", ABSENT),
                          ("LooseTiles", "", "Assets/Test/Mod/loose-track.bin")})

        # An unreadable archive must not override metadata-only or tiles-only
        # loose evidence, or turn those verified scopes into skipped routes.
        (routes / "ROUTE1" / "MainContent.ap").write_bytes(b"unreadable archive fixture")
        (tiles_only.parent / "MainContent.ap").write_bytes(b"unreadable archive fixture")
        mixed = native_scanner.scan_routes(self.store, str(self.game), ["ROUTE1", "LooseTiles"])
        self.assertEqual((mixed["saved_routes"], mixed["skipped_routes"], mixed["warning_count"]), (2, 0, 0))
        self.assertEqual({(row["route_id"], row["asset_path"]) for row in self.store.all_scan_assets()
                          if row["kind"] == 0 and row["route_id"] != "PackedOnly"},
                         {("ROUTE1", ASSET), ("LooseTiles", "Assets/Test/Mod/loose-track.bin")})

    def test_loose_payload_read_failure_leaves_snapshot_and_hides_exception_details(self):
        native_scanner.scan_routes(self.store, str(self.game))
        before = self.store.list_scans(), self.store.all_scan_assets()
        read_bytes = Path.read_bytes

        def fail_on_payload(path):
            if path.name == "data.bin":
                raise PermissionError("synthetic private error detail")
            return read_bytes(path)

        with patch.object(Path, "read_bytes", fail_on_payload):
            result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((self.store.list_scans(), self.store.all_scan_assets()), before)
        self.assertTrue(result["partial"])
        self.assertEqual((result["saved_routes"], result["skipped_routes"], result["scenarios"],
                          result["files"], result["references"], result["route_ids"]), (0, 1, 0, 0, 0, []))
        self.assertEqual(result["warnings"], [native_scanner.SOURCE_WARNING])
        self.assertNotIn("synthetic private error detail", json.dumps(result))

    def test_loose_scenario_metadata_read_failure_is_partial_without_replacing_route(self):
        native_scanner.scan_routes(self.store, str(self.game))
        before = self.store.list_scans(), self.store.all_scan_assets()
        read_metadata = native_scanner._read_metadata

        def fail_on_scenario(path):
            if path.name == "ScenarioProperties.xml":
                raise PermissionError("synthetic private error detail")
            return read_metadata(path)

        with patch.object(native_scanner, "_read_metadata", side_effect=fail_on_scenario):
            result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((self.store.list_scans(), self.store.all_scan_assets()), before)
        self.assertTrue(result["partial"])
        self.assertEqual((result["saved_routes"], result["skipped_routes"], result["scenarios"],
                          result["files"], result["references"], result["route_ids"]), (0, 1, 0, 0, 0, []))
        self.assertNotIn("synthetic private error detail", json.dumps(result))

    def test_scanner_api_job_and_settings_root_change(self):
        api = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        self.addCleanup(api.server_close)
        thread = threading.Thread(target=api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (api.shutdown(), thread.join(timeout=5)))

        def request(method, path, data=None):
            conn = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=10)
            body = None if data is None else json.dumps(data)
            conn.request(method, path, body, {"Content-Type": "application/json", "X-TSC-Local": "1"})
            response = conn.getresponse()
            payload = json.loads(response.read())
            conn.close()
            return response.status, payload

        status, payload = request("GET", "/api/scanner/routes")
        self.assertEqual(status, 200)
        self.assertTrue(payload["root_status"]["valid"])
        self.assertEqual(len(payload["routes"]), 1)
        self.assertEqual(payload["routes"][0]["name"], "Test Route")
        self.assertFalse(payload["serz_available"])

        status, payload = request("POST", "/api/scanner/run", {"route_ids": ["ROUTE1"], "include_scenarios": True})
        self.assertEqual(status, 200)
        job_id = payload["job_id"]
        job = None
        for _ in range(200):
            status, payload = request("GET", f"/api/scanner/jobs/{job_id}")
            self.assertEqual(status, 200)
            job = payload["job"]
            if job["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(job["result"]["routes"], 1)

        # Changing the root is allowed with a warning instead of being rejected.
        alternate = self.tmp / "RailWorks2"
        (alternate / "Assets").mkdir(parents=True)
        status, payload = request("POST", "/api/settings", {"railworks_root": str(alternate)})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["root_status"]["path"], str(alternate))
        self.assertTrue(any("changed" in w for w in payload["warnings"]))


if __name__ == "__main__":
    unittest.main()
