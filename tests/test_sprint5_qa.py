"""Sprint 5 independent QA: launcher, console decoding, registry, Settings, version.

Everything here uses disposable temp directories, a dict-backed fake ``winreg``
and synthetic 7-Zip stubs. No real registry, no vendor executable, no real
RailWorks files, no network beyond loopback.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import re
import stat
import sys
import tempfile
import threading
import unittest
import urllib.parse
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import tscmod
import tscmod.containers as containers
from tscmod import registry
from tscmod.server import APP_VERSION, serve
from tscmod.store import Store


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS = REPO_ROOT / "tools"
DUMMY_KEY = "QA-S5-DUMMY-KEY-NOT-REAL-0001"


# ---------------------------------------------------------------------------
# S5-02 launcher


class LauncherContractTests(unittest.TestCase):
    def test_fresh_bat_is_gone_and_exactly_one_launcher_remains(self):
        self.assertFalse((REPO_ROOT / "TSC-ModManager-Fresh.bat").exists())
        bats = sorted(p.name for p in REPO_ROOT.glob("*.bat") if p.is_file())
        self.assertEqual(bats, ["TSC-ModManager.bat"])

    def test_single_launcher_forwards_all_arguments(self):
        text = (REPO_ROOT / "TSC-ModManager.bat").read_text(
            encoding="utf-8", errors="replace"
        )
        self.assertIn('cd /d "%~dp0"', text)
        self.assertIn("where py", text)
        self.assertIn("python app.py %*", text)
        self.assertIn("py -3 app.py %*", text)
        self.assertIn("if errorlevel 1 pause", text)
        self.assertGreaterEqual(text.count("%*"), 2)
        # --fresh reaches app.py through %*, never through a hard-coded flag.
        self.assertNotIn("--fresh %*", text)

    def test_no_live_reference_to_the_removed_launcher(self):
        for name in ("README.md", "TSC-ModManager.bat", "web/app.js", "web/index.html"):
            with self.subTest(name=name):
                text = (REPO_ROOT / name).read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("TSC-ModManager-Fresh", text)

    def test_release_allowlist_drops_the_fresh_bat(self):
        spec = importlib.util.spec_from_file_location(
            "tsc_make_release_qa", TOOLS / "make_release.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        include = list(module.INCLUDE)
        self.assertEqual(
            [entry for entry in include if entry.casefold().endswith(".bat")],
            ["TSC-ModManager.bat"],
        )
        self.assertFalse(
            any("tsc-modmanager-fresh" in entry.casefold() for entry in include),
            "fresh launcher script must not be shipped",
        )


# ---------------------------------------------------------------------------
# S5-01 console decoding


class DecodeConsoleIndependentTests(unittest.TestCase):
    ADVERSARIAL = {
        "empty": b"",
        "lone_b8": b"\xb8",
        "b8_run": b"\xb8\xb8\xb8",
        "cp866_line": "Ошибка: файл не найден\r\nERROR: Can not open file\r\n".encode("cp866"),
        "cp1251_line": "Ошибка доступа: ещё".encode("cp1251") + b"\r\nERROR: exit 2\r\n",
        "gbk_line": "错误：无法打开文件".encode("gbk"),
        "invalid_utf8": b"\xf0\x28\x8c\x28 ERROR: x",
        "overlong_utf8": b"\xc0\xaf\xed\xa0\x80",
        "nul_bytes": b"exit\x00 7-Zip\x00ERROR\x00",
        "high_garbage": bytes(range(0x80, 0x100)) * 2,
        "all_bytes": bytes(range(256)),
        "bom_only": b"\xef\xbb\xbf",
        "fe_ff": b"\xff\xfe\xfd",
    }

    def test_never_raises_and_always_returns_text(self):
        for label, raw in self.ADVERSARIAL.items():
            with self.subTest(label=label):
                decoded = containers.decode_console(raw)
                self.assertIsInstance(decoded, str)
                self.assertNotIn("Traceback", decoded)

    def test_empty_and_none_are_empty_text(self):
        self.assertEqual(containers.decode_console(b""), "")
        self.assertEqual(containers.decode_console(None), "")

    def test_ascii_is_preserved_for_console_lines(self):
        cases = {
            "plain": b"7-Zip 23.01\r\nexit 2\r\nERROR: Can not open file\r\n",
            "b8_tail": b"ERROR: Can not open file \xb8\r\n",
            "cp866_prefix": b"7-Zip 23.01\r\n" + "Ошибка".encode("cp866") + b"\r\nERROR: broken\r\n",
            "nul": b"exit\x00 7-Zip\x00ERROR",
            "high_tail": b"7-Zip ERROR: D:\\Games\\RailWorks\\broken.rar \xff\xfe",
        }
        for label, raw in cases.items():
            with self.subTest(label=label):
                decoded = containers.decode_console(raw)
                for token in ("7-Zip", "ERROR", "exit"):
                    if token.encode() in raw:
                        self.assertIn(token, decoded)

    def test_utf8_and_gbk_are_decoded_in_the_documented_order(self):
        utf8 = "Ошибка: файл не найден"
        self.assertEqual(containers.decode_console(utf8.encode("utf-8")), utf8)
        gbk = "错误：无法打开文件"
        self.assertEqual(containers.decode_console(gbk.encode("gbk")), gbk)

    def test_lone_b8_is_replaced_not_printed_as_an_escape(self):
        decoded = containers.decode_console(b"\xb8")
        self.assertTrue(decoded)
        self.assertNotIn("\\xb8", decoded)
        self.assertNotIn("0xb8", decoded)


class StubSevenZipEncodingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-s5-7z-")
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.sevenzip = self.tmp / "fake7z.py"
        self.source = self.tmp / "broken.rar"
        self.source.write_bytes(b"Rar!\x1a\x07\x00not a real rar")

    def write_stub(self, body: str) -> None:
        script = f"#!{sys.executable}\nimport sys\n{body}\n"
        self.sevenzip.write_text(script, encoding="utf-8")
        self.sevenzip.chmod(self.sevenzip.stat().st_mode | stat.S_IXUSR)

    def test_cp866_error_line_becomes_an_extract_error_without_traceback(self):
        self.write_stub(
            r"""
