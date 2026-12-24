"""Regression tests for the Sprint 1 client findings CV-01 … CV-05."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tscmod import installer, library, scanner, updates
from tscmod.server import serve
from tscmod.store import Store


def sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="tsc-regress-")
        self.addCleanup(self.tmp_obj.cleanup)
        self.tmp = Path(self.tmp_obj.name)
        self.game = self.tmp / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.tmp / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.tmp / "data" / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.game))
        self.sources = self.tmp / "packages"
        self.sources.mkdir()

    def package(self, filename: str, members: dict[str, bytes]) -> Path:
        path = self.sources / filename
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, payload in members.items():
                zf.writestr(name, payload)
        return path

    def install(self, source: Path, **overrides) -> dict:
        plan = installer.analyze(self.store, str(source))
        result = installer.commit(self.store, plan["token"], overrides)
        return result

    # -- CV-01 -----------------------------------------------------------
    def test_manifest_name_wins_over_shared_product(self):
        common = "Assets/Shared/Product/vehicle.bin"
        self.install(self.package("alpha.zip", {common: b"alpha"}), name="Alpha", version="1.0")
        self.install(self.package("zebra.zip", {common: b"zebra"}), name="Zebra", version="1.0")
        alpha = next(m for m in self.store.list_mods() if m["name"] == "Alpha")
        zebra = next(m for m in self.store.list_mods() if m["name"] == "Zebra")
        manifest = self.tmp / "manifest.json"
        manifest.write_text(json.dumps({"mods": [{
            "name": "Alpha", "provider": "Shared", "product": "Product", "version": "2.0",
        }]}), encoding="utf-8")
        result = updates.check(self.store, str(manifest))
        self.assertEqual([(u["mod_id"], u["name"]) for u in result["available"]], [(alpha["id"], "Alpha")])
        self.assertNotEqual(result["available"][0]["mod_id"], zebra["id"])
        self.assertEqual(result["warnings"], [])

    def test_manifest_product_without_name_is_ambiguous_not_guessed(self):
        common = "Assets/Shared/Product/vehicle.bin"
        self.install(self.package("alpha.zip", {common: b"alpha"}), name="Alpha", version="1.0")
        self.install(self.package("zebra.zip", {common: b"zebra"}), name="Zebra", version="1.0")
        manifest = self.tmp / "manifest.json"
        manifest.write_text(json.dumps({"mods": [{
            "provider": "Shared", "product": "Product", "version": "2.0",
        }]}), encoding="utf-8")
        result = updates.check(self.store, str(manifest))
        self.assertEqual(result["available"], [])
        self.assertTrue(any("multiple installed mods" in w for w in result["warnings"]))

    # -- CV-02 -----------------------------------------------------------
    def test_failed_update_keeps_version_and_stays_retryable(self):
        target = "Assets/Shared/Product/vehicle.bin"
        first = self.install(self.package("v1.zip", {target: b"one"}), name="Alpha", version="1.0")
        blocked = self.game / "Assets/Shared/Product/blocked.bin"
        blocked.mkdir(parents=True)  # A directory makes the replacement fail.
        update = self.package("v2.zip", {target: b"two", "Assets/Shared/Product/blocked.bin": b"blocked"})
        plan = installer.analyze(self.store, str(update), overrides={"update_mod_id": first["mod_id"]})
        self.assertEqual([w for w in plan["update"]["withdraw"]], [])
        result = installer.commit(self.store, plan["token"], {"update_mod_id": first["mod_id"], "name": "Alpha", "version": "2.0"})
        self.assertEqual(result["status"], "partial")
        after = self.store.get_mod(first["mod_id"])
        self.assertEqual(after["version"], "1.0")
        self.assertEqual(after["status"], "partial")
        self.assertTrue(result["failed"])

        manifest = self.tmp / "manifest.json"
        manifest.write_text(json.dumps({"mods": [{
            "name": "Alpha", "provider": "Shared", "product": "Product", "version": "2.0",
        }]}), encoding="utf-8")
        self.assertEqual(len(updates.check(self.store, str(manifest))["available"]), 1)

        blocked.rmdir()
        retry_plan = installer.analyze(self.store, str(update), overrides={"update_mod_id": first["mod_id"]})
        retry = installer.commit(self.store, retry_plan["token"], {"update_mod_id": first["mod_id"], "name": "Alpha", "version": "2.0", "overwrite": True})
        self.assertEqual(retry["status"], "installed")
        self.assertEqual(self.store.get_mod(first["mod_id"])["version"], "2.0")
        self.assertEqual((self.game / target).read_bytes(), b"two")
        self.assertFalse(any(u["mod_id"] == first["mod_id"] for u in updates.check(self.store, str(manifest))["available"]))

    # -- CV-03 -----------------------------------------------------------
    def test_scenario_scope_is_exact_and_aggregate_does_not_double_count(self):
        asset = "Assets/Test/Mod/asset.bin"
        missing = "Assets/Test/Mod/absent.bin"
        self.install(self.package("mod.zip", {asset: b"present"}), name="Mod", version="1.0")
        state = {
            "RailWorksFolder": str(self.game),
            "ScanHistory": [
                {"Kind": 0, "RouteId": "ROUTE1", "ScenarioId": "", "ScopeName": "Route: R1",
                 "Assets": [], "MissingAssets": []},
                {"Kind": 1, "RouteId": "ROUTE1", "ScenarioId": "SC1", "ScopeName": "Scenario: S1",
                 "Assets": [{"Provider": "Test", "Product": "Mod", "BlueprintId": "asset",
                             "AssetRelativePath": asset, "IsMissing": False, "ReferenceCount": 3}],
                 "MissingAssets": [{"Provider": "Test", "Product": "Mod", "BlueprintId": "absent",
                                    "AssetRelativePath": missing, "ReferencedBy": "Scenarios/SC1/a.bin"}]},
                {"Kind": 2, "RouteId": "ROUTE1", "ScenarioId": "", "ScopeName": "All scenarios: R1",
                 "Assets": [
                     {"Provider": "Test", "Product": "Mod", "BlueprintId": "asset",
                      "AssetRelativePath": asset, "IsMissing": False, "ReferenceCount": 3},
                     {"Provider": "Test", "Product": "Mod", "BlueprintId": "absent",
                      "AssetRelativePath": missing, "IsMissing": True, "ReferenceCount": 1},
                 ], "MissingAssets": []},
            ],
        }
        path = self.tmp / "state.json"
        path.write_text(json.dumps(state), encoding="utf-8")
        scanner.import_scanner_state(self.store, str(path))
        overview = scanner.build_overview(self.store)
        mod = next(m for m in overview["mods"] if m["name"] == "Mod")
        self.assertEqual(mod["dependents"], [{
            "route_id": "ROUTE1", "scenario_id": "SC1", "aggregate": False, "scope": "Scenario",
        }])
        missing_rows = {m["asset_path"]: m for m in overview["missing"]}
        self.assertEqual(missing_rows[missing]["ref_count"], 1)
        route = overview["routes"][0]
        self.assertEqual(route["missing_count"], 1)
        rows = scanner.route_detail(self.store, "ROUTE1")["rows"]
        self.assertFalse(any(r["aggregate"] for r in rows))

    # -- CV-04 -----------------------------------------------------------
    def test_captured_changed_file_appears_in_verify(self):
        asset = "Assets/Test/Mod/asset.bin"
        path = self.game / asset
        path.parent.mkdir(parents=True)
        path.write_bytes(b"old")
        exe = self.tmp / "setup.exe"
        exe.write_bytes(b"MZ synthetic")

        class FakeProcess:
            def __init__(self, *args, **kwargs):
                pass

            def wait(self, timeout=None):
                path.write_bytes(b"new")
                return 0

        plan = {
            "token": "a" * 32, "source": str(exe), "exe_path": str(exe),
            "exe_sha256": sha(exe.read_bytes()), "source_sha256": sha(exe.read_bytes()),
            "readme": "", "readme_name": "", "detected": {"name": "Vendor", "version": "1"},
            "license_required": False,
        }
        with patch.object(installer.subprocess, "Popen", FakeProcess):
            result = installer._commit_run_capture(self.store, plan, {"run_confirmed": True})
        self.assertEqual(result["status"], "installed")
        verify = installer.verify_mod(self.store, result["mod_id"])
        self.assertEqual(len(verify["files"]), 1)
        self.assertEqual(verify["files"][0]["status"], "ok")

    # -- CV-05 -----------------------------------------------------------
    def test_unavailable_library_roots_are_reported(self):
        self.store.set_setting("library_roots", json.dumps([str(self.tmp / "offline-share")]))
        result = library.discover(self.store, adopt=False)
        self.assertTrue(result["error"])
        self.assertTrue(result["warnings"])
        plan = installer.analyze(self.store, str(self.package("x.zip", {"Assets/A/B/x.bin": b"x"})))
        installer.commit(self.store, plan["token"], {})
        api = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        self.addCleanup(api.server_close)
        thread = threading.Thread(target=api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (api.shutdown(), thread.join(timeout=5)))
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=5)
        conn.request("POST", "/api/library/provide",
                     json.dumps({"asset_path": "Assets/A/B/x.bin"}),
                     {"Content-Type": "application/json", "X-TSC-Local": "1"})
        payload = json.loads(conn.getresponse().read())
        conn.close()
        self.assertTrue(payload["warnings"])
        self.assertEqual(payload["providers"], [])


if __name__ == "__main__":
    unittest.main()
