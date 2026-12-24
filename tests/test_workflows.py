"""Sprint 1 workflows using a disposable RailWorks tree and real SQLite."""
from __future__ import annotations

import hashlib
import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tscmod import installer, library, scanner
from tscmod.server import serve
from tscmod.store import Store


ASSET = "Assets/Atelier/Trains/RailVehicles/Café [v2] (NL) – couchette.bin"
OBSOLETE = "Assets/Atelier/Trains/RailVehicles/Old.bin"
ADDED = "Assets/Atelier/Trains/RailVehicles/New.bin"
UNTRACKED = "Assets/Atelier/Trains/RailVehicles/User.bin"
ROUTE_ID = "12345678-1234-1234-1234-123456789abc"


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-workflow-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        self.data = self.temp / "Manager data"
        self.game = self.temp / "Fake RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        self.sources = self.temp / "Packages"
        self.sources.mkdir()
        env = patch.dict("os.environ", {"TSCMM_DATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.data / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))
        self.store.set_setting("max_retries", "0")
        self.store.set_setting("retry_delay", "0")
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.game))

    def file(self, root: Path, rel: str, data: bytes) -> Path:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def archive(self, path: Path, members: dict[str, bytes]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for member, payload in members.items():
                archive.writestr(member, payload)
        return path

    def package(self, filename: str, members: dict[str, bytes]) -> Path:
        return self.archive(self.sources / filename, members)

    def install(self, source: Path, **overrides) -> dict:
        plan = installer.analyze(self.store, str(source))
        result = installer.commit(self.store, plan["token"], overrides)
        self.assertEqual(result["failed"], [], result.get("log"))
        return result

    def tracked(self, mod_id: int) -> dict:
        return {row["rel_path"]: row for row in self.store.mod_files(mod_id)}

    def game_snapshot(self) -> dict:
        return {
            p.relative_to(self.game).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            if p.is_file() else None
            for p in self.game.rglob("*")
        }

    def registry_snapshot(self) -> dict:
        # Read the actual persisted rows via a separate SQLite connection.
        with closing(sqlite3.connect(self.store.path)) as conn:
            return {
                table: conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in ("mods", "mod_files", "backups", "settings", "activity")
            }

    def start_api(self):
        api = serve(port=0, host="127.0.0.1", db_path=str(self.store.path))
        self.addCleanup(api.server_close)
        thread = threading.Thread(target=api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()

        def stop():
            api.shutdown()
            thread.join(timeout=5)

        self.addCleanup(stop)
        return api.server_port

    def request(self, port: int, method: str, path: str, data=None, *, status=200) -> dict:
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as client:
            body = None if data is None else json.dumps(data).encode("utf-8")
            client.request(method, path, body, {"Content-Type": "application/json", "X-TSC-Local": "1"})
            with client.getresponse() as response:
                raw = response.read()
                self.assertEqual(response.status, status, raw.decode("utf-8", errors="replace"))
        return json.loads(raw)

    def test_accented_zip_with_wrapper_script_and_nested_package(self):
        payload = b"synthetic accented vehicle"
        inner_name = "Véhicule [v2] (NL).rwp"
        inner = self.package(inner_name, {ASSET: payload})
        wrapper = "Démo [pack]/Install Café.bat"
        # This is data only. The workflow must never invoke the wrapper.
        wrapper_bytes = b"@echo off\r\nrem synthetic wrapper; not run by this test\r\n"
        outer = self.package("Café [v2] (NL) – route pack.zip", {
            f"Démo [pack]/{inner_name}": inner.read_bytes(),
            wrapper: wrapper_bytes,
        })
        with zipfile.ZipFile(outer) as archive:
            self.assertEqual(set(archive.namelist()), {f"Démo [pack]/{inner_name}", wrapper})
            self.assertEqual(archive.read(wrapper), wrapper_bytes)
            self.assertEqual(archive.read(f"Démo [pack]/{inner_name}"), inner.read_bytes())
        plan = installer.analyze(self.store, str(outer))
        self.assertEqual(plan["nested_depth"], 1)
        self.assertEqual(plan["source_type"], "rwp")
        self.assertFalse(plan["needs_run"])
        self.assertEqual({f["target"] for f in plan["files"]}, {ASSET})
        self.assertIn("Café", plan["detected"]["name"])
        with patch("subprocess.Popen", side_effect=AssertionError("packages must not launch processes")):
            result = installer.commit(self.store, plan["token"])
        self.assertEqual(result["failed"], [])
        self.assertEqual((self.game / ASSET).read_bytes(), payload)
        self.assertEqual(set(self.tracked(result["mod_id"])), {ASSET})
        self.assertEqual(list(self.game.rglob("*.bat")), [])
        self.assertFalse((self.data / "staging" / plan["token"]).exists())
        self.assertEqual(outer.suffix, ".zip")
        self.assertTrue(outer.is_file())

    def test_zip_rwp_rdp_and_folder_lifecycle(self):
        for extension in ("zip", "rwp", "rdp", "folder"):
            with self.subTest(extension=extension):
                payload = f"synthetic {extension}".encode("ascii")
                name = f"Café {extension} [v1.2] (NL)"
                if extension == "folder":
                    source = self.sources / name
                    self.file(source, f"RailWorks/{ASSET}", payload)
                else:
                    source = self.package(f"{name}.{extension}", {f"RailWorks/{ASSET}": payload})
                    self.assertEqual(source.suffix, f".{extension}")
                    self.assertTrue(zipfile.is_zipfile(source))
                    with zipfile.ZipFile(source) as archive:
                        self.assertEqual(archive.read(f"RailWorks/{ASSET}"), payload)
                plan = installer.analyze(self.store, str(source))
                self.assertEqual(plan["source_type"], extension)
                self.assertEqual(plan["file_count"], 1)
                self.assertEqual(plan["files"][0]["target"], ASSET)
                self.assertEqual(plan["detected"]["provider"], "Atelier")
                self.assertEqual(plan["detected"]["product"], "Trains")
                self.assertEqual(plan["detected"]["version"], "1.2")
                self.assertEqual(plan["detected"]["category"], "freeware")
                result = installer.commit(self.store, plan["token"])
                mod_id = result["mod_id"]
                self.assertEqual((result["copied"], result["failed"]), (1, []))
                self.assertEqual((self.game / ASSET).read_bytes(), payload)
                self.assertEqual(self.tracked(mod_id)[ASSET]["sha256"], digest(payload))
                self.assertEqual(installer.verify_mod(self.store, mod_id)["ok"], 1)
                removed = installer.uninstall(self.store, mod_id)
                self.assertEqual((removed["removed"], removed["errors"]), (1, []))
                self.assertFalse((self.game / ASSET).exists())
                self.assertEqual(self.store.list_mods(), [])
                self.assertFalse((self.data / "staging" / plan["token"]).exists())

    def test_preview_and_discard_do_not_mutate_railworks_or_registry(self):
        original = self.package("Café v1.0.zip", {ASSET: b"original"})
        mod_id = self.install(original)["mod_id"]
        self.file(self.game, UNTRACKED, b"user data")
        candidate = self.package("Café v2.0.zip", {ASSET: b"replacement", ADDED: b"new"})
        before = self.game_snapshot(), self.registry_snapshot()
        plan = installer.analyze(self.store, str(candidate))
        self.assertEqual((self.game_snapshot(), self.registry_snapshot()), before)
        files = {entry["target"]: entry for entry in plan["files"]}
        self.assertTrue(files[ASSET]["conflict"]["exists"])
        self.assertEqual(files[ASSET]["conflict"]["owner_mod_id"], mod_id)
        self.assertFalse(files[ADDED]["conflict"]["exists"])
        self.assertEqual(installer.load_plan(plan["token"])["token"], plan["token"])
        installer.discard_plan(plan["token"])
        with self.assertRaises(FileNotFoundError):
            installer.load_plan(plan["token"])
        self.assertEqual((self.game_snapshot(), self.registry_snapshot()), before)

    def test_default_install_skips_existing_different_bytes(self):
        original = self.package("Original.zip", {ASSET: b"already installed"})
        original_id = self.install(original, name="Café pack")["mod_id"]
        candidate = self.package("Candidate.zip", {ASSET: b"not approved", ADDED: b"new file"})
        plan = installer.analyze(self.store, str(candidate))
        result = installer.commit(self.store, plan["token"], {"name": "Café pack"})
        self.assertEqual((result["copied"], result["skipped"]), (1, 1), result["log"])
        self.assertEqual({row["target"]: row["status"] for row in result["files"]}[ASSET], "SKIPPED_EXISTING")
        self.assertEqual((self.game / ASSET).read_bytes(), b"already installed")
        self.assertEqual((self.game / ADDED).read_bytes(), b"new file")
        self.assertFalse(self.store.backups(result["mod_id"]))
        self.assertEqual(self.tracked(original_id)[ASSET]["state"], "installed")
        self.assertEqual(self.tracked(original_id)[ASSET]["sha256"], digest(b"already installed"))

    def test_reinstall_same_package_does_not_register_duplicate_mod(self):
        source = self.package("Repeat Café.zip", {ASSET: b"same archive"})
        first = self.install(source)
        self.install(source)
        self.assertEqual([row["id"] for row in self.store.list_mods()], [first["mod_id"]])
        self.assertEqual((self.game / ASSET).read_bytes(), b"same archive")
        self.assertEqual(self.tracked(first["mod_id"])[ASSET]["state"], "installed")

    def test_approved_overwrite_and_uninstall_restore_unmanaged_file(self):
        original = self.file(self.game, ASSET, b"original unmanaged file")
        user_file = self.file(self.game, UNTRACKED, b"user data")
        replacement = self.package("Replacement.zip", {ASSET: b"replacement", ADDED: b"new"})
        result = self.install(replacement, overwrite=True)
        mod_id = result["mod_id"]
        self.assertEqual((result["copied"], result["skipped"]), (2, 0))
        self.assertEqual((self.game / ASSET).read_bytes(), b"replacement")
        (backup,) = self.store.backups(mod_id)
        self.assertEqual(backup["rel_path"], ASSET)
        self.assertIsNone(backup["previous_mod_id"])
        self.assertEqual(backup["sha256"], digest(b"original unmanaged file"))
        backup_path = self.data / backup["backup_rel"]
        self.assertEqual(backup_path.read_bytes(), b"original unmanaged file")
        removed = installer.uninstall(self.store, mod_id)
        self.assertEqual((removed["restored"], removed["removed"], removed["errors"]), (1, 2, []))
        self.assertEqual(original.read_bytes(), b"original unmanaged file")
        self.assertFalse((self.game / ADDED).exists())
        self.assertEqual(user_file.read_bytes(), b"user data")
        self.assertEqual(self.store.list_mods(), [])
        self.assertEqual(self.tracked(mod_id), {})
        self.assertEqual(self.store.backups(mod_id), [])
        self.assertEqual(list((self.data / "staging").iterdir()), [])
        self.assertEqual(list(self.data.rglob("*.zip")), [])
        self.assertTrue(replacement.is_file())

    def test_uninstall_preserves_locally_edited_file_and_backup(self):
        target = self.file(self.game, ASSET, b"original unmanaged file")
        source = self.package("Replacement.zip", {ASSET: b"replacement"})
        mod_id = self.install(source, overwrite=True)["mod_id"]
        target.write_bytes(b"local edit after install")
        result = installer.uninstall(self.store, mod_id)
        self.assertEqual((result["removed"], result["restored"]), (0, 0))
        self.assertTrue(result["errors"] or result["skipped"])
        self.assertEqual(target.read_bytes(), b"local edit after install")
        self.assertEqual([m["id"] for m in self.store.list_mods()], [mod_id])
        (backup,) = self.store.backups(mod_id)
        self.assertEqual((self.data / backup["backup_rel"]).read_bytes(), b"original unmanaged file")

    def test_http_verify_reports_missing_and_modified_and_sets_partial(self):
        port = self.start_api()
        self.assertTrue(self.request(port, "GET", "/api/health")["ok"])
        source = self.package("Verify.zip", {ASSET: b"original", OBSOLETE: b"will disappear"})
        plan = self.request(port, "POST", "/api/install/preview", {"source": str(source)})["plan"]
        self.assertFalse((self.game / ASSET).exists())
        result = self.request(port, "POST", "/api/install/commit", {"token": plan["token"]})["result"]
        mod_id = result["mod_id"]
        endpoint = f"/api/mods/{mod_id}/verify"
        verified = self.request(port, "POST", endpoint, {})["result"]
        self.assertEqual((verified["ok"], verified["missing"], verified["modified"]), (2, 0, 0))
        self.file(self.game, ASSET, b"edited")
        (self.game / OBSOLETE).unlink()
        verified = self.request(port, "POST", endpoint, {})["result"]
        self.assertEqual((verified["ok"], verified["missing"], verified["modified"]), (0, 1, 1))
        self.assertEqual({f["rel_path"]: f["status"] for f in verified["files"]}, {
            ASSET: "modified", OBSOLETE: "missing",
        })
        self.assertEqual(self.store.get_mod(mod_id)["status"], "partial")

    def test_manifest_and_local_update_keep_id_hashes_and_original_backup(self):
        base = self.file(self.game, ASSET, b"base game")
        v1 = self.package("Café [v1.2].zip", {ASSET: b"v1 changed", OBSOLETE: b"old"})
        mod_id = self.install(v1, overwrite=True)["mod_id"]
        self.assertEqual(self.store.get_mod(mod_id)["source_sha256"], digest(v1.read_bytes()))
        self.assertEqual(self.tracked(mod_id)[ASSET]["sha256"], digest(b"v1 changed"))
        self.assertEqual(self.store.get_mod(mod_id)["version"], "1.2")
        v2 = self.package("Café [v1.10].rdp", {ASSET: b"v2 changed", ADDED: b"added"})
        v2_sha = digest(v2.read_bytes())
        manifest = self.file(self.temp, "updates.json", json.dumps({"mods": [
            {"provider": "Atelier", "product": "Trains", "version": "1.1"},
            {"provider": "Atelier", "product": "Trains", "version": "1.2"},
            {"provider": "Atelier", "product": "Trains", "version": "1.10", "sha256": v2_sha},
        ]}).encode("utf-8"))
        port = self.start_api()
        checked = self.request(port, "POST", "/api/updates/check", {"manifest_path": str(manifest)})
        self.assertEqual(checked["checked"], 3)
        (available,) = checked["available"]
        self.assertEqual((available["mod_id"], available["installed_version"],
                          available["available_version"], available["sha256"]),
                         (mod_id, "1.2", "1.10", v2_sha))
        self.assertEqual([row["mod_id"] for row in self.store.list_updates()], [mod_id])
        # Selecting the wrong existing package must fail before copying anything.
        snapshot = self.game_snapshot()
        old_mod = self.store.get_mod(mod_id)
        rejected = self.request(port, "POST", "/api/install/preview", {
            "source": str(v1), "expected_sha256": available["sha256"],
        }, status=400)
        self.assertIn("checksum", rejected["error"].lower())
        self.assertEqual(self.game_snapshot(), snapshot)
        self.assertEqual(self.store.get_mod(mod_id), old_mod)
        self.assertEqual(installer.verify_mod(self.store, mod_id)["ok"], 2)
        plan = self.request(port, "POST", "/api/install/preview", {
            "source": str(v2), "expected_sha256": available["sha256"],
        })["plan"]
        result = self.request(port, "POST", "/api/install/commit", {
            "token": plan["token"], "update_mod_id": mod_id, "overwrite": True,
            "name": old_mod["name"], "version": available["available_version"],
        })["result"]
        self.assertEqual((result["mod_id"], result["removed_old"], result["failed"]), (mod_id, 1, []))
        self.assertEqual([row["id"] for row in self.store.list_mods()], [mod_id])
        updated = self.store.get_mod(mod_id)
        self.assertEqual((updated["version"], updated["source_sha256"], updated["file_count"]), ("1.10", v2_sha, 2))
        self.assertEqual(base.read_bytes(), b"v2 changed")
        self.assertEqual((self.game / ADDED).read_bytes(), b"added")
        self.assertFalse((self.game / OBSOLETE).exists())
        self.assertEqual({path: row["sha256"] for path, row in self.tracked(mod_id).items()}, {
            ASSET: digest(b"v2 changed"), ADDED: digest(b"added"),
        })
        (backup,) = self.store.backups(mod_id)
        self.assertEqual((self.data / backup["backup_rel"]).read_bytes(), b"base game")
        self.assertEqual(installer.verify_mod(self.store, mod_id)["ok"], 2)
        self.assertEqual(installer.uninstall(self.store, mod_id)["restored"], 1)
        self.assertEqual(base.read_bytes(), b"base game")
        self.assertEqual(self.store.backups(mod_id), [])
        self.assertEqual(list((self.data / "staging").iterdir()), [])

    def scanner_state(self, packed: str, absent: str) -> Path:
        def usage(path: str, missing: bool) -> dict:
            _, provider, product, blueprint = path.split("/", 3)
            return {
                "IsMissing": missing,
                "AssetRelativePath": path.replace("/", "\\"),
                "Provider": provider,
                "Product": product,
                "BlueprintId": blueprint,
                "ReferenceCount": 2,
            }

        state = {
            "RailWorksFolder": str(self.game),
            "ScanHistory": [{
                "ScannedAt": "2026-01-01T09:00:00+00:00",
                "Kind": 0, "RouteId": ROUTE_ID, "ScenarioId": None,
                "ScopeName": "Route Démo", "FilesInspected": 1, "ReferencesFound": 6,
                "Assets": [usage(ASSET, False), usage(packed, True), usage(absent, True)],
                "MissingAssets": [
                    {k: v for k, v in usage(path, True).items() if k not in {"IsMissing", "ReferenceCount"}}
                    | {"ReferencedBy": "Networks/Tracks.bin"}
                    for path in (packed, absent)
                ],
                "Warnings": [], "ScenarioResults": [],
            }],
        }
        return self.file(self.temp, "state.json", json.dumps(state, ensure_ascii=False).encode("utf-8"))

    def test_scanner_import_is_idempotent_and_detects_ap_dependency(self):
        packed = "Assets/Studio/Pack/RailVehicles/Étoile.bin"
        absent = "Assets/Missing/Vendor/RailVehicles/Absent.bin"
        self.file(self.game, ASSET, b"loose asset")
        state = self.scanner_state(packed, absent)
        for _ in range(2):
            imported = scanner.import_scanner_state(self.store, str(state))
            self.assertEqual((imported["scans"], imported["assets"]), (1, 3))
            (scan,) = self.store.list_scans()
            self.assertEqual(scan["route_id"], ROUTE_ID)
            self.assertEqual(len(self.store.scan_assets(scan["id"])), 3)
        initial = scanner.route_detail(self.store, ROUTE_ID)
        self.assertEqual(set(initial["missing_assets"]), {packed, absent})
        self.assertEqual(initial["asset_count"], 3)
        self.assertFalse(initial["runnable"])
        archive_source = self.archive(self.sources / "Packed rolling stock" / "Assets/Studio/Pack/Stock.ap", {
            "RailVehicles/Étoile.bin": b"inside AP only",
        })
        mod_id = self.install(self.sources / "Packed rolling stock")["mod_id"]
        installed_ap = self.game / "Assets/Studio/Pack/Stock.ap"
        self.assertEqual(installed_ap.read_bytes(), archive_source.read_bytes())
        self.assertFalse((self.game / packed).exists())
        overview = scanner.build_overview(self.store)
        (route,) = overview["routes"]
        (still_missing,) = overview["missing"]
        self.assertEqual(route["missing_count"], 1)
        self.assertEqual(route["mod_ids"], [mod_id])
        self.assertEqual((still_missing["asset_path"], still_missing["provider"]), (absent, "Missing"))
        details = scanner.route_detail(self.store, ROUTE_ID)
        states = {row["asset_path"]: row["state"] for row in details["rows"]}
        self.assertEqual(states, {ASSET: "unmanaged", packed: "ok", absent: "missing"})
        self.assertEqual(next(row for row in details["rows"] if row["asset_path"] == packed)["owner_mod_id"], mod_id)
        self.assertEqual(overview["mods"][0]["dependents"], [{"route_id": ROUTE_ID, "scenario_id": "", "aggregate": False, "scope": "Route"}])
        installer.uninstall(self.store, mod_id)
        self.assertEqual(set(scanner.route_detail(self.store, ROUTE_ID)["missing_assets"]), {packed, absent})

    def test_library_preview_adoption_rescan_and_provider_lookup(self):
        library_root = self.temp / "Library"
        installed_source = library_root / "payware" / "Café stock"
        available_source = library_root / "freeware" / "Missing stock"
        self.file(installed_source, ASSET, b"manual installed copy")
        candidate = self.file(available_source, ADDED, b"potential fix")
        self.file(self.game, ASSET, b"manual installed copy")
        self.file(self.game, ADDED, b"same path, different bytes")
        self.store.set_setting("library_roots", json.dumps([str(library_root)]))
        game_before = self.game_snapshot()
        preview = library.discover(self.store, adopt=False)
        self.assertEqual(preview["adopted"], 0)
        self.assertEqual(self.store.list_mods(), [])
        self.assertEqual({Path(item["folder"]): item["status"] for item in preview["items"]}, {
            installed_source: "found", available_source: "not-installed",
        })
        adopted = library.discover(self.store, adopt=True)
        self.assertEqual((adopted["found"], adopted["adopted"]), (2, 1))
        (mod,) = self.store.list_mods()
        self.assertEqual((mod["status"], mod["category"], mod["source_path"]), ("manual", "payware", str(installed_source)))
        self.assertEqual(self.tracked(mod["id"])[ASSET]["sha256"], digest(b"manual installed copy"))
        self.assertEqual(installer.verify_mod(self.store, mod["id"])["ok"], 1)
        repeat = library.discover(self.store, adopt=True)
        self.assertEqual(repeat["adopted"], 0)
        self.assertEqual({Path(item["folder"]): item["status"] for item in repeat["items"]}, {
            installed_source: "already-tracked", available_source: "not-installed",
        })
        self.assertEqual([row["id"] for row in self.store.list_mods()], [mod["id"]])
        (provider,) = scanner.find_library_providers(self.store, ADDED)
        self.assertEqual((provider["kind"], Path(provider["path"])), ("file", candidate))
        self.assertEqual(self.game_snapshot(), game_before)
        self.assertEqual(installer.uninstall(self.store, mod["id"])["removed"], 0)
        self.assertEqual(self.game_snapshot(), game_before)


if __name__ == "__main__":
    unittest.main()
