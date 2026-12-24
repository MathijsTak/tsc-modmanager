"""Independent QA checks for Sprint 2 using disposable synthetic data.

No real RailWorks files, executables, or vendor processes are used. All
RailWorks trees are temporary directories, ``serz.exe`` is a dummy marker file
and subprocess execution is mocked.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tscmod import config, native_scanner, scanner, server as server_module
from tscmod.server import serve
from tscmod.store import Store

ASSET_OK = "Assets/Test/Mod/asset.bin"
ROUTE_MISSING = "Assets/Test/Mod/route_missing.bin"
SC1_MISSING = "Assets/Test/Mod/sc1_missing.bin"
SC2_MISSING = "Assets/Test/Mod/sc2_missing.bin"
NEW_MISSING = "Assets/Test/Mod/new_missing.bin"


def blueprint(provider: str, product: str, blueprint_id: str) -> str:
    return (
        "<cBlueprintLibrary><cAbsoluteBlueprintID>"
        f"<Provider>{provider}</Provider><Product>{product}</Product>"
        f"<BlueprintID>{blueprint_id}</BlueprintID>"
        "</cAbsoluteBlueprintID></cBlueprintLibrary>"
    )


def asset_xml(blueprint_id: str) -> str:
    return blueprint("Test", "Mod", blueprint_id)


class SyntheticTreeMixin:
    def make_tree(self, *, scenarios: int = 2) -> Path:
        tmp_obj = tempfile.TemporaryDirectory(prefix="tsc-sprint2-qa-")
        self.addCleanup(tmp_obj.cleanup)
        self.tmp = Path(tmp_obj.name)
        self.game = self.tmp / "RailWorks"
        self.write(self.game / ASSET_OK, b"asset")
        route = self.game / "Content" / "Routes" / "ROUTE1"
        self.write(
            route / "RouteProperties.xml",
            "<cRouteProperties><DisplayName>Alpha Route</DisplayName></cRouteProperties>",
        )
        self.write(route / "Networks" / "tracks.bin", asset_xml("asset"))
        self.write(route / "Scenery" / "extras.bin", asset_xml("route_missing"))
        scenarios_dir = route / "Scenarios"
        if scenarios >= 1:
            sc1 = scenarios_dir / "SC1"
            self.write(
                sc1 / "ScenarioProperties.xml",
                "<cScenarioProperties><DisplayName>Morning Run</DisplayName>"
                "<ScenarioClass>FreeRoam</ScenarioClass></cScenarioProperties>",
            )
            self.write(
                sc1 / "data.bin",
                asset_xml("asset") + asset_xml("sc1_missing"),
            )
        if scenarios >= 2:
            sc2 = scenarios_dir / "SC2"
            self.write(
                sc2 / "ScenarioProperties.xml",
                "<cScenarioProperties><DisplayName>Evening Run</DisplayName>"
                "<ScenarioClass>Standard</ScenarioClass></cScenarioProperties>",
            )
            self.write(
                sc2 / "data.bin",
                asset_xml("asset") + asset_xml("sc2_missing"),
            )
        self.route = route
        return self.game

    def write(self, path: Path, data) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path

    def open_store(self) -> Store:
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.tmp / "data")})
        env.start()
        self.addCleanup(env.stop)
        store = Store(self.tmp / "data" / "qa.sqlite3")
        self.addCleanup(store.close)
        store.set_setting("railworks_root", str(self.game))
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.game))
        return store


class BuiltinScannerQATests(SyntheticTreeMixin, unittest.TestCase):
    def setUp(self):
        self.make_tree()
        self.store = self.open_store()

    def test_route_scenario_and_aggregate_results(self):
        result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((result["routes"], result["scenarios"]), (1, 2))
        self.assertEqual(result["references"], 6)
        self.assertEqual(result["warning_count"], 0, result["warnings"])
        self.assertTrue(result["serz"] is False)
        self.assertEqual(result["route_ids"], ["ROUTE1"])

        scans = self.store.list_scans()
        self.assertEqual(len(scans), 4)
        by_kind = {}
        for scan in scans:
            by_kind.setdefault(scan["kind"], []).append(scan)
        self.assertEqual(len(by_kind[0]), 1)
        self.assertEqual(len(by_kind[1]), 2)
        self.assertEqual(len(by_kind[2]), 1)
        self.assertEqual({s["scenario_id"] for s in by_kind[1]}, {"SC1", "SC2"})
        self.assertEqual(by_kind[0][0]["scope_name"], "Route: Alpha Route")
        self.assertEqual(by_kind[2][0]["scope_name"], "All scenarios: Alpha Route")

        route_scan = by_kind[0][0]
        route_assets = {a["asset_path"]: a for a in self.store.scan_assets(route_scan["id"])}
        self.assertEqual(set(route_assets), {ASSET_OK, ROUTE_MISSING})
        self.assertFalse(route_assets[ASSET_OK]["is_missing"])
        self.assertTrue(route_assets[ROUTE_MISSING]["is_missing"])

        scenario_assets = {}
        for scan in by_kind[1]:
            scenario_assets[scan["scenario_id"]] = {
                a["asset_path"]: a for a in self.store.scan_assets(scan["id"])
            }
        self.assertEqual(set(scenario_assets["SC1"]), {ASSET_OK, SC1_MISSING})
        self.assertTrue(scenario_assets["SC1"][SC1_MISSING]["is_missing"])
        self.assertEqual(set(scenario_assets["SC2"]), {ASSET_OK, SC2_MISSING})
        self.assertTrue(scenario_assets["SC2"][SC2_MISSING]["is_missing"])

        aggregate_scan = by_kind[2][0]
        aggregate = {a["asset_path"]: a for a in self.store.scan_assets(aggregate_scan["id"])}
        self.assertEqual(set(aggregate), {ASSET_OK, SC1_MISSING, SC2_MISSING})
        self.assertEqual(aggregate[ASSET_OK]["ref_count"], 2)
        self.assertEqual(aggregate[SC1_MISSING]["ref_count"], 1)
        self.assertEqual(aggregate[SC2_MISSING]["ref_count"], 1)

        detail = scanner.route_detail(self.store, "ROUTE1")
        self.assertEqual(detail["name"], "Alpha Route")
        self.assertEqual(
            set(detail["missing_assets"]),
            {ROUTE_MISSING, SC1_MISSING, SC2_MISSING},
        )
        labels = [row["kind_label"] for row in detail["rows"]]
        self.assertEqual(labels.count("Route"), 2)
        self.assertEqual(labels.count("Scenario"), 4)
        self.assertNotIn("All scenarios", labels)
        row_map = {(r["kind_label"], r["asset_path"]): r for r in detail["rows"]}
        self.assertEqual(row_map[("Route", ASSET_OK)]["state"], "unmanaged")
        self.assertEqual(row_map[("Route", ROUTE_MISSING)]["state"], "missing")
        self.assertEqual(row_map[("Scenario", SC1_MISSING)]["state"], "missing")
        self.assertEqual(row_map[("Scenario", SC2_MISSING)]["state"], "missing")

        overview = scanner.build_overview(self.store)
        self.assertEqual(len(overview["routes"]), 1)
        self.assertEqual(overview["routes"][0]["missing_count"], 3)
        self.assertFalse(overview["routes"][0]["runnable"])
        missing = {m["asset_path"]: m for m in overview["missing"]}
        self.assertEqual(set(missing), {ROUTE_MISSING, SC1_MISSING, SC2_MISSING})
        self.assertEqual(missing[ROUTE_MISSING]["ref_count"], 1)
        self.assertEqual(overview["asset_count"], 4)

    def test_rescan_replaces_route_and_scenario_rows(self):
        native_scanner.scan_routes(self.store, str(self.game))
        before = {s["scan_key"] for s in self.store.list_scans()}
        self.assertEqual(len(before), 4)

        # Replace SC1's missing reference and remove the route-only reference.
        self.write(
            self.route / "Scenarios" / "SC1" / "data.bin",
            asset_xml("asset") + asset_xml("new_missing"),
        )
        self.write(self.route / "Scenery" / "extras.bin", b"<cBlueprintLibrary/>")

        result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((result["routes"], result["scenarios"]), (1, 2))
        self.assertEqual(result["references"], 5)
        scans_after = self.store.list_scans()
        self.assertEqual(len(scans_after), 4)
        self.assertEqual({s["scan_key"] for s in scans_after}, before)

        all_assets = self.store.all_scan_assets()
        asset_keys = {(row["route_id"], row["kind"], row["scenario_id"], row["asset_path"])
                      for row in all_assets}
        self.assertNotIn(("ROUTE1", 1, "SC1", SC1_MISSING), asset_keys)
        self.assertNotIn(("ROUTE1", 0, "", ROUTE_MISSING), asset_keys)
        self.assertNotIn(("ROUTE1", 2, "", SC1_MISSING), asset_keys)
        self.assertIn(("ROUTE1", 1, "SC1", NEW_MISSING), asset_keys)
        self.assertIn(("ROUTE1", 2, "", NEW_MISSING), asset_keys)

        detail = scanner.route_detail(self.store, "ROUTE1")
        self.assertEqual(set(detail["missing_assets"]), {SC2_MISSING, NEW_MISSING})
        self.assertEqual(len(detail["rows"]), 5)

    def test_route_selection_only_scans_and_replaces_selected(self):
        route2 = self.game / "Content" / "Routes" / "ROUTE2"
        self.write(
            route2 / "RouteProperties.xml",
            "<cRouteProperties><DisplayName>Beta Route</DisplayName></cRouteProperties>",
        )
        self.write(route2 / "Networks" / "tracks.bin", asset_xml("asset"))
        native_scanner.scan_routes(self.store, str(self.game))
        scans_before = self.store.list_scans()
        self.assertEqual(len(scans_before), 5)  # route1: 4, route2: 1

        # Only ROUTE2 is requested; ROUTE1's stored scans must be kept.
        self.write(route2 / "Networks" / "tracks.bin", asset_xml("new_missing"))
        result = native_scanner.scan_routes(self.store, str(self.game), ["route2"])
        self.assertEqual(result["routes"], 1)
        self.assertEqual(result["route_ids"], ["ROUTE2"])
        scans_after = self.store.list_scans()
        self.assertEqual(len(scans_after), 5)
        route1_scans = [s for s in scans_after if s["route_id"] == "ROUTE1"]
        route2_scans = [s for s in scans_after if s["route_id"] == "ROUTE2"]
        self.assertEqual(len(route1_scans), 4)
        self.assertEqual(len(route2_scans), 1)
        self.assertEqual(route2_scans[0]["references_found"], 1)
        detail = scanner.route_detail(self.store, "ROUTE2")
        self.assertEqual(detail["name"], "Beta Route")
        self.assertEqual(set(detail["missing_assets"]), {NEW_MISSING})
        self.assertEqual(
            len([s for s in scans_after if s["route_id"] == "ROUTE1"]),
            len([s for s in scans_before if s["route_id"] == "ROUTE1"]),
        )

        with self.assertRaises(ValueError):
            native_scanner.scan_routes(self.store, str(self.game), ["DOES_NOT_EXIST"])

    def test_missing_serz_warns_and_keeps_xml_results(self):
        route = self.game / "Content" / "Routes" / "BINROUTE"
        self.write(
            route / "RouteProperties.xml",
            "<cRouteProperties><DisplayName>Binary Route</DisplayName></cRouteProperties>",
        )
        self.write(route / "Networks" / "raw.bin", b"\x00\xffBINARY-SERZ-DATA\x00")
        self.write(route / "Networks" / "xml.bin", asset_xml("asset"))

        result = native_scanner.scan_routes(self.store, str(self.game), ["BINROUTE"])
        self.assertFalse(result["serz"])
        self.assertGreaterEqual(result["warning_count"], 1)
        joined = "\n".join(result["warnings"])
        self.assertIn("serz.exe not found", joined)
        self.assertIn("SERZ conversion skipped", joined)
        self.assertIn("raw.bin", joined)
        # The plain XML source is still scanned, so the result is partial but truthful.
        self.assertEqual(result["references"], 1)
        self.assertEqual(result["routes"], 1)

    def test_mocked_serz_success_and_failure(self):
        route = self.game / "Content" / "Routes" / "BINROUTE"
        self.write(
            route / "RouteProperties.xml",
            "<cRouteProperties><DisplayName>Binary Route</DisplayName></cRouteProperties>",
        )
        self.write(route / "Networks" / "raw.bin", b"\x00\xffBINARY-SERZ-DATA\x00")
        self.write(self.game / "serz.exe", b"dummy marker; never executed")

        calls = []

        def fake_success(command, **kwargs):
            calls.append(command)
            self.assertTrue(str(command[0]).lower().endswith("serz.exe"))
            self.assertTrue(str(command[2]).lower().startswith("/xml:"))
            output = Path(str(command[2])[5:])
            output.write_text(asset_xml("asset"), encoding="utf-8")
            return types.SimpleNamespace(returncode=0)

        with patch.object(native_scanner.subprocess, "run", side_effect=fake_success):
            result = native_scanner.scan_routes(self.store, str(self.game), ["BINROUTE"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(result["serz"])
        self.assertEqual(result["warning_count"], 0, result["warnings"])
        self.assertEqual(result["references"], 1)

        def fake_failure(command, **kwargs):
            calls.append(command)
            return types.SimpleNamespace(returncode=1)

        with patch.object(native_scanner.subprocess, "run", side_effect=fake_failure):
            failed = native_scanner.scan_routes(self.store, str(self.game), ["BINROUTE"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(failed["serz"])
        self.assertGreaterEqual(failed["warning_count"], 1)
        joined = "\n".join(failed["warnings"])
        self.assertIn("serz.exe failed", joined)
        self.assertIn("exit 1", joined)
        self.assertEqual(failed["references"], 0)

    def test_packed_ap_route_and_scenario_sources(self):
        # Place a packed route archive directly under Content/Routes so it is
        # listed as a packed route (same lookup rule as the reference scanner).
        archive = self.game / "Content" / "Routes" / "PackedRoute.ap"
        archive.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "RouteProperties.xml",
                "<cRouteProperties><DisplayName>Packed Route</DisplayName></cRouteProperties>",
            )
            zf.writestr("Networks/tracks.bin", asset_xml("asset"))
            zf.writestr(
                "Scenarios/SC1/ScenarioProperties.xml",
                "<cScenarioProperties><DisplayName>Packed Scenario</DisplayName>"
                "<ScenarioClass>Standard</ScenarioClass></cScenarioProperties>",
            )
            zf.writestr("Scenarios/SC1/data.bin", asset_xml("sc1_missing"))

        packed_route = next(
            (r for r in native_scanner.list_routes(str(self.game)) if r.is_packed), None
        )
        self.assertIsNotNone(packed_route)
        self.assertEqual(packed_route.name, "Packed Route")
        self.assertEqual(packed_route.scenarios, 1)
        scenarios = native_scanner.list_scenarios(str(self.game), packed_route)
        self.assertEqual(len(scenarios), 1)
        self.assertEqual(scenarios[0].scenario_id, "SC1")
        self.assertEqual(scenarios[0].name, "Packed Scenario")
        self.assertEqual(scenarios[0].scenario_type, "Standard")
        self.assertTrue(scenarios[0].is_packed)

        result = native_scanner.scan_routes(self.store, str(self.game), [packed_route.route_id])
        self.assertEqual((result["routes"], result["scenarios"]), (1, 1))
        self.assertEqual(result["references"], 2)
        self.assertEqual(result["warning_count"], 0, result["warnings"])
        detail = scanner.route_detail(self.store, packed_route.route_id)
        self.assertEqual(
            set(detail["missing_assets"]), {SC1_MISSING}
        )
        row_map = {(r["kind_label"], r["asset_path"]): r for r in detail["rows"]}
        self.assertEqual(row_map[("Route", ASSET_OK)]["state"], "unmanaged")
        self.assertEqual(row_map[("Scenario", SC1_MISSING)]["state"], "missing")


class RootDiagnosticsQATests(SyntheticTreeMixin, unittest.TestCase):
    def setUp(self):
        self.make_tree(scenarios=0)

    def test_diagnostics_valid_invalid_and_missing(self):
        assets_only = self.tmp / "AssetsOnly"
        (assets_only / "Assets").mkdir(parents=True)
        result = config.inspect_railworks(str(assets_only))
        self.assertTrue(result["valid"])
        self.assertTrue(result["has_assets"])
        self.assertFalse(result["has_content"])
        self.assertFalse(result["has_serz"])
        self.assertIn("Assets", result["message"])
        self.assertIn("serz.exe not found", result["message"])

        content_only = self.tmp / "ContentOnly"
        (content_only / "Content" / "Routes").mkdir(parents=True)
        result = config.inspect_railworks(str(content_only))
        self.assertTrue(result["valid"])
        self.assertFalse(result["has_assets"])
        self.assertTrue(result["has_content"])
        self.assertIn("Content/Routes", result["message"])

        both = self.tmp / "Both"
        (both / "Assets").mkdir(parents=True)
        (both / "Content" / "Routes").mkdir(parents=True)
        (both / "SeRz.ExE").write_bytes(b"marker")
        result = config.inspect_railworks(str(both))
        self.assertTrue(result["valid"])
        self.assertTrue(result["has_serz"])
        self.assertIn("serz.exe available", result["message"])
        found_serz = native_scanner.find_serz(str(both))
        self.assertIsNotNone(found_serz)
        self.assertTrue(Path(found_serz).is_file())
        self.assertEqual(Path(found_serz).name.casefold(), "serz.exe")
        self.assertIsNone(native_scanner.find_serz(str(assets_only)))

        wrong = self.tmp / "WrongFolder"
        wrong.mkdir()
        result = config.inspect_railworks(str(wrong))
        self.assertFalse(result["valid"])
        self.assertTrue(result["exists"])
        self.assertTrue(result["is_dir"])
        self.assertIn("neither Assets", result["message"])

        missing = self.tmp / "MissingFolder"
        result = config.inspect_railworks(str(missing))
        self.assertFalse(result["valid"])
        self.assertFalse(result["exists"])
        self.assertIn("does not exist", result["message"])

        file_path = self.write(self.tmp / "not-a-directory", b"x")
        result = config.inspect_railworks(str(file_path))
        self.assertFalse(result["valid"])
        self.assertTrue(result["exists"])
        self.assertFalse(result["is_dir"])

        blank = config.inspect_railworks("")
        self.assertFalse(blank["configured"])
        self.assertFalse(blank["valid"])
        self.assertIn("No RailWorks folder saved", blank["message"])


class ServerQATests(SyntheticTreeMixin, unittest.TestCase):
    def setUp(self):
        self.make_tree()
        self.store = self.open_store()
        self.api = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        self.addCleanup(self.api.server_close)
        self.thread = threading.Thread(
            target=self.api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.addCleanup(lambda: (self.api.shutdown(), self.thread.join(timeout=5)))

    def request(self, method, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=10)
        body = None if data is None else json.dumps(data)
        headers = {"Content-Type": "application/json", "X-TSC-Local": "1"}
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    def wait_for_job(self, job_id, predicate, timeout=10):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            status, payload = self.request("GET", f"/api/scanner/jobs/{job_id}")
            self.assertEqual(status, 200, payload)
            last = payload["job"]
            if predicate(last):
                return last
            time.sleep(0.02)
        self.fail(f"Job did not reach expected state: {last}")

    def test_scanner_job_progress_done_conflict_and_invalid_root(self):
        invalid = self.tmp / "WrongRoot"
        invalid.mkdir()
        self.store.set_setting("railworks_root", str(invalid))

        status, payload = self.request("GET", "/api/scanner/routes")
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["root_status"]["valid"])
        self.assertEqual(payload["routes"], [])
        self.assertFalse(payload["serz_available"])

        status, payload = self.request("POST", "/api/scanner/run", {"include_scenarios": True})
        self.assertEqual(status, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertIn("not valid", payload["error"])
        self.assertEqual(self.api.jobs, {})

        # Missing root is rejected too.
        self.store.set_setting("railworks_root", str(self.tmp / "gone"))
        status, payload = self.request("POST", "/api/scanner/run", {})
        self.assertEqual(status, 400, payload)
        self.assertIn("not valid", payload["error"])

        self.store.set_setting("railworks_root", str(self.game))
        started = threading.Event()
        release = threading.Event()
        seen_progress = []
        calls = []

        def fake_scan(store, root, route_ids, include_scenarios=True, progress=None):
            calls.append((root, route_ids, include_scenarios))
            progress(0, 2, "Preparing")
            started.set()
            release.wait(5)
            progress(1, 2, "Halfway")
            seen_progress.append("halfway")
            return {
                "routes": 1, "scenarios": 1, "files": 3, "references": 4,
                "warnings": ["synthetic warning"], "warning_count": 1,
                "serz": False, "route_ids": route_ids or ["ROUTE1"],
            }

        with patch.object(native_scanner, "scan_routes", side_effect=fake_scan):
            status, payload = self.request(
                "POST", "/api/scanner/run", {"route_ids": ["ROUTE1"], "include_scenarios": True}
            )
            self.assertEqual(status, 200, payload)
            job_id = payload["job_id"]
            self.assertTrue(started.wait(5))
            job = self.wait_for_job(
                job_id, lambda j: j["progress"].get("label") == "Preparing"
            )
            self.assertEqual(job["state"], "running")
            self.assertEqual(job["progress"]["current"], 0)
            self.assertEqual(job["progress"]["total"], 2)
            self.assertIsNone(job["result"])

            # Only one scan job may run at a time.
            status, conflict = self.request("POST", "/api/scanner/run", {})
            self.assertEqual(status, 409, conflict)
            self.assertIn("already running", conflict["error"])

            release.set()
            done = self.wait_for_job(job_id, lambda j: j["state"] != "running")
            self.assertEqual(done["state"], "done", done)
            self.assertEqual(done["progress"],
                             {"current": 2, "total": 2, "label": "Scan complete"})
            self.assertEqual(done["result"]["routes"], 1)
            self.assertEqual(done["result"]["warnings"], ["synthetic warning"])
            self.assertEqual(calls, [(str(self.game), ["ROUTE1"], True)])
            self.assertEqual(seen_progress, ["halfway"])

        # Real (unmocked) job on the synthetic tree reaches done with results.
        status, payload = self.request(
            "POST", "/api/scanner/run", {"route_ids": ["ROUTE1"], "include_scenarios": True}
        )
        self.assertEqual(status, 200, payload)
        real = self.wait_for_job(payload["job_id"], lambda j: j["state"] != "running")
        self.assertEqual(real["state"], "done", real)
        self.assertEqual(real["result"]["routes"], 1)
        self.assertEqual(real["result"]["scenarios"], 2)
        self.assertEqual(real["result"]["references"], 6)

    def test_settings_root_change_warns_and_persists(self):
        # Record scans so the root change warning is triggered.
        native_scanner.scan_routes(self.store, str(self.game))
        alternate = self.tmp / "RailWorks2"
        (alternate / "Assets").mkdir(parents=True)

        status, payload = self.request("POST", "/api/settings", {"railworks_root": str(alternate)})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["root_status"]["path"], str(alternate))
        self.assertTrue(payload["config"]["root_status"]["valid"])
        self.assertTrue(any("changed" in w for w in payload["warnings"]), payload["warnings"])
        self.assertTrue(any("verify each mod" in w for w in payload["warnings"]), payload["warnings"])
        self.assertEqual(self.store.get_setting("railworks_root", ""), str(alternate))

        # Saving the same root again does not repeat the change warning.
        status, payload = self.request("POST", "/api/settings", {"railworks_root": str(alternate)})
        self.assertEqual(status, 200, payload)
        self.assertFalse(any("changed" in w for w in payload["warnings"]), payload["warnings"])

        # Saving an invalid root warns with the diagnostic message.
        wrong = self.tmp / "WrongRoot"
        wrong.mkdir()
        status, payload = self.request("POST", "/api/settings", {"railworks_root": str(wrong)})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["config"]["root_status"]["valid"])
        self.assertTrue(any("neither Assets" in w for w in payload["warnings"]), payload["warnings"])
        self.assertEqual(self.store.get_setting("railworks_root", ""), str(wrong))

    def test_settings_root_change_without_scans_has_no_change_warning(self):
        alternate = self.tmp / "RailWorks2"
        (alternate / "Content" / "Routes").mkdir(parents=True)
        status, payload = self.request("POST", "/api/settings", {"railworks_root": str(alternate)})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["warnings"], [])
        self.assertTrue(payload["config"]["root_status"]["valid"])

    def test_manifest_browse_dialog_includes_json_filter(self):
        captured = {}

        class FakeTk:
            def withdraw(self):
                pass

            def attributes(self, *args, **kwargs):
                pass

            def destroy(self):
                pass

        def askopenfilename(**kwargs):
            captured.update(kwargs)
            return str(self.tmp / "manifest.json")

        fake_tk = types.ModuleType("tkinter")
        fake_tk.Tk = FakeTk
        fake_dialog = types.ModuleType("tkinter.filedialog")
        fake_dialog.askopenfilename = askopenfilename
        fake_dialog.askdirectory = lambda **kwargs: ""
        fake_tk.filedialog = fake_dialog
        with patch.dict(sys.modules, {"tkinter": fake_tk, "tkinter.filedialog": fake_dialog}):
            chosen = server_module._browse_dialog("file")

        self.assertEqual(chosen, str(self.tmp / "manifest.json"))
        filetypes = captured.get("filetypes", [])
        json_filters = [entry for entry in filetypes if entry[1] == "*.json"]
        self.assertTrue(json_filters, filetypes)
        self.assertTrue(any("json" in entry[0].casefold() for entry in json_filters))
        patterns = " ".join(entry[1] for entry in filetypes)
        # Package and key-file filters remain available.
        for pattern in ("*.zip", "*.rwp", "*.rdp", "*.exe", "*.7z", "*.txt", "*.ini", "*.keys"):
            self.assertIn(pattern, patterns)


class PreviewContrastQATests(unittest.TestCase):
    WEB = Path(__file__).resolve().parent.parent / "web"

    @staticmethod
    def _luminance(hex_color: str) -> float:
        value = hex_color.lstrip("#")
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        rgb = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        channels = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]

    @classmethod
    def _contrast(cls, first: str, second: str) -> float:
        a, b = cls._luminance(first), cls._luminance(second)
        lighter, darker = max(a, b), min(a, b)
        return (lighter + 0.05) / (darker + 0.05)

    @staticmethod
    def _rules(css: str):
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        rules = []
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            declarations = {}
            for part in body.split(";"):
                if ":" not in part:
                    continue
                name, value = part.split(":", 1)
                declarations[name.strip().casefold()] = value.strip()
            rules.append(([s.strip() for s in selector.split(",")], declarations))
        return rules

    def test_preview_labels_and_inputs_have_explicit_contrast(self):
        css = (self.WEB / "style.css").read_text(encoding="utf-8")
        rules = self._rules(css)
        variables = {}
        for selectors, declarations in rules:
            if ":root" in selectors:
                for name, value in declarations.items():
                    if name.startswith("--"):
                        variables[name] = value

        def find_rule(required_selector: str, required_property: str):
            for selectors, declarations in rules:
                if required_selector in selectors and required_property in declarations:
                    yield declarations

        label_rules = list(find_rule(".preview-meta .field", "color"))
        self.assertTrue(label_rules, "Missing explicit .preview-meta .field color rule")
        label_color = label_rules[-1]["color"]
        self.assertRegex(label_color, r"^#[0-9a-fA-F]{3,6}$")
        panel = variables.get("--panel", "#171c26")
        self.assertGreaterEqual(
            self._contrast(label_color, panel), 4.5,
            f"Preview label contrast {label_color} on {panel} is below WCAG AA",
        )
        self.assertEqual(label_rules[-1].get("font-weight"), "600")

        input_rules = list(find_rule(".preview-meta input", "background"))
        self.assertTrue(input_rules, "Missing explicit .preview-meta input background rule")
        declarations = input_rules[-1]
        background = declarations["background"]
        color = declarations["color"]
        fill = declarations.get("-webkit-text-fill-color", color)
        self.assertRegex(background, r"^#[0-9a-fA-F]{3,6}$")
        self.assertRegex(color, r"^#[0-9a-fA-F]{3,6}$")
        self.assertRegex(fill, r"^#[0-9a-fA-F]{3,6}$")
        self.assertGreaterEqual(
            self._contrast(background, color), 4.5,
            f"Preview input contrast {color} on {background} is below WCAG AA",
        )
        self.assertGreaterEqual(self._contrast(background, fill), 4.5)
        # The explicit rule should cover all preview metadata controls.
        selectors = next(
            s for s, d in rules
            if ".preview-meta input" in s and d.get("background") == background
        )
        for control in (".preview-meta input", ".preview-meta select", ".preview-meta textarea"):
            self.assertIn(control, selectors)

    def test_preview_meta_markup_exists_in_app_js(self):
        js = (self.WEB / "app.js").read_text(encoding="utf-8")
        match = re.search(r'class="[^"]*\bpreview-meta\b[^"]*"', js)
        self.assertIsNotNone(match, "preview-meta class is missing from web/app.js")
        start = js.rfind("renderPlan", 0, match.start())
        section = js[match.start():match.start() + 2500]
        for control_id in ("p-name", "p-version", "p-provider", "p-product", "p-category", "p-key"):
            self.assertIn(f'id="{control_id}"', section, f"Missing {control_id} in preview metadata")
        self.assertIn('<label class="field">', section)


if __name__ == "__main__":
    unittest.main()
