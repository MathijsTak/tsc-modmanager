"""S8 route API contract: asset_groups[].{group_id,kind,state,label,owner_mod_ids,
owner_mod_names,asset_count,route_count,dependent_count,rows}; separate
route_detail.dependent_scopes; rows have evidence_state, presence, scope_type,
owner_mod_ids, owner_mod_names and owner_evidence. Missing overview includes
owner_mod_ids and existing scopes (now with scope_type). See assertions below.
"""
from __future__ import annotations

import http.client
import json
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from tscmod import localisation, native_scanner, scanner
from tscmod.server import _job_snapshot, _start_scan_job, serve
from tscmod.store import Store


class RouteEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="tscmm-s8-evidence-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "synthetic"
        (self.root / "Assets").mkdir(parents=True)
        self.store = Store(self.base / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.root))
        self.addCleanup(scanner.ArchiveIndex.invalidate, str(self.root))

    def write(self, rel, text="fixture"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def mod(self, name, active=(), inactive=(), status="installed"):
        mod_id = self.store.create_mod(uid=name, name=name, provider="P", product="X", status=status)
        for path in active:
            self.store.add_mod_file(mod_id, path, "", 0)
        for path in inactive:
            self.store.add_mod_file(mod_id, path, "", 0, "removed")
        return mod_id

    def scan(self, route, kind, paths, scenario="", scope="", missing=False):
        self.store.replace_scan({
            "scan_key": f"{route}|{kind}|{scenario}", "kind": kind, "route_id": route,
            "scenario_id": scenario, "scope_name": scope,
            "assets": [{"asset_path": p, "provider": "P", "product": "X",
                        "is_missing": missing, "referenced_by": "fixture.xml"} for p in paths],
        })

    def import_history(self, *records):
        state = self.base / "state.json"
        state.write_text(json.dumps({"RailWorksFolder": str(self.root), "ScanHistory": records}),
                         encoding="utf-8")
        return scanner.import_scanner_state(self.store, str(state))

    def test_exact_groups_separate_ambiguous_unmanaged_missing_and_scope_facts(self):
        owned, shared, unmanaged, missing, damaged = [
            f"Assets/P/X/{name}.bin" for name in ("owned", "shared", "unmanaged", "missing", "damaged")
        ]
        for path in (owned, shared, unmanaged):
            self.write(path)
        alpha = self.mod("Alpha", (owned.lower().replace("/", "\\"), shared, damaged))
        beta = self.mod("Beta", (shared, damaged), (unmanaged,))
        self.mod("Removed", (unmanaged,), status="removed")
        self.mod("Similar provider / product", ("Assets/P/X/not-the-request.bin",))
        self.scan("R1", 0, (owned, shared, unmanaged, missing))
        self.scan("R1", 1, (owned, damaged), "S1", "Scenario: Night")
        self.scan("R1", 1, (shared,), "", "Scenario: unidentified legacy label")
        self.scan("R2", 2, (owned,), "", "All scenarios: Another Route")

        detail = scanner.route_detail(self.store, "r1")
        groups = {group["kind"]: group for group in detail["asset_groups"]}
        self.assertEqual(set(groups), {"owned", "ambiguous", "unmanaged", "missing"})
        self.assertEqual(len(detail["rows"]), 7)
        self.assertEqual(groups["owned"]["owner_mod_ids"], [alpha])
        self.assertEqual(groups["owned"]["asset_count"], 1)
        self.assertEqual(groups["owned"]["route_count"], 1)
        self.assertEqual(groups["owned"]["dependent_count"], 2)
        self.assertEqual(len(groups["owned"]["rows"]), 2)
        self.assertEqual(groups["ambiguous"]["owner_mod_ids"], [alpha, beta])
        self.assertEqual(groups["ambiguous"]["owner_mod_names"], ["Alpha", "Beta"])
        self.assertEqual(groups["unmanaged"]["rows"][0]["owner_mod_ids"], [])
        self.assertEqual(groups["unmanaged"]["rows"][0]["presence"], "present")
        self.assertEqual(groups["missing"]["asset_count"], 2)
        self.assertEqual({row["presence"] for row in groups["missing"]["rows"]}, {"missing"})
        self.assertEqual({row["asset_path"]: row["owner_mod_ids"] for row in groups["missing"]["rows"]},
                         {missing: [], damaged: [alpha, beta]})
        self.assertEqual({(scope["scope_type"], tuple(scope["owner_mod_ids"]))
                          for scope in detail["dependent_scopes"]},
                         {("route", (alpha, beta)), ("scenario", (alpha, beta)),
                          ("unknown_scenario", (alpha, beta))})
        aggregate = scanner.route_detail(self.store, "R2")
        self.assertEqual(aggregate["dependent_scopes"][0]["scope_type"], "aggregate")
        self.assertEqual(aggregate["dependent_scopes"][0]["scenario_id"], "")
        overview = scanner.build_overview(self.store)
        self.assertEqual(next(m for m in overview["missing"] if m["asset_path"] == damaged)
                         ["owner_mod_ids"], [alpha, beta])

    def test_unknown_presence_is_not_unmanaged_or_currently_missing(self):
        ref = "Assets/P/X/ref.bin"
        self.scan("R1", 0, (ref,), missing=False)
        self.scan("R2", 0, (ref,), missing=True)
        for route in ("R1", "R2"):
            detail = scanner.route_detail(self.store, route, root=str(self.base / "unavailable"))
            self.assertEqual(detail["asset_groups"][0]["kind"], "unknown")
            self.assertEqual(detail["rows"][0]["presence"], "unknown")
            self.assertEqual(detail["missing_count"], 0)
            self.assertEqual(detail["unknown_count"], 1)
        self.write("Assets/P/X/unreadable.ap", "not an archive")
        detail = scanner.route_detail(self.store, "R1")
        self.assertEqual(detail["asset_groups"][0]["kind"], "unknown")
        self.write(ref)
        detail = scanner.route_detail(self.store, "R1")
        self.assertEqual(detail["asset_groups"][0]["kind"], "unmanaged")

    def test_archive_in_other_product_does_not_make_unrelated_absence_unknown(self):
        self.write("Assets/Other/Product/bad.ap", "not an archive")
        self.scan("R1", 0, ("Assets/P/X/ref.bin",))
        detail = scanner.route_detail(self.store, "R1")
        # Unreadable archives can hold Assets-root-relative entries, so the
        # conservative scanner cannot attest to absence even across products.
        self.assertEqual(detail["asset_groups"][0]["kind"], "unknown")

    def test_archive_owner_requires_exact_active_container_and_member(self):
        ref = "Assets/P/X/Sub/ref.bin"
        pack = "Assets/P/X/Pack.ap"
        path = self.write(pack)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Sub/ref.bin", b"fixture")
        owner = self.mod("Exact archive", (pack,))
        self.mod("Other archive", ("Assets/P/X/Unrelated.ap",))
        self.scan("R1", 0, (ref, "Assets/P/X/ref.bin"))
        rows = {r["asset_path"]: r for r in scanner.route_detail(self.store, "R1")["rows"]}
        self.assertEqual(rows[ref]["owner_mod_ids"], [owner])
        self.assertEqual(rows[ref]["owner_evidence"], [{
            "mod_id": owner, "mod_name": "Exact archive", "matched_path": pack,
            "match_kind": "archive_member",
        }])
        self.assertEqual(rows["Assets/P/X/ref.bin"]["owner_mod_ids"], [])

    def test_known_scenario_and_aggregate_only_assets_are_not_conflated(self):
        known = "Assets/P/X/known.bin"
        aggregate_only = "Assets/P/X/aggregate-only.bin"
        self.write(known)
        self.write(aggregate_only)
        self.mod("Joined manifest", (known, aggregate_only))
        self.scan("R", 1, (known,), "S1", "Scenario: Named")
        self.scan("R", 2, (known, aggregate_only), scope="All scenarios: Fixture route")
        detail = scanner.route_detail(self.store, "R")
        self.assertEqual({(row["asset_path"], row["scope_type"]) for row in detail["rows"]},
                         {(known, "scenario"), (aggregate_only, "aggregate")})
        self.assertEqual({scope["scope_type"] for scope in detail["dependent_scopes"]}, {"scenario", "aggregate"})

    def test_import_keeps_route_and_unattributed_aggregate_for_same_owned_reference(self):
        ref = "Assets/QA/Pack/shared.bin"
        self.write(ref)
        owner = self.mod("Exact owner", (ref,))
        route_ref = {"AssetRelativePath": ref, "ReferenceCount": 10,
                     "ReferencedBy": str(self.root / "Content/Routes/R/Networks/Tracks.bin")}
        scenario_ref = {"AssetRelativePath": ref, "ReferenceCount": 2,
                        "ReferencedBy": r"C:\Synthetic\Private\Scenario.bin"}
        route_scan = {"Kind": 0, "RouteId": "R", "Assets": [route_ref]}
        aggregate = {"Kind": 2, "RouteId": "R", "Assets": [scenario_ref]}
        self.import_history(route_scan, aggregate)

        detail = scanner.route_detail(self.store, "R")
        self.assertEqual({(row["asset_path"], row["scope_type"], row["ref_count"]) for row in detail["rows"]},
                         {(ref, "route", 10), (ref, "aggregate", 2)})
        self.assertEqual(detail["asset_groups"][0]["asset_count"], 1)
        self.assertEqual(detail["asset_groups"][0]["dependent_count"], 2)
        self.assertEqual({(scope["scope_type"], scope["scenario_id"], tuple(scope["owner_mod_ids"]))
                          for scope in detail["dependent_scopes"]},
                         {("route", "", (owner,)), ("aggregate", "", (owner,))})
        self.assertEqual({(scope["aggregate"], scope["scenario_id"])
                          for scope in scanner.build_overview(self.store)["mods"][0]["dependents"]},
                         {(False, ""), (True, "")})
        serialised = json.dumps(detail)
        self.assertNotIn("Tracks.bin", serialised)
        self.assertNotIn("Private", serialised)

        first = {"Kind": 1, "RouteId": "R", "ScenarioId": "S1",
                 "Assets": [{**scenario_ref, "ReferenceCount": 1}]}
        second = {**first, "ScenarioId": "S2"}
        unknown = {**first, "ScenarioId": "", "ScopeName": "Scenario: Legacy label"}
        duplicated_first = {**first, "Assets": first["Assets"] * 2}
        self.import_history(route_scan, aggregate, duplicated_first, unknown)
        self.assertEqual({(row["scope_type"], row["scenario_id"])
                          for row in scanner.route_detail(self.store, "R")["rows"]},
                         {("route", ""), ("scenario", "S1"), ("unknown_scenario", ""), ("aggregate", "")})
        self.import_history(route_scan, aggregate, first, second)
        self.assertEqual({(row["scope_type"], row["scenario_id"])
                          for row in scanner.route_detail(self.store, "R")["rows"]},
                         {("route", ""), ("scenario", "S1"), ("scenario", "S2")})

    def test_scenario_only_history_keeps_explicit_route_name_in_detail_api(self):
        route_id = "SYNTH-R1"
        ref = "Assets/P/X/absent.bin"
        scan = {"Kind": 1, "RouteId": route_id, "RouteName": "Explicit Route [V 2.0]",
                "ScenarioId": "S-Only", "ScenarioName": "Separate Scenario",
                "Assets": [{"AssetRelativePath": ref, "ReferencedBy": str(self.root / "private.bin")}]}
        self.assertEqual(self.import_history(scan)["scans"], 1)
        stored, = self.store.list_scans()
        self.assertEqual((stored["kind"], stored["scope_name"]), (1, "Scenario: Separate Scenario"))
        self.assertEqual(stored["route_name"], "Explicit Route")

        api = serve(port=0, db_path=str(self.store.path))
        self.addCleanup(api.server_close)
        thread = threading.Thread(target=api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (api.shutdown(), thread.join(timeout=5)))

        def get_detail():
            conn = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=5)
            try:
                conn.request("GET", f"/api/routes/{route_id.lower()}", headers={"X-TSC-Local": "1"})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                return json.loads(response.read())
            finally:
                conn.close()

        detail = get_detail()
        self.assertEqual(detail["name"], "Explicit Route")
        self.assertNotIn("private.bin", json.dumps(detail))
        row, = detail["rows"]
        self.assertEqual((row["route_name"], row["scope_name"], row["scenario_id"], row["asset_path"]),
                         ("Explicit Route", "Scenario: Separate Scenario", "S-Only", ref))
        scope, = detail["scans"]
        self.assertEqual(scope["scope_type"], "scenario")
        missing, = scanner.build_overview(self.store)["missing"]
        self.assertEqual(missing["scopes"][0]["route_name"], "Explicit Route")

        self.write(f"Content/Routes/{route_id}/RouteProperties.xml",
                   "<cRouteProperties><DisplayName>Generic metadata</DisplayName></cRouteProperties>")
        self.assertEqual(get_detail()["name"], "Explicit Route")
        self.import_history({k: v for k, v in scan.items() if k != "RouteName"})
        self.assertEqual(get_detail()["name"], "Generic metadata")

    def test_legacy_names_with_inline_text_localisation(self):
        result = localisation.parse_fragment('cUserLocalisedString { en = "[V2.0]"; nl = "Dorp -> Stad"')
        self.assertEqual((result["name"], result["language_used"]), ("Dorp -> Stad", "nl"))
        result = localisation.parse_fragment('<English>[V2.0]</English><Dutch>München -> Augsburg')
        self.assertEqual(result["name"], "München -> Augsburg")

    def test_markup_in_other_xml_contexts_is_not_used_as_display_name(self):
        self.assertEqual(localisation.metadata_display_name(
            '<cRouteProperties><ScenarioName><cUserLocalisedString><English>Wrong</English>'
            '</cUserLocalisedString></ScenarioName></cRouteProperties>'), "")
        self.assertEqual(localisation.metadata_display_name(
            '<cRouteProperties><DisplayName><cUserLocalisedString><Key>not a language</Key>'
            '<English/><Dutch>Nederland</Dutch></cUserLocalisedString></DisplayName>'), "Nederland")
        self.assertEqual(localisation.metadata_display_name(
            '<cRouteProperties><Name>Explicit</Name><DisplayName><English>Translated</English>'
            '</DisplayName></cRouteProperties>'), "Explicit")
        self.assertEqual(localisation.metadata_display_name(
            '<cRouteProperties><DisplayName><English>Generic label</English></DisplayName>'
            '<RouteName><Dutch>Expliciete naam</Dutch></RouteName></cRouteProperties>'), "Expliciete naam")

    def test_import_and_legacy_render_keep_route_and_scenario_context_separate(self):
        raw = ('<DisplayName><cUserLocalisedString d:id="1"><German>Fahrt</German>'
               '<English>[V 2.0] -&gt; Utrecht &amp; Omstreken')
        ref = "Assets/P/X/a.bin"
        state = self.base / "state.json"
        state.write_text(json.dumps({"ScanHistory": [
            {"Kind": 0, "RouteId": "R1", "RouteName": "Expliciet [Version 2.0]", "ScopeName": "Route: " + raw},
            {"Kind": 1, "RouteId": "R1", "ScenarioId": "MiXeD", "RouteName": "Not a scenario",
             "ScopeName": "Scenario: " + raw, "Assets": [{"AssetRelativePath": ref}]},
        ]}), encoding="utf-8")
        scanner.import_scanner_state(self.store, str(state))
        self.assertEqual([s["scope_name"] for s in self.store.list_scans()],
                         ["Route: Expliciet", "Scenario: Utrecht & Omstreken"])
        self.scan("Legacy", 1, (ref,), "S1", "Scenario: " + raw)
        self.scan("Legacy", 0, (ref,), scope="Route: [V2.0] -> Oud -> Nieuw")
        detail = scanner.route_detail(self.store, "legacy")
        self.assertEqual(detail["name"], "Oud -> Nieuw")
        self.assertEqual({r["scope_name"] for r in detail["rows"]},
                         {"Route: Oud -> Nieuw", "Scenario: Utrecht & Omstreken"})
        self.assertEqual(scanner.route_detail(self.store, "R1")["rows"][0]["scenario_id"], "MiXeD")
        scopes = scanner.build_overview(self.store)["missing"][0]["scopes"]
        self.assertTrue(all("<" not in scope["scope_name"] for scope in scopes))
        self.assertEqual(self.store.list_scans()[1]["scope_name"], "Scenario: " + raw)

    def test_native_metadata_prefers_explicit_names_and_recovers_truncated_language(self):
        self.write("Content/Routes/R1/RouteProperties.xml",
                   '<cRouteProperties xmlns:d="urn:fixture"><DisplayName d:id="1">'
                   '<cUserLocalisedString><English>[V2.0]</English><Dutch>Oud</Dutch>'
                   '</cUserLocalisedString></DisplayName><RouteName>Veld &amp; Bos [V 3.0]</RouteName>')
        self.write("Content/Routes/R1/Scenarios/S1/ScenarioProperties.xml",
                   '<cScenarioProperties><RouteName>Wrong route context</RouteName><DisplayName>'
                   '<cUserLocalisedString><English>[V2.0]</English><Japanese>夜行列車')
        route, = native_scanner.list_routes(str(self.root))
        scenario, = native_scanner.list_scenarios(str(self.root), route)
        self.assertEqual((route.route_id, route.name), ("R1", "Veld & Bos"))
        self.assertEqual((scenario.scenario_id, scenario.name), ("S1", "夜行列車"))
        native_scanner.scan_routes(self.store, str(self.root))
        self.assertEqual(scanner.route_detail(self.store, "R1")["name"], route.name)

    def wait_for_scan_job(self, route_id):
        server = SimpleNamespace(db_path=self.store.path, jobs_lock=threading.Lock(), jobs={})
        job_id = _start_scan_job(server, str(self.root), [route_id], True)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with server.jobs_lock:
                done = _job_snapshot(server.jobs[job_id])
            if done["state"] != "running":
                return done
            time.sleep(0.01)
        self.fail("Packed scan job did not finish")

    def test_packed_scan_job_counts_verified_work_not_scenario_directory_hints(self):
        archive_path = self.root / "Content" / "Routes" / "Packed.ap"
        archive_path.parent.mkdir(parents=True)
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("RouteProperties.xml", "<RouteName>Packed Route</RouteName>")
            archive.writestr("Networks/tracks.bin", "<fixture/>")
            archive.writestr("Scenarios/S1/non-metadata.txt", "not scannable scenario metadata")

        root = str(self.root)
        route, = native_scanner.list_routes(root)
        self.assertTrue(route.is_packed)
        self.assertEqual(native_scanner.list_scenarios(root, route), [])
        callbacks = []
        result = native_scanner.scan_routes(
            self.store, root, progress=lambda current, total, label: callbacks.append((current, total)),
        )
        self.store.clear_scans()

        done = self.wait_for_scan_job(route.route_id)
        self.assertEqual(done["state"], "done", done)
        records = self.store.list_scans()
        self.assertEqual([(record["kind"], record["scenario_id"]) for record in records], [(0, "")])
        self.assertEqual((result["routes"], result["scenarios"]), (1, 0))
        self.assertEqual((done["result"]["routes"], done["result"]["scenarios"]), (1, 0))
        self.assertEqual(result["files"], 1)
        self.assertEqual(done["result"]["files"], 1)
        final_counts = (done["progress"]["current"], done["progress"]["total"])
        self.assertEqual(final_counts, (len(records), len(records)))
        determinate = [(current, total) for current, total in callbacks if total]
        self.assertEqual(determinate, [(0, len(records)), final_counts], callbacks)

        # A verified scenario increases the denominator; the unrelated member
        # still does not, and neither does the generated aggregate record.
        with zipfile.ZipFile(archive_path, "a") as archive:
            archive.writestr("Scenarios/S2/ScenarioProperties.xml", "<ScenarioName>Verified</ScenarioName>")
        callbacks.clear()
        result = native_scanner.scan_routes(
            self.store, root, progress=lambda current, total, label: callbacks.append((current, total)),
        )
        self.assertEqual((result["routes"], result["scenarios"]), (1, 1))
        self.assertEqual({(record["kind"], record["scenario_id"]) for record in self.store.list_scans()},
                         {(0, ""), (1, "S2"), (2, "")})
        determinate = [(current, total) for current, total in callbacks if total]
        self.assertEqual(determinate, [(0, 2), (1, 2), (1, 2), (2, 2)], callbacks)

        # The progress hook can still interrupt a route before it is committed.
        def cancel_before_commit(current, total, label):
            if current == total == 2:
                raise InterruptedError("scan cancelled")

        self.store.clear_scans()
        with self.assertRaisesRegex(InterruptedError, "scan cancelled"):
            native_scanner.scan_routes(self.store, root, progress=cancel_before_commit)
        self.assertEqual(self.store.list_scans(), [])

    def test_partial_packed_rescan_preserves_old_snapshot_and_saves_other_routes_over_http(self):
        self.assert_partial_packed_rescan(
            "Scenarios/S1/ScenarioProperties.xml",
            "Could not verify scenarios for a route. Its saved scan records were left unchanged.",
        )

    def test_unreadable_packed_scenario_payload_preserves_whole_snapshot_over_http(self):
        self.assert_partial_packed_rescan(
            "Scenarios/S1/Scenario.bin",
            "Could not verify scan sources for a route. Its saved scan records were left unchanged.",
        )

    def test_malformed_packed_scenario_payload_preserves_whole_snapshot_over_http(self):
        self.assert_partial_packed_rescan(
            "Scenarios/S1/Scenario.bin",
            "Could not verify scan sources for a route. Its saved scan records were left unchanged.",
            malformed=True,
        )

    def test_unreadable_nested_packed_route_metadata_preserves_whole_snapshot_over_http(self):
        self.assert_partial_packed_rescan(
            "RouteProperties.xml",
            "Could not verify metadata for a route. Its saved scan records were left unchanged.",
        )

    def assert_partial_packed_rescan(self, failed_member, warning, *, malformed=False):
        archive_path = self.root / "Content" / "Routes" / "Packed" / "MainContent.ap"
        archive_path.parent.mkdir(parents=True)

        def ref(blueprint):
            return ("<cAbsoluteBlueprintID><Provider>QA</Provider><Product>Pack</Product>"
                    f"<BlueprintID>{blueprint}</BlueprintID></cAbsoluteBlueprintID>")

        def write_packed(route_asset, *, fail=False):
            members = {
                "RouteProperties.xml": "<RouteName>A packed route</RouteName>",
                "Networks/Track.bin": ref(route_asset),
                "Scenarios/S1/ScenarioProperties.xml": "<ScenarioName>Packed scenario</ScenarioName>",
                "Scenarios/S1/Scenario.bin": ref("scenario"),
            }
            if fail and malformed:
                members[failed_member] = "<cBlueprintLibrary><cAbsoluteBlueprintID>"
            with zipfile.ZipFile(archive_path, "w") as archive:
                for path, text in members.items():
                    archive.writestr(path, text)
            if fail and not malformed:
                # Invalidate the CRC of exactly one synthetic stored member.
                old = members[failed_member].encode("utf-8")
                data = archive_path.read_bytes()
                self.assertEqual(data.count(old), 1)
                archive_path.write_bytes(data.replace(old, b"X" * len(old), 1))

        api = serve(port=0, db_path=str(self.store.path))
        self.addCleanup(api.server_close)
        thread = threading.Thread(target=api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (api.shutdown(), thread.join(timeout=5)))

        def request(method, path):
            conn = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=5)
            try:
                conn.request(method, path, "{}" if method == "POST" else None,
                             {"Content-Type": "application/json", "X-TSC-Local": "1"})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                return json.loads(response.read())
            finally:
                conn.close()

        def run_scan():
            job_id = request("POST", "/api/scanner/run")["job_id"]
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                job = request("GET", f"/api/scanner/jobs/{job_id}")["job"]
                if job["state"] != "running":
                    return job
                time.sleep(0.01)
            self.fail("Scan job did not finish")

        def packed_snapshot():
            return [(row, self.store.scan_assets(row["id"])) for row in self.store.list_scans()
                    if row["route_id"] == "Packed"]

        write_packed("old-track")
        other = self.write("Content/Routes/Other/RouteProperties.xml", ref("old-other"))
        done = run_scan()
        self.assertEqual(done["state"], "done", done)
        old = packed_snapshot()
        self.assertEqual([(row["kind"], [asset["asset_path"] for asset in assets]) for row, assets in old],
                         [(0, ["Assets/QA/Pack/old-track.bin"]), (1, ["Assets/QA/Pack/scenario.bin"]),
                          (2, ["Assets/QA/Pack/scenario.bin"])])
        write_packed("new-track", fail=True)
        other.write_text(ref("new-other"), encoding="utf-8")

        partial = run_scan()
        self.assertEqual(packed_snapshot(), old)
        self.assertEqual(partial["state"], "partial", partial)
        self.assertEqual(done["result"]["saved_routes"], 2)
        self.assertEqual(done["result"]["skipped_routes"], 0)
        self.assertFalse(done["result"]["partial"])
        self.assertIsNone(partial["error"])
        self.assertEqual(partial["progress"], {"current": 1, "total": 0, "label": "Scan incomplete"})
        result = partial["result"]
        self.assertTrue(result["partial"])
        self.assertEqual((result["routes"], result["saved_routes"], result["skipped_routes"],
                          result["scenarios"], result["files"], result["references"]), (1, 1, 1, 0, 1, 1))
        self.assertEqual(result["route_ids"], ["Other"])
        self.assertEqual(result["warnings"], [warning])
        self.assertEqual(result["warning_count"], 1)
        other_detail = request("GET", "/api/routes/Other")
        self.assertEqual([row["asset_path"] for row in other_detail["rows"]], ["Assets/QA/Pack/new-other.bin"])

        callbacks = []
        result = native_scanner.scan_routes(
            self.store, str(self.root),
            progress=lambda current, total, label: callbacks.append((current, total)),
        )
        self.assertTrue(callbacks)
        self.assertEqual(callbacks[-1][1], 0, callbacks)
        if not failed_member.endswith(".bin"):
            self.assertTrue(all(total == 0 for _, total in callbacks), callbacks)
        self.assertEqual((result["saved_routes"], result["skipped_routes"]), (1, 1))