sys.stderr.buffer.write(b"7-Zip 23.01\r\n")
sys.stderr.buffer.write("Ошибка: не удалось открыть файл ".encode("cp866") + b"\xb8\r\n")
sys.stderr.buffer.flush()
raise SystemExit(2)
"""
        )
        result = containers._extract_7z(
            self.source, self.tmp / "out", str(self.sevenzip)
        )
        self.assertIsNotNone(result.error)
        self.assertIn("7-Zip could not extract:", result.error)
        self.assertNotIn("Traceback", result.error)
        self.assertNotIn("UnicodeDecodeError", result.error)
        self.assertNotIn("\\xb8", result.error)
        self.assertEqual(result.entries, [])

    def test_silent_failure_falls_back_to_the_exit_code(self):
        self.write_stub("raise SystemExit(1)")
        result = containers._extract_7z(
            self.source, self.tmp / "out", str(self.sevenzip)
        )
        self.assertEqual(result.error, "7-Zip could not extract: exit 1")

    def test_error_text_never_contains_the_vendor_password(self):
        self.write_stub(
            r"""
sys.stderr.buffer.write(b"\xb8 wrong password or encrypted archive\r\n")
sys.stderr.buffer.flush()
raise SystemExit(2)
"""
        )
        result = containers._extract_7z(
            self.source, self.tmp / "out-key", str(self.sevenzip),
            password="QA-TOP-SECRET-KEY",
        )
        self.assertIsNotNone(result.error)
        self.assertNotIn("QA-TOP-SECRET-KEY", result.error)
        self.assertNotIn("-pQA", result.error)
        self.assertEqual(
            result.error,
            "Incorrect key/password for this package.",
        )


# ---------------------------------------------------------------------------
# S5-03 registry, fake winreg


class FakeWinreg:
    """Minimal dict-backed stand-in for the Windows ``winreg`` module."""

    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002
    KEY_WOW64_32KEY = 0x0200
    KEY_WOW64_64KEY = 0x0100
    REG_SZ = 1

    def __init__(self):
        self.values: dict[tuple[str, str], dict[str, str]] = {}
        self.denied_open: set[str] = set()
        self.denied_write: set[str] = set()
        self.fail_set: set[str] = set()
        self.opened: list[tuple[str, str]] = []
        self.created: list[tuple[str, str]] = []
        self.write_calls: list[tuple[str, str, str]] = []
        self.close_calls = 0

    def _view(self, access: int) -> str:
        if access & self.KEY_WOW64_64KEY:
            return "64"
        if access & self.KEY_WOW64_32KEY:
            return "32"
        return "default"

    def seed(self, view: str, install_path: str, exe_path: str) -> None:
        self.values[(view, registry.SUBKEY)] = {
            registry.INSTALL_VALUE: install_path,
            registry.EXE_VALUE: exe_path,
        }

    def OpenKey(self, hive, subkey, reserved, access):
        self.assertHive(hive)
        view = self._view(access)
        self.opened.append((view, subkey))
        if view in self.denied_open:
            raise PermissionError("access denied")
        key = (view, subkey)
        if key not in self.values:
            raise FileNotFoundError("missing key")
        return key

    def QueryValueEx(self, key, name):
        if name not in self.values.get(key, {}):
            raise FileNotFoundError(name)
        return self.values[key][name], self.REG_SZ

    def CreateKeyEx(self, hive, subkey, reserved, access):
        self.assertHive(hive)
        view = self._view(access)
        self.created.append((view, subkey))
        if view in self.denied_write:
            raise PermissionError("access denied")
        key = (view, subkey)
        self.values.setdefault(key, {})
        return key

    def SetValueEx(self, key, name, reserved, kind, value):
        if kind != self.REG_SZ:
            raise AssertionError(f"unexpected registry type {kind}")
        if key[0] in self.fail_set:
            raise PermissionError("value write denied")
        self.values.setdefault(key, {})[name] = value
        self.write_calls.append((key[0], name, value))

    def CloseKey(self, key):
        self.close_calls += 1

    @staticmethod
    def assertHive(hive):
        assert hive == FakeWinreg.HKEY_LOCAL_MACHINE, hive


class RegistryCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-s5-reg-")
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name).resolve()
        self.game = self.tmp / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        (self.game / registry.EXE_NAME).write_bytes(b"MZ synthetic")
        self.fake = FakeWinreg()
        saved = sys.modules.get("winreg")
        sys.modules["winreg"] = self.fake

        def restore():
            if saved is None:
                sys.modules.pop("winreg", None)
            else:
                sys.modules["winreg"] = saved

        self.addCleanup(restore)
        platform = patch.object(registry, "_is_windows", return_value=True)
        platform.start()
        self.addCleanup(platform.stop)

    def norm(self, path: Path | None = None) -> str:
        return registry.normalize_install_path(str(path or self.game))


class RegistryPathTests(RegistryCase):
    def test_normalization_matches_the_vendor_convention(self):
        self.assertEqual(
            registry.normalize_install_path("D:/Games/Steam/../RailWorks/"),
            "D:\\Games\\RailWorks\\",
        )
        self.assertEqual(
            registry.normalize_install_path("D:\\Games\\RailWorks\\\\"),
            "D:\\Games\\RailWorks\\",
        )
        self.assertEqual(
            registry.expected_exe_path("D:/Games/RailWorks"),
            "D:\\Games\\RailWorks\\RailWorks.exe",
        )
        for empty in ("", "   ", '""'):
            with self.subTest(empty=empty):
                with self.assertRaises(ValueError):
                    registry.normalize_install_path(empty)


class RegistryReadWriteTests(RegistryCase):
    def test_reads_both_views(self):
        self.fake.seed("32", self.norm(), registry.expected_exe_path(str(self.game)))
        self.fake.seed("64", self.norm(), registry.expected_exe_path(str(self.game)))
        result = registry.read_values()
        self.assertEqual(set(result["views"]), {"32", "64"})
        for view in ("32", "64"):
            self.assertTrue(result["views"][view]["ok"], result["views"][view])
        self.assertEqual(result["install_path"], self.norm())
        self.assertEqual(result["exe_path"], registry.expected_exe_path(str(self.game)))
        self.assertIn(result["source_view"], {"32", "64"})
        self.assertEqual(
            {view for view, _subkey in self.fake.opened}, {"32", "64"}
        )
        self.assertTrue(all(subkey == registry.SUBKEY for _view, subkey in self.fake.opened))

    def test_reading_prefers_a_view_whose_install_path_validates(self):
        self.fake.seed("32", str(self.tmp / "Elsewhere"), str(self.tmp / "Elsewhere" / registry.EXE_NAME))
        self.fake.seed("64", str(self.game), str(self.game / registry.EXE_NAME))
        with patch.object(registry, "_exe_present", side_effect=lambda path: path == str(self.game)):
            result = registry.read_values()
        self.assertEqual(result["source_view"], "64")
        self.assertEqual(result["install_path"], str(self.game))

    def test_missing_key_is_tolerated(self):
        result = registry.read_values()
        self.assertEqual(result["install_path"], "")
        self.assertEqual(result["exe_path"], "")
        self.assertEqual(result["source_view"], "")
        for view in ("32", "64"):
            self.assertFalse(result["views"][view]["ok"])
            self.assertIn("not present", result["views"][view]["error"])

    def test_access_denied_in_one_view_is_tolerated(self):
        self.fake.denied_open = {"64"}
        self.fake.seed("32", self.norm(), registry.expected_exe_path(str(self.game)))
        result = registry.read_values()
        self.assertTrue(result["views"]["32"]["ok"])
        self.assertFalse(result["views"]["64"]["ok"])
        self.assertIn("Access denied", result["views"]["64"]["error"])

    def test_writes_exactly_two_values_into_both_views(self):
        self.fake.values[("32", registry.SUBKEY)] = {"Unrelated": "keep-me"}
        result = registry.write_values(str(self.game))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(set(self.fake.created), {("32", registry.SUBKEY), ("64", registry.SUBKEY)})
        self.assertEqual(len(self.fake.write_calls), 4)
        for view in ("32", "64"):
            stored = self.fake.values[(view, registry.SUBKEY)]
            self.assertEqual(stored[registry.INSTALL_VALUE], self.norm())
            self.assertEqual(
                stored[registry.EXE_VALUE], registry.expected_exe_path(str(self.game))
            )
            self.assertEqual(stored[registry.INSTALL_VALUE][-1], "\\")
        # The pre-existing unrelated value survives and nothing else was created.
        self.assertEqual(
            self.fake.values[("32", registry.SUBKEY)]["Unrelated"], "keep-me"
        )
        self.assertEqual(set(self.fake.values), {("32", registry.SUBKEY), ("64", registry.SUBKEY)})

    def test_one_failed_view_is_reported_as_partial_never_success(self):
        self.fake.denied_write = {"64"}
        result = registry.write_values(str(self.game))
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "partial")
        self.assertIn("64-bit", result["error"])
        self.assertTrue(result["views"]["32"]["ok"])
        self.assertFalse(result["views"]["64"]["ok"])
        self.assertEqual(len(self.fake.write_calls), 2)


class RegistryValidationTests(RegistryCase):
    def test_validation_rejections(self):
        no_exe = self.tmp / "NoExe"
        no_exe.mkdir()
        a_file = self.tmp / "RailWorks.exe"
        a_file.write_bytes(b"MZ file not folder")
        for label, root, fragment in (
            ("missing exe", no_exe, registry.EXE_NAME),
            ("file path", a_file, "file"),
            ("nonexistent", self.tmp / "does-not-exist", "does not exist"),
            ("empty", "", "No RailWorks folder"),
        ):
            with self.subTest(label=label):
                with self.assertRaises(ValueError) as caught:
                    registry.validate_root(str(root))
                self.assertIn(fragment, str(caught.exception))
        self.assertEqual(self.fake.write_calls, [])

    def test_invalid_root_never_reaches_elevation(self):
        with patch.object(registry, "_shell_execute") as launcher:
            with self.assertRaises(ValueError):
                registry.register_with_elevation(str(self.tmp / "NoExe"))
        launcher.assert_not_called()
        self.assertEqual(self.fake.write_calls, [])

    def test_valid_root_is_accepted(self):
        normalized, path = registry.validate_root(str(self.game))
        self.assertEqual(normalized, self.norm())
        self.assertEqual(path, self.game)


class RegistryElevationTests(RegistryCase):
    def launcher(self, payload=None, *, code=42, raw=None, record=None, custom=None):
        def stub(params):
            request_match = re.search(r'--request "([^"]+)"', params)
            result_match = re.search(r'--result "([^"]+)"', params)
            self.assertIsNotNone(request_match)
            self.assertIsNotNone(result_match)
            request_path = Path(request_match.group(1))
            result_path = Path(result_match.group(1))
            request = None
            try:
                request = json.loads(request_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                request = None
            if record is not None:
                record["params"] = params
                record["dir"] = str(request_path.parent)
                record["mode"] = stat.S_IMODE(os.stat(request_path.parent).st_mode)
                record["request"] = request
            if custom is not None:
                custom(result_path)
            elif raw is not None:
                result_path.write_bytes(raw)
            elif payload is not None:
                data = dict(payload)
                if isinstance(request, dict) and "nonce" not in data:
                    data["nonce"] = request.get("nonce", "")
                result_path.write_text(json.dumps(data), encoding="utf-8")
            return code

        return stub

    def test_success_uses_a_private_temp_dir_and_a_fixed_module(self):
        record: dict = {}
        payload = {
            "ok": True,
            "error": None,
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "install_path": self.norm(),
            "exe_path": registry.expected_exe_path(str(self.game)),
        }
        with patch.object(registry, "_shell_execute", self.launcher(payload, record=record)):
            result = registry.register_with_elevation(
                str(self.game), timeout=2, poll_interval=0.01
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["views"], payload["views"])
        self.assertEqual(record["mode"], 0o700)
        self.assertEqual(record["request"]["root"], self.norm())
        self.assertIsInstance(record["request"]["nonce"], str)
        self.assertTrue(record["request"]["nonce"])
        self.assertTrue(record["params"].startswith('-I "'))
        self.assertIn(str(Path(registry.__file__).resolve()), record["params"])
        self.assertNotIn("-m ", record["params"])
        self.assertIn("--request", record["params"])
        self.assertIn("--result", record["params"])
        self.assertFalse(os.path.exists(record["dir"]))
        self.assertEqual(self.fake.write_calls, [])

    def test_cancel_code_five_is_reported_as_cancelled(self):
        with patch.object(registry, "_shell_execute", self.launcher(code=5)):
            result = registry.register_with_elevation(
                str(self.game), timeout=1, poll_interval=0.01
            )
        self.assertFalse(result["ok"])
        self.assertIn("cancelled", result["error"])

    def test_timeout_is_an_explicit_failure(self):
        with patch.object(registry, "_shell_execute", self.launcher(code=42)):
            result = registry.register_with_elevation(
                str(self.game), timeout=0.12, poll_interval=0.01
            )
        self.assertFalse(result["ok"])
        self.assertIn("did not finish", result["error"])

    def test_malformed_result_is_rejected(self):
        with patch.object(registry, "_shell_execute", self.launcher(raw=b"{not json")):
            result = registry.register_with_elevation(
                str(self.game), timeout=2, poll_interval=0.01
            )
        self.assertFalse(result["ok"])
        self.assertIn("could not be read", result["error"])

    def test_failed_result_from_the_child_is_surfaced(self):
        payload = {"ok": False, "error": "Access is denied.", "views": {}}
        with patch.object(registry, "_shell_execute", self.launcher(payload)):
            result = registry.register_with_elevation(
                str(self.game), timeout=2, poll_interval=0.01
            )
        self.assertFalse(result["ok"])
        self.assertIn("Access is denied.", result["error"])


# ---------------------------------------------------------------------------
# S5-03 API (Linux: status 200/unsupported, register 501) and Settings contract


@unittest.skipIf(os.name == "nt", "Linux API behaviour is exercised here")
class RegistryApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-s5-api-")
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name).resolve()
        self.data = self.tmp / "Manager Data"
        self.db = self.data / "modmanager.db"
        self.game = self.tmp / "RailWorks"
        self.game.mkdir()
        (self.game / registry.EXE_NAME).write_bytes(b"MZ synthetic")
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.api = serve(port=0, host="127.0.0.1", db_path=str(self.db))
        self.addCleanup(self.api.server_close)
        self.thread = threading.Thread(
            target=self.api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self.stop)
        store = Store(self.db)
        try:
            store.set_setting("railworks_root", str(self.game))
            store.add_key("QA Fixture Vendor", DUMMY_KEY, "QA", "synthetic fixture only")
        finally:
            store.close()

    def stop(self):
        self.api.shutdown()
        self.thread.join(timeout=5)

    def request(self, method: str, path: str, data=None, *, status=200):
        body = None if data is None else json.dumps(data).encode("utf-8")
        with closing(
            http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=15)
        ) as client:
            client.request(
                method, path, body,
                {"Content-Type": "application/json", "X-TSC-Local": "1"},
            )
            with client.getresponse() as response:
                raw = response.read()
                code = response.status
                text = raw.decode("utf-8", errors="replace")
        self.assertEqual(code, status, text)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        return code, text, payload

    def status_payload(self, *, root=None):
        query = ""
        if root is not None:
            query = "?root=" + urllib.parse.quote(str(root))
        _code, _text, payload = self.request(
            "GET", "/api/registry/status" + query, status=200
        )
        return payload

    def test_status_is_200_with_a_clear_unsupported_shape(self):
        payload = self.status_payload()
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["supported"])
        self.assertEqual(payload["views"], {})
        self.assertIn("Windows", payload["error"])
        self.assertEqual(
            set(payload),
            {
                "ok", "supported", "platform", "install_path", "exe_path", "views",
                "matches_saved_root", "exe_exists", "needs_elevation",
                "already_correct", "error", "readable", "status_error",
            },
        )
        self.assertNotIn(DUMMY_KEY, json.dumps(payload))

    def test_register_is_501_on_linux_and_leaks_no_key_material(self):
        _code, text, payload = self.request(
            "POST", "/api/registry/register", {"root": str(self.game)}, status=501
        )
        self.assertFalse(payload["ok"])
        self.assertIn("Windows", payload["error"])
        self.assertNotIn(DUMMY_KEY, text)
        _code, status_text, _payload = self.request(
            "GET", "/api/registry/status", status=200
        )
        self.assertNotIn(DUMMY_KEY, status_text)

    def test_invalid_root_is_400_before_any_platform_or_elevation_work(self):
        no_exe = self.tmp / "NoExe"
        no_exe.mkdir()
        with patch.object(registry, "register_with_elevation") as elevation:
            _code, text, payload = self.request(
                "POST", "/api/registry/register", {"root": str(no_exe)}, status=400
            )
        elevation.assert_not_called()
        self.assertFalse(payload["ok"])
        self.assertIn(registry.EXE_NAME, payload["error"])

    def test_bad_arguments_are_400(self):
        for body in (
            {}, {"root": ""}, {"root": "   "},
            {"root": str(self.game), "elevate": 1},
            {"root": str(self.game), "elevate": "true"},
            {"root": str(self.game), "elevate": None},
        ):
            with self.subTest(body=body):
                _code, _text, payload = self.request(
                    "POST", "/api/registry/register", body, status=400
                )
                self.assertFalse(payload["ok"])

    def test_concurrent_register_is_409(self):
        self.assertTrue(self.api.registry_lock.acquire(blocking=False))
        try:
            _code, text, payload = self.request(
                "POST", "/api/registry/register", {"root": str(self.game)}, status=409
            )
        finally:
            self.api.registry_lock.release()
        self.assertFalse(payload["ok"])
        self.assertIn("already", text.lower() + " " + payload["error"].lower())
        self.assertNotIn(DUMMY_KEY, text)

    def test_success_payload_and_activity_without_key_values(self):
        canned = {
            "ok": True,
            "already_correct": False,
            "install_path": registry.normalize_install_path(str(self.game)),
            "exe_path": registry.expected_exe_path(str(self.game)),
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "error": None,
        }
        with patch.object(registry, "register", return_value=canned):
            _code, text, payload = self.request(
                "POST", "/api/registry/register",
                {"root": str(self.game), "elevate": True},
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(
            set(payload), {"ok", "install_path", "exe_path", "views", "already_correct"}
        )
        self.assertEqual(payload["install_path"], canned["install_path"])
        self.assertNotIn(DUMMY_KEY, text)
        store = Store(self.db)
        try:
            rows = store.recent_activity(20)
        finally:
            store.close()
        matching = [row for row in rows if row["action"] == "registry.register"]
        self.assertTrue(matching)
        self.assertEqual(matching[0]["detail"], str(self.game))
        self.assertNotIn(DUMMY_KEY, json.dumps(rows))

    def test_failure_payload_has_only_paths_and_error(self):
        canned = {
            "ok": False,
            "error": "Elevation was cancelled or denied by Windows.",
            "views": {}, "install_path": "", "exe_path": "", "already_correct": False,
        }
        with patch.object(registry, "register", return_value=canned):
            _code, text, payload = self.request(
                "POST", "/api/registry/register", {"root": str(self.game)}
            )
        self.assertFalse(payload["ok"])
        self.assertIn("cancelled", payload["error"])
        self.assertNotIn("Install_Path", text)
        self.assertNotIn(DUMMY_KEY, text)

    def test_health_reports_version_0_5_0(self):
        _code, _text, health = self.request("GET", "/api/health", status=200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["version"], "0.5.0")
        self.assertEqual(health["db"], str(self.db))


class SettingsCardContractTests(unittest.TestCase):
    def test_manager_data_and_registry_cards_are_present(self):
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for element in (
            'id="settings-remove-data"', 'id="settings-registry-card"',
            'id="registry-register"', 'id="registry-refresh"',
            'id="registry-install-path"', 'id="registry-exe-path"',
            'id="registry-matches"', 'id="registry-views"',
            'id="registry-source-view"', 'id="registry-pill"',
        ):
            self.assertIn(element, html)
        self.assertIn("Remove manager data", html)
        self.assertIn("HKLM\\SOFTWARE\\Railsimulator.com\\RailWorks", html)
        self.assertIn("Install_Path", html)
        self.assertIn("EXE_Path", html)
        self.assertIn("UAC", html)
        self.assertIn("The RailWorks game folder is untouched", html)

    def test_ui_wires_the_existing_modal_and_registry_endpoints(self):
        js = (REPO_ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("click('settings-remove-data'", js)
        self.assertIn("openFreshReset($('settings-remove-data'))", js)
        self.assertIn("registry/status", js)
        self.assertIn("registry/register", js)
        self.assertIn("elevate:true", js)
        self.assertIn("esc(r.install_path", js)
        self.assertIn("esc(r.exe_path", js)
        self.assertNotIn("innerHTML=st.install_path", js)


class VersionTests(unittest.TestCase):
    def test_package_and_server_versions_are_0_5_0(self):
        self.assertEqual(tscmod.__version__, "0.5.0")
        self.assertEqual(APP_VERSION, "0.5.0")


if __name__ == "__main__":
    unittest.main()
