"""Round 3 QA checks on disposable synthetic data.

Covers structure-based library adoption, scenario-scoped missing assets,
password/key handling for ZIP and EXE previews, and the updated web UI.
No real installers, game files, or vendor keys are used.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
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


class RouteEvidenceDomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if not cls.node:
            raise unittest.SkipTest("Route evidence DOM tests require Node.js")
        probe = subprocess.run(
            [cls.node, "-e", "require.resolve('linkedom')"], cwd=WEB.parent,
            capture_output=True, text=True, timeout=10,
        )
        if probe.returncode:
            if "Cannot find module 'linkedom'" in probe.stderr:
                raise unittest.SkipTest("Route evidence DOM tests require linkedom (see GUI smoke setup)")
            raise RuntimeError(probe.stderr)

    def run_dom(self, assertions):
        # Same DOM engine as gui-smoke.cjs, but only synthetic in-memory API responses.
        harness = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {document, window} = require('linkedom').parseHTML(fs.readFileSync('web/index.html', 'utf8'));
const $ = id => document.getElementById(id);
// LinkeDOM may not implement the select.value setter or selected state updates.
for (const select of document.querySelectorAll('select')) {
  Object.defineProperty(select, 'value', {
    get: () => (select.querySelector('option[selected]') || select.options[0])?.value ?? '',
    set: value => {
      for (const option of select.options) option.toggleAttribute('selected', option.value === value);
    },
  });
}
const scope = (scope_type, scenario_id = '', route_id = 'a') => ({
  route_id, route_name: route_id === 'a' ? 'Alpha & Valley' : 'Beta Valley', scope_type,
  scenario_id, scope_name: scenario_id ? 'Scenario: Morning Express' : '',
  aggregate: scope_type === 'aggregate',
});
const route = scope('route'), morning = scope('scenario', 'morning');
const aggregate = scope('aggregate'), unknownScenario = scope('unknown_scenario');
const asset = (name, scopes, owner = false) => ({
  asset_path: `Assets/Test/Pack/${name}.bin`, scopes, ref_count: scopes.length,
  owner_mod_ids: owner ? [7] : [], owner_mod_names: owner ? ['Exact Owner'] : [],
});
const missing = [
  asset('target', [morning], true), asset('wrong-owner', [morning]),
  asset('wrong-scope', [aggregate], true), asset('wrong-route', [scope('scenario', 'morning', 'b')], true),
  asset('unknown-scenario', [unknownScenario]),
];
const routes = [
  {route_id: 'a', name: route.route_name, asset_count: 3, missing_count: 1, unknown_count: 1},
  {route_id: 'b', name: 'Beta Valley', asset_count: 0, missing_count: 0, unknown_count: 0},
];
const group = (kind, row) => ({kind, label: row.owner_mod_names[0], rows: [row], asset_count: 1,
  route_count: 1, dependent_count: row.owner_mod_ids.length, owner_mod_ids: row.owner_mod_ids,
  owner_mod_names: row.owner_mod_names});
const asset_groups = [
  group('owned', {...asset('owned', [], true), ...route, evidence_state: 'owned'}),
  group('missing', {...missing[0], ...morning, evidence_state: 'missing'}),
  group('unknown', {...asset('unknown', []), ...unknownScenario, evidence_state: 'unknown'}),
];
const dependent_scopes = [route, morning, aggregate].map(s => ({
  ...s, owner_mod_ids: [7], owner_mod_names: ['Exact Owner'], asset_count: 1,
}));
const responses = {
  '/api/state': {summary: {}, config: {}, activity: []}, '/api/routes': {routes},
  '/api/routes/a': {...routes[0], asset_groups, dependent_scopes},
  '/api/routes/b': {...routes[1], asset_groups: [], dependent_scopes: []},
  '/api/missing': {missing},
};
const requests = [];
vm.runInNewContext(fs.readFileSync('web/app.js', 'utf8'), {
  document, Event: window.Event, setTimeout: (...args) => setTimeout(...args).unref(), clearTimeout,
  fetch: async url => {
    requests.push(url);
    assert(Object.hasOwn(responses, url), `Unexpected request: ${url}`);
    return {ok: true, json: async () => ({ok: true, ...responses[url]})};
  },
});
const change = (el, value) => {
  el.value = value;
  assert.equal(el.value, value, `${el.id} must offer the requested option`);
  el.dispatchEvent(new window.Event('change', {bubbles: true}));
};
const wait = async predicate => {
  for (let i = 0; i < 30 && !predicate(); i++) await new Promise(resolve => setImmediate(resolve));
  assert(predicate(), `UI did not finish loading; requests: ${requests.join(', ')}`);
};
const selectTab = id => document.querySelector(`[data-tab="${id}"]`).click();
const cells = row => [...row.querySelectorAll('td')].map(cell => cell.textContent.trim());
const assertNativeButton = (button, label) => {
  assert.equal(button?.tagName, 'BUTTON', 'Use a native button for keyboard activation');
  assert.equal(button.getAttribute('role') ?? 'button', 'button');
  assert.equal(button.getAttribute('aria-label') ?? button.textContent.trim(), label);
  assert.equal(button.disabled, false);
  assert.notEqual(button.getAttribute('aria-disabled'), 'true');
  assert(Number(button.getAttribute('tabindex') ?? 0) >= 0, 'Keep the button in sequential focus order');
};
"""
        result = subprocess.run(
            [self.node, "--unhandled-rejections=strict", "-e",
             harness + "\n(async () => {\n" + assertions + "\n})();"],
            cwd=WEB.parent, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_route_buttons_open_evidence_and_announce_selection(self):
        self.run_dom(r"""
selectTab('routes');
await wait(() => $('routes-body').querySelectorAll('tr').length === 2);
const [alphaRow, betaRow] = $('routes-body').querySelectorAll('tr');
const alpha = alphaRow.querySelector('button'), beta = betaRow.querySelector('button');
assertNativeButton(alpha, 'Alpha & Valley');
assertNativeButton(beta, 'Beta Valley'); // No saved asset evidence is still inspectable.
alphaRow.click();
assert(!requests.includes('/api/routes/a'), 'A non-control cell or row must not substitute for the button');
alpha.click(); // LinkeDOM does not simulate native Enter/Space; test the resulting click path.
await wait(() => $('route-detail').querySelector('h3')?.textContent === 'Alpha & Valley');
assert.equal(alpha.getAttribute('aria-current'), 'true');
assert.equal($('route-select').value, 'a');
beta.click();
await wait(() => $('route-detail').querySelector('h3')?.textContent === 'Beta Valley');
assert.equal(alpha.getAttribute('aria-current'), null);
assert.equal(beta.getAttribute('aria-current'), 'true');
assert.equal($('route-select').value, 'b');
assert.deepEqual(requests.filter(url => url.startsWith('/api/routes/')), ['/api/routes/a', '/api/routes/b']);
""")

    def test_missing_route_owner_and_scope_filters_compose(self):
        self.run_dom(r"""
const filters = ['missing-route-filter', 'missing-owner-filter', 'missing-scenario-filter'].map($);
for (const [i, label] of ['Route', 'Tracked owner', 'Scenario / scan scope'].entries()) {
  assert.equal(filters[i].tagName, 'SELECT');
  assert.equal(document.querySelector(`label[for="${filters[i].id}"]`)?.textContent.trim(), label);
  assert.equal(filters[i].disabled, true);
}
selectTab('missing');
await wait(() => filters.every(filter => !filter.disabled));
const [routeFilter, ownerFilter, scopeFilter] = filters;
const scopeOption = label => [...scopeFilter.options].find(o => o.textContent === label)?.value;
const rows = () => [...$('missing-body').querySelectorAll('tr')].map(row => cells(row)[0]);
assert.deepEqual(rows(), [], 'Exact paths are opt-in');
$('missing-details-toggle').click();
assert.equal($('missing-details-toggle').getAttribute('aria-expanded'), 'true');
const paths = (...names) => names.map(name => `Assets/Test/Pack/${name}.bin`);
change(routeFilter, 'a');
assert.deepEqual(rows(), paths('target', 'wrong-owner', 'wrong-scope', 'unknown-scenario'));
change(ownerFilter, '7');
assert.deepEqual(rows(), paths('target', 'wrong-scope'));
change(scopeFilter, scopeOption('Alpha & Valley / Morning Express'));
assert.deepEqual(rows(), paths('target'));
const summary = [...$('missing-scenario-body').querySelectorAll('tr')];
assert.deepEqual(summary.map(row => cells(row).slice(0, 3)), [['Morning Express', 'Alpha & Valley', '1']]);
change(scopeFilter, scopeOption('Beta Valley / Morning Express'));
assert.deepEqual(rows(), [], 'The same scenario ID on a different route must not match');
assert(!$('missing-empty').classList.contains('hidden'));
assert.equal($('missing-scenario-body').querySelectorAll('tr').length, 0);
""")

    def test_route_names_and_distinct_scan_evidence_are_rendered(self):
        self.run_dom(r"""
selectTab('routes');
await wait(() => !$('route-select').disabled);
change($('route-select'), 'a');
await wait(() => $('route-detail').querySelector('h3')?.textContent === 'Alpha & Valley');
const groups = [...$('route-detail').querySelectorAll('.evidence-group')];
assert.deepEqual(groups.map(group => group.querySelector('h4').textContent.trim()),
  ['Exact Owner Owned / verified', 'Missing assets', 'Unknown evidence']);
assert.match($('route-detail').textContent, /1 missing · 1 unknown/);
const dependentRows = [...$('route-detail').querySelectorAll('table tbody tr')].map(cells);
assert.deepEqual(dependentRows.map(row => row.slice(0, 3)), [
  ['Alpha & Valley', 'Route scan', 'Exact Owner'],
  ['Alpha & Valley', 'Morning Express', 'Exact Owner'],
  ['Alpha & Valley', 'All scenarios (scenario unknown)', 'Exact Owner'],
]);
const unknownDetails = groups[2].querySelector('button');
assertNativeButton(unknownDetails, 'Details: Unknown evidence');
unknownDetails.click();
assert.equal(unknownDetails.getAttribute('aria-expanded'), 'true');
const exact = $(unknownDetails.getAttribute('aria-controls'));
assert.deepEqual(cells(exact.querySelector('tbody tr')).slice(0, 3),
  ['Assets/Test/Pack/unknown.bin', 'Scenario unknown', 'Unknown evidence']);
selectTab('missing');
await wait(() => !$('missing-route-filter').disabled);
$('missing-details-toggle').click();
const missingRows = [...$('missing-body').querySelectorAll('tr')].map(cells);
assert(missingRows.every(row => row[2] === 'Missing asset'));
assert.deepEqual(missingRows.map(row => row.slice(3, 5)), [
  ['Exact Owner', 'Alpha & Valley / Morning Express'],
  ['No exact tracked owner', 'Alpha & Valley / Morning Express'],
  ['Exact Owner', 'Alpha & Valley / All scenarios (scenario unknown)'],
  ['Exact Owner', 'Beta Valley / Morning Express'],
  ['No exact tracked owner', 'Alpha & Valley / Scenario unknown'],
]);
""")


if __name__ == "__main__":
    unittest.main()
