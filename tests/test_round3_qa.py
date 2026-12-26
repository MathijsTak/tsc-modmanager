"""Round 3 QA checks on disposable synthetic data.

Covers structure-based library adoption, scenario-scoped missing assets,
password/key handling for ZIP and EXE previews, and the updated web UI.
No real installers, game files, or vendor keys are used.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tscmod import config, containers, installer, library, native_scanner, scanner
from tscmod.containers import Entry, ExtractResult
from tscmod.store import Store

WEB = Path(__file__).resolve().parents[1] / "web"


def blueprint(provider: str, product: str, blueprint_id: str) -> str:
    return (
        "<cBlueprintLibrary><cAbsoluteBlueprintID>"
        f"<Provider>{provider}</Provider><Product>{product}</Product>"
        f"<BlueprintID>{blueprint_id}</BlueprintID>"
        "</cAbsoluteBlueprintID></cBlueprintLibrary>"
    )


class Round3Base(unittest.TestCase):
    def setUp(self):
        tmp_obj = tempfile.TemporaryDirectory(prefix="tsc-round3-qa-")
        self.addCleanup(tmp_obj.cleanup)
        self.tmp = Path(tmp_obj.name)
        self.game = self.tmp / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.tmp / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.tmp / "data" / "qa.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")
        self.store.set_setting("trash_on_uninstall", "1")
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.game))

    def write(self, path: Path, data) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path


class LibraryAdoptionTests(Round3Base):
    def _library_mod(self, rel: str, source_bytes: bytes, game_bytes: bytes) -> Path:
        library_root = self.tmp / "Library"
        source = library_root / "payware" / "Old Payware"
        self.write(source / rel, source_bytes)
        self.write(self.game / rel, game_bytes)
        self.store.set_setting("library_roots", json.dumps([str(library_root)]))
        return source

    def test_structure_match_preview_counts_owned_adopt_and_trash_uninstall(self):
        rel = "Assets/Studio/Pack/vehicle.bin"
        self._library_mod(rel, b"library source bytes", b"installed different bytes")

        content = library.discover(self.store, adopt=False, match_mode="content")
        self.assertEqual(content["items"][0]["status"], "not-installed")

        preview = library.discover(self.store, adopt=False, match_mode="structure")
        item = preview["items"][0]
        self.assertEqual(item["status"], "found")
        self.assertEqual(item["found_files"], 1)
        self.assertEqual(item["content_files"], 0)
        self.assertEqual(item["path_only_files"], 1)
        self.assertEqual(item["planned_files"], 1)

        adopted = library.discover(self.store, adopt=True, match_mode="structure", owned=True)
        self.assertEqual(adopted["adopted"], 1)
        mod = self.store.list_mods()[0]
        files = self.store.mod_files(mod["id"])
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["rel_path"], rel)
        self.assertEqual(files[0]["state"], "installed")

        result = installer.uninstall(self.store, mod["id"])
        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["errors"], [])
        self.assertFalse((self.game / rel).exists())
        trashed = list((config.trash_dir() / str(mod["id"])).rglob("vehicle.bin"))
        self.assertEqual(len(trashed), 1)
        self.assertEqual(trashed[0].read_bytes(), b"installed different bytes")

    def test_structure_adopt_without_ownership_keeps_preexisting_file(self):
        rel = "Assets/Studio/Pack/vehicle.bin"
        installed_bytes = b"installed different bytes"
        self._library_mod(rel, b"library source bytes", installed_bytes)

        adopted = library.discover(self.store, adopt=True, match_mode="structure", owned=False)
        self.assertEqual(adopted["adopted"], 1)
        mod = self.store.list_mods()[0]
        files = self.store.mod_files(mod["id"])
        self.assertEqual(files[0]["state"], "preexisting")

        result = installer.uninstall(self.store, mod["id"])
        self.assertEqual(result["removed"], 0)
        self.assertEqual(result["errors"], [])
        self.assertTrue((self.game / rel).is_file())
        self.assertEqual((self.game / rel).read_bytes(), installed_bytes)

    def test_content_mode_still_requires_identical_bytes(self):
        rel = "Assets/Studio/Pack/vehicle.bin"
        self._library_mod(rel, b"same bytes", b"same bytes")

        preview = library.discover(self.store, adopt=False, match_mode="content")
        item = preview["items"][0]
        self.assertEqual(item["status"], "found")
        self.assertEqual(item["found_files"], 1)
        self.assertEqual(item["content_files"], 1)
        self.assertEqual(item["path_only_files"], 0)

        adopted = library.discover(self.store, adopt=True, match_mode="content", owned=True)
        self.assertEqual(adopted["adopted"], 1)
        mod = self.store.list_mods()[0]
        self.assertEqual(self.store.mod_files(mod["id"])[0]["state"], "installed")


class MissingScenarioScopeTests(Round3Base):
    def setUp(self):
        super().setUp()
        self.present = "Assets/Test/Mod/asset.bin"
        self.route_missing = "Assets/Test/Mod/route_missing.bin"
        self.sc1_a = "Assets/Test/Mod/sc1_a.bin"
        self.sc1_b = "Assets/Test/Mod/sc1_b.bin"
        self.write(self.game / self.present, b"present")
        route = self.game / "Content" / "Routes" / "ROUTE1"
        self.write(
            route / "RouteProperties.xml",
            "<cRouteProperties><DisplayName>Alpha Valley</DisplayName></cRouteProperties>",
        )
        self.write(route / "Networks" / "tracks.bin", blueprint("Test", "Mod", "route_missing"))
        sc1 = route / "Scenarios" / "SC1"
        self.write(
            sc1 / "ScenarioProperties.xml",
            "<cScenarioProperties><DisplayName>Morning Express</DisplayName>"
            "<ScenarioClass>Standard</ScenarioClass></cScenarioProperties>",
        )
        self.write(
            sc1 / "data.bin",
            blueprint("Test", "Mod", "asset") + blueprint("Test", "Mod", "sc1_a") + blueprint("Test", "Mod", "sc1_b"),
        )
        result = native_scanner.scan_routes(self.store, str(self.game))
        self.assertEqual((result["routes"], result["scenarios"]), (1, 1))

    def test_route_and_scenario_names_are_rendered_in_missing_scopes(self):
        overview = scanner.build_overview(self.store)
        missing = {m["asset_path"]: m for m in overview["missing"]}
        self.assertEqual(set(missing), {self.route_missing, self.sc1_a, self.sc1_b})

        route_scope = missing[self.route_missing]["scopes"]
        self.assertEqual(len(route_scope), 1)
        self.assertEqual(route_scope[0]["route_id"], "ROUTE1")
        self.assertEqual(route_scope[0]["route_name"], "Alpha Valley")
        self.assertEqual(route_scope[0]["scope_name"], "Route: Alpha Valley")
        self.assertEqual(route_scope[0]["scenario_id"], "")

        for asset in (self.sc1_a, self.sc1_b):
            scopes = missing[asset]["scopes"]
            self.assertEqual(len(scopes), 1, scopes)
            self.assertEqual(scopes[0]["route_name"], "Alpha Valley")
            self.assertEqual(scopes[0]["scenario_id"], "SC1")
            self.assertEqual(scopes[0]["scope_name"], "Scenario: Morning Express")

    def test_missing_assets_group_by_scenario_evidence(self):
        overview = scanner.build_overview(self.store)
        groups: dict[tuple[str, str], set[str]] = {}
        for row in overview["missing"]:
            for scope in row["scopes"]:
                if scope["scenario_id"]:
                    groups.setdefault((scope["route_id"], scope["scenario_id"]), set()).add(row["asset_path"])
        self.assertEqual(groups, {("ROUTE1", "SC1"): {self.sc1_a, self.sc1_b}})

    def test_aggregate_scan_is_suppressed_when_detailed_scans_exist(self):
        scans = self.store.list_scans()
        self.assertEqual({s["kind"] for s in scans}, {0, 1, 2})
        overview = scanner.build_overview(self.store)
        self.assertEqual(len(overview["routes"]), 1)
        route = overview["routes"][0]
        self.assertEqual(route["name"], "Alpha Valley")
        self.assertEqual(route["missing_count"], 3)
        self.assertEqual(overview["asset_count"], 4)
        for row in overview["missing"]:
            self.assertFalse(any(scope["aggregate"] for scope in row["scopes"]))
            self.assertEqual(row["ref_count"], 1)
        detail = scanner.route_detail(self.store, "ROUTE1")
        self.assertEqual(detail["name"], "Alpha Valley")
        self.assertEqual(set(detail["missing_assets"]), {self.route_missing, self.sc1_a, self.sc1_b})
        self.assertFalse(any(row["aggregate"] for row in detail["rows"]))
        self.assertNotIn("All scenarios", {row["kind_label"] for row in detail["rows"]})


class PasswordKeyFlowTests(Round3Base):
    def _zip(self, name: str = "package.zip") -> Path:
        path = self.tmp / name
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("Assets/A/B/file.bin", b"payload")
        return path

    def _exe(self, name: str = "setup.exe") -> Path:
        path = self.tmp / name
        path.write_bytes(b"MZ" + b"\x00" * 32)
        return path

    def test_analyze_zip_forwards_password_and_encrypted_errors_are_clear(self):
        source = self._zip()
        with patch("tscmod.installer.extract_zip_to") as mocked:
            mocked.return_value = ExtractResult(
                kind="zip", error="This package is key/password protected. Enter the vendor key and analyse again."
            )
            with self.assertRaises(ValueError) as context:
                installer.analyze(self.store, str(source), overrides={"password": "TEST-KEY"})
            self.assertIn("password", str(context.exception).lower())
            self.assertEqual(mocked.call_args.kwargs.get("password"), "TEST-KEY")

        class FakeZip:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def infolist(self):
                info = zipfile.ZipInfo("Assets/A/B/x.bin")
                info.external_attr = 0
                info.flag_bits = 1
                info.file_size = 7
                return [info]

            def open(self, info, pwd=None):
                raise RuntimeError("Bad password")

        with patch.object(containers.zipfile, "ZipFile", FakeZip):
            no_key = containers.extract_zip_to(source, self.tmp / "out-no-key")
            self.assertIsNotNone(no_key.error)
            self.assertIn("key/password protected", no_key.error.lower())
            bad_key = containers.extract_zip_to(source, self.tmp / "out-bad-key", password="WRONG")
            self.assertIsNotNone(bad_key.error)
            self.assertIn("incorrect key/password", bad_key.error.lower())

    def test_exe_with_7z_payload_builds_exe_unpacked_plan_without_storing_key(self):
        source = self._exe()
        password = "TOP-SECRET-KEY"
        payload = self.write(self.tmp / "payload" / "Assets" / "Studio" / "Pack" / "payload.bin", b"payload bytes")
        entry = Entry(rel="Assets/Studio/Pack/payload.bin", src=str(payload), size=payload.stat().st_size)
        with patch("tscmod.config.find_sevenzip", return_value="7z"), \
             patch("tscmod.installer.extract_exe_with_7z") as mocked:
            mocked.return_value = ExtractResult(kind="exe-unpacked", entries=[entry])
            plan = installer.analyze(self.store, str(source), overrides={"password": password})
        self.addCleanup(installer.discard_plan, plan["token"])
        self.assertEqual(plan["source_type"], "exe-unpacked")
        self.assertFalse(plan["needs_run"])
        self.assertTrue(any("not stored" in warning.casefold() for warning in plan["warnings"]))
        self.assertEqual(mocked.call_args.kwargs.get("password"), password)
        self.assertEqual(plan["file_count"], 1)
        self.assertEqual(plan["files"][0]["target"], "Assets/Studio/Pack/payload.bin")
        self.assertNotIn(password, json.dumps(plan))
        plan_file = config.staging_dir() / plan["token"] / "plan.json"
        self.assertNotIn(password, plan_file.read_text(encoding="utf-8"))
        self.assertEqual(installer.load_plan(plan["token"])["source_type"], "exe-unpacked")

    def test_exe_without_7z_falls_back_to_needs_run(self):
        source = self._exe()
        with patch("tscmod.config.find_sevenzip", return_value=None):
            plan = installer.analyze(self.store, str(source), overrides={"password": "UNUSED"})
        self.addCleanup(installer.discard_plan, plan["token"])
        self.assertTrue(plan["needs_run"])
        self.assertEqual(plan["source_type"], "exe")
        self.assertEqual(plan["exe_path"], str(source.resolve()))
        self.assertTrue(any("7-zip" in warning.casefold() for warning in plan["warnings"]))

    def test_7z_command_includes_password_and_maps_password_errors(self):
        source = self._zip("archive.7z")
        dest = self.tmp / "out7z"
        good = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch("tscmod.containers.subprocess.run", return_value=good) as run:
            result = containers._extract_7z(source, dest, "7z", password="KEY123")
        self.assertIsNone(result.error)
        command = run.call_args[0][0]
        self.assertEqual(command[:3], ["7z", "x", "-y"])
        self.assertIn(f"-o{dest}", command)
        self.assertIn("-pKEY123", command)
        self.assertEqual(command[-1], str(source))

        wrong = types.SimpleNamespace(returncode=2, stdout="", stderr="ERROR: Wrong password")
        with patch("tscmod.containers.subprocess.run", return_value=wrong):
            with_key = containers._extract_7z(source, self.tmp / "wrong-key", "7z", password="KEY123")
            without_key = containers._extract_7z(source, self.tmp / "no-key", "7z")
        self.assertEqual(with_key.error, "Incorrect key/password for this package.")
        self.assertIn("key/password protected", without_key.error.lower())

        generic = types.SimpleNamespace(returncode=2, stdout="", stderr="ERROR: Data Error")
        with patch("tscmod.containers.subprocess.run", return_value=generic):
            failed = containers._extract_7z(source, self.tmp / "generic-error", "7z")
        self.assertEqual(failed.error, "7-Zip could not extract: ERROR: Data Error")


class UiDomAssertionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.js = (WEB / "app.js").read_text(encoding="utf-8")

    def test_update_tab_and_section_are_removed(self):
        self.assertNotIn('data-tab="updates"', self.html)
        self.assertNotIn('id="tab-updates"', self.html)
        self.assertNotIn('id="updates-body"', self.html)
        self.assertNotRegex(self.html, r">\s*Updates\s*<")
        self.assertNotIn("updates:['", self.js)

    def test_missing_scenario_filter_and_group_table_are_present(self):
        self.assertIn('id="missing-scenario-filter"', self.html)
        self.assertIn('id="missing-scenario-body"', self.html)
        self.assertIn('id="missing-scenario-empty"', self.html)
        self.assertIn("Missing by scenario", self.html)
        self.assertIn("renderMissingScenarios", self.js)
        self.assertIn("missing-scenario-body", self.js)
        self.assertIn("missingScenarioFilter", self.js)

    def test_routes_rows_carry_data_act_route_and_action_accepts_non_buttons(self):
        self.assertRegex(
            self.js,
            r'<tr[^>]*data-act="route"[^>]*data-id="\$\{esc\(r\.route_id\)\}"',
        )
        self.assertIn("action('routes-body'", self.js)
        match = re.search(r"function action\(id, fn\)\{(.*?)\n\}", self.js, re.DOTALL)
        self.assertIsNotNone(match)
        body = match.group(1)
        self.assertIn("closest('[data-act]')", body)
        self.assertNotIn("tagName", body)
        self.assertNotIn("closest('button", body)

    def test_referenced_by_and_scopes_rendering_uses_route_names(self):
        self.assertIn("s.route_name||s.route_id", self.js)
        self.assertIn("`${s.route_name||s.route_id} — all scenarios (scenario unknown)`", self.js)
        self.assertIn("esc(x.route_name)", self.js)
        self.assertIn("scopeLabel(s)", self.js)
        self.assertIn("missing-scenario-body", self.js)
        self.assertIn("route_name:s.route_name||s.route_id", self.js)

    def test_preview_password_input_and_prompt_logic_are_present(self):
        input_match = re.search(r'<input[^>]*id="install-password"[^>]*>', self.html)
        self.assertIsNotNone(input_match)
        self.assertIn('type="password"', input_match.group(0))
        self.assertIn('autocomplete="off"', input_match.group(0))
        self.assertIn("typed=val('install-password')", self.js)
        self.assertIn("{password:typed}", self.js)
        self.assertRegex(self.js, r"/key\|password\|encrypt/i\.test\(e\.message\)")
        self.assertIn("askKey(e.message)", self.js)
        self.assertIn(
            'id="key-prompt-input" type="password" autocomplete="off"', self.js
        )
        self.assertNotIn("prompt(", self.js)


if __name__ == "__main__":
    unittest.main()