class DisplayNameTests(unittest.TestCase):
    def test_fragment_precedence_usable_fallback_and_version_suffix(self):
        parsed = localisation.parse_fragment({"RouteName": "Parijs – Lille [Version 2.0]", "en": "London"})
        self.assertEqual((parsed["name"], parsed["version"]), ("Parijs – Lille", "2.0"))
        fallback = localisation.parse_fragment({"RouteName": "[V2.0]", "en": "[V 2.0]", "nl": "Dorp [West] -> Stad [V 3.0]"})
        self.assertEqual((fallback["name"], fallback["version"], fallback["language_used"]),
                         ("Dorp [West] -> Stad", "3.0", "nl"))
        self.assertEqual(localisation.parse_fragment('cUserLocalisedString\n{\nen="Other"\n'
                                                    'RouteName = "Explicit [V2.0]"')["name"], "Explicit")
        for malformed in ("[V2.0]", "-> ->", "A - > B", "A ->> B", "<script>Bad</script>"):
            with self.subTest(malformed=malformed):
                self.assertEqual(localisation.parse_fragment(malformed)["name"], "")
        bounded = localisation.parse_fragment("é" * 300_000)
        self.assertLessEqual(len(bounded["name"]), 200)
        self.assertLessEqual(len(bounded["raw"]), 65_536)


if __name__ == "__main__":
    unittest.main()
