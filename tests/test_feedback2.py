"""Tests for post-Sprint-2 feedback: structure adoption, scenario-scoped missing, password packages."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tscmod import containers, installer, library, native_scanner, scanner
from tscmod.store import Store


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory(prefix="tsc-feedback-")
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

    def test_missing_asset_scopes_include_scenario_name_and_route_name(self):
        target = "Assets/Test/Mod/asset.bin"
        absent = "Assets/Test/Mod/absent.bin"
        (self.game / target).parent.mkdir(parents=True)
        (self.game / target).write_bytes(b"x")
        route = self.game / "Content" / "Routes" / "ROUTE1"
        (route / "Networks").mkdir(parents=True)
        (route / "Scenarios" / "SC1").mkdir(parents=True)
        (route / "RouteProperties.xml").write_text("<DisplayName>My Route</DisplayName>", encoding="utf-8")
        (route / "Networks" / "x.bin").write_text(
            "<cAbsoluteBlueprintID><Provider>Test</Provider><Product>Mod</Product><BlueprintID>asset</BlueprintID></cAbsoluteBlueprintID>",
            encoding="utf-8",
        )
        (route / "Scenarios" / "SC1" / "ScenarioProperties.xml").write_text("<DisplayName>Evening Express</DisplayName>", encoding="utf-8")
        (route / "Scenarios" / "SC1" / "s.bin").write_text(
            "<cAbsoluteBlueprintID><Provider>Test</Provider><Product>Mod</Product><BlueprintID>absent</BlueprintID></cAbsoluteBlueprintID>",
            encoding="utf-8",
        )
        native_scanner.scan_routes(self.store, str(self.game))
        overview = scanner.build_overview(self.store)
        missing = next(m for m in overview["missing"] if m["asset_path"] == absent)
        self.assertTrue(any(
            s["scenario_id"] == "SC1" and s["route_name"] == "My Route" and s["scope_name"] == "Scenario: Evening Express"
            for s in missing["scopes"]
        ))
        self.assertFalse(any(s["aggregate"] for s in missing["scopes"]))

    def test_structure_adoption_can_track_installed_files_without_archives(self):
        library_root = self.tmp / "Library"
        source = library_root / "payware" / "Old Payware"
        rel = "Assets/Studio/Pack/vehicle.bin"
        (source / "Assets" / "Studio" / "Pack").mkdir(parents=True)
        (source / rel).write_bytes(b"source bytes")
        (self.game / rel).parent.mkdir(parents=True)
        (self.game / rel).write_bytes(b"installed but different bytes")
        self.store.set_setting("library_roots", json.dumps([str(library_root)]))

        content_only = library.discover(self.store, adopt=False, match_mode="content")
        self.assertEqual(content_only["items"][0]["status"], "not-installed")
        preview = library.discover(self.store, adopt=False, match_mode="structure")
        self.assertEqual(preview["items"][0]["status"], "found")
        self.assertEqual(preview["items"][0]["path_only_files"], 1)
        adopted = library.discover(self.store, adopt=True, match_mode="structure", owned=True)
        self.assertEqual(adopted["adopted"], 1)
        mod = self.store.list_mods()[0]
        self.assertEqual(self.store.mod_files(mod["id"])[0]["state"], "installed")
        result = installer.uninstall(self.store, mod["id"])
        self.assertEqual(result["removed"], 1)
        self.assertFalse((self.game / rel).exists())

    def test_updating_owned_adopted_mod_backs_up_existing_bytes(self):
        library_root = self.tmp / "Library"
        source = library_root / "payware" / "Old Payware"
        rel = "Assets/Studio/Pack/vehicle.bin"
        (source / "Assets" / "Studio" / "Pack").mkdir(parents=True)
        (source / rel).write_bytes(b"source bytes")
        (self.game / rel).parent.mkdir(parents=True)
        (self.game / rel).write_bytes(b"installed unique bytes")
        self.store.set_setting("library_roots", json.dumps([str(library_root)]))
        library.discover(self.store, adopt=True, match_mode="structure", owned=True)
        mod = self.store.list_mods()[0]
        update = self.tmp / "update.zip"
        with zipfile.ZipFile(update, "w") as zf:
            zf.writestr(rel, b"new package bytes")
        plan = installer.analyze(self.store, str(update), overrides={"update_mod_id": mod["id"]})
        result = installer.commit(self.store, plan["token"], {"update_mod_id": mod["id"], "overwrite": True})
        self.assertEqual(result["status"], "installed")
        backups = self.store.backups(mod["id"])
        self.assertEqual(len(backups), 1)
        self.assertEqual((self.tmp / "data" / backups[0]["backup_rel"]).read_bytes(), b"installed unique bytes")

    def test_ui_settings_adopt_handler_and_modal_cancel(self):
        js = (Path(__file__).resolve().parent.parent / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("click('settings-library',()=>reviewLibrary())", js)
        self.assertNotIn("click('settings-library',reviewLibrary)", js)
        self.assertIn("modalCancel=()=>finish('')", js)
        self.assertRegex(js, r"function closeModal\(")

    def test_zip_extraction_receives_password_and_reports_encrypted_without_one(self):
        source = self.tmp / "encrypted.zip"
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr("Assets/A/B/file.bin", b"payload")
        # Simulate the encrypted flag on the central-directory entry by patching ZipInfo.
        with patch("tscmod.installer.extract_zip_to") as mocked:
            mocked.return_value = containers.ExtractResult(kind="zip", entries=[], error="This package is key/password protected.")
            with self.assertRaises(ValueError) as context:
                installer.analyze(self.store, str(source), overrides={"password": "TEST-KEY"})
            self.assertIn("password", str(context.exception).lower())
            self.assertEqual(mocked.call_args.kwargs.get("password"), "TEST-KEY")
        # 7-Zip command line includes the key when provided.
        with patch("tscmod.containers.subprocess.run") as run:
            run.return_value = type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
            containers._extract_7z(source, self.tmp / "out7z", "7z", password="TEST-KEY")
            self.assertIn("-pTEST-KEY", run.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
