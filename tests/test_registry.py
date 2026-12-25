"""S5-03: registry module, elevation helper and API, without touching a real registry."""
from __future__ import annotations

import http.client
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tscmod import registry, server as server_module
from tscmod.server import serve
from tscmod.store import Store


class FakeWinreg:
    """A dict-backed stand-in for the Windows ``winreg`` module."""

    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002
    KEY_WOW64_32KEY = 0x0200
    KEY_WOW64_64KEY = 0x0100
    REG_SZ = 1

    def __init__(self):
        self.store: dict[tuple[str, str], dict[str, str]] = {}
        self.denied_read: set[str] = set()
        self.denied_write: set[str] = set()
        self.fail_set: set[str] = set()
        self.write_calls: list[tuple[str, str, str]] = []
        self.created: list[tuple[str, str]] = []

    def _view(self, access: int) -> str:
        if access & self.KEY_WOW64_64KEY:
            return "64"
        if access & self.KEY_WOW64_32KEY:
            return "32"
        return "default"

    def seed(self, view: str, install_path: str, exe_path: str) -> None:
        self.store[(view, registry.SUBKEY)] = {
            registry.INSTALL_VALUE: install_path,
            registry.EXE_VALUE: exe_path,
        }

    def OpenKey(self, hive, subkey, reserved, access):
        assert hive == self.HKEY_LOCAL_MACHINE
        view = self._view(access)
        if view in self.denied_read:
            raise PermissionError("access denied")
        key = (view, subkey)
        if key not in self.store:
            raise FileNotFoundError("missing key")
        return key

    def QueryValueEx(self, key, name):
        values = self.store.get(key, {})
        if name not in values:
            raise FileNotFoundError(name)
        return values[name], self.REG_SZ

    def CreateKeyEx(self, hive, subkey, reserved, access):
        assert hive == self.HKEY_LOCAL_MACHINE
        view = self._view(access)
        self.created.append((view, subkey))
        if view in self.denied_write:
            raise PermissionError("access denied")
        key = (view, subkey)
        self.store.setdefault(key, {})
        return key

    def SetValueEx(self, key, name, reserved, kind, value):
        assert kind == self.REG_SZ
        if key[0] in self.fail_set:
            raise PermissionError("value write denied")
        self.store.setdefault(key, {})[name] = value
        self.write_calls.append((key[0], name, value))

    def CloseKey(self, key):
        return None


class RegistryTestBase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-reg-")
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name).resolve()
        self.game = self.tmp / "RailWorks"
        (self.game / "Assets").mkdir(parents=True)
        (self.game / registry.EXE_NAME).write_bytes(b"MZ fake")
        self.fake = FakeWinreg()
        self._saved_winreg = sys.modules.get("winreg")
        sys.modules["winreg"] = self.fake
        self.addCleanup(self._restore_winreg)
        platform = patch.object(registry, "_is_windows", return_value=True)
        platform.start()
        self.addCleanup(platform.stop)

    def _restore_winreg(self):
        if self._saved_winreg is None:
            sys.modules.pop("winreg", None)
        else:
            sys.modules["winreg"] = self._saved_winreg

    def norm(self, path=None) -> str:
        return registry.normalize_install_path(str(path or self.game))


class PathTests(unittest.TestCase):
    def test_normalize_forward_slashes_and_dotdot(self):
        self.assertEqual(
            registry.normalize_install_path("D:/Games/Steam/../RailWorks/"),
            "D:\\Games\\RailWorks\\",
        )

    def test_normalize_exactly_one_trailing_separator(self):
        self.assertEqual(
            registry.normalize_install_path("D:\\Games\\RailWorks\\\\"),
            "D:\\Games\\RailWorks\\",
        )

    def test_expected_exe_path_matches_vendor_convention(self):
        self.assertEqual(
            registry.expected_exe_path("D:\\Games\\RailWorks"),
            "D:\\Games\\RailWorks\\RailWorks.exe",
        )

    def test_empty_path_is_rejected(self):
        for value in ("", "   ", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    registry.normalize_install_path(value)


class ReadTests(RegistryTestBase):
    def test_reads_both_views_and_prefers_a_validating_one(self):
        other = self.tmp / "Elsewhere"
        other.mkdir()
        self.fake.seed("32", str(other) + "/", str(other / registry.EXE_NAME))
        self.fake.seed("64", str(self.game), str(self.game / registry.EXE_NAME))
        read = registry.read_values()
        self.assertTrue(read["views"]["32"]["ok"])
        self.assertTrue(read["views"]["64"]["ok"])
        self.assertEqual(read["source_view"], "64")  # 32 does not contain RailWorks.exe
        self.assertEqual(read["install_path"], str(self.game))

    def test_missing_key_is_tolerated(self):
        read = registry.read_values()
        self.assertFalse(read["views"]["32"]["ok"])
        self.assertFalse(read["views"]["64"]["ok"])
        self.assertIn("not present", read["views"]["32"]["error"])
        self.assertEqual(read["source_view"], "")

    def test_access_denied_in_one_view_is_tolerated(self):
        self.fake.seed("32", str(self.game), str(self.game / registry.EXE_NAME))
        self.fake.denied_read.add("64")
        read = registry.read_values()
        self.assertTrue(read["views"]["32"]["ok"])
        self.assertFalse(read["views"]["64"]["ok"])
        self.assertIn("Access denied", read["views"]["64"]["error"])
        self.assertEqual(read["source_view"], "32")

    def test_non_string_values_are_reported_not_raised(self):
        self.fake.store[("32", registry.SUBKEY)] = {
            registry.INSTALL_VALUE: "D:\\RailWorks\\",
            registry.EXE_VALUE: 42,
        }
        read = registry.read_values()
        self.assertFalse(read["views"]["32"]["ok"])
        self.assertIn("REG_SZ", read["views"]["32"]["error"])


class WriteTests(RegistryTestBase):
    def test_writes_both_views_to_the_fixed_subkey(self):
        written = registry.write_values(str(self.game))
        self.assertEqual(written["status"], "ok")
        self.assertTrue(written["ok"])
        expected_install = self.norm()
        expected_exe = registry.expected_exe_path(str(self.game))
        for view in ("32", "64"):
            values = self.fake.store[(view, registry.SUBKEY)]
            self.assertEqual(values[registry.INSTALL_VALUE], expected_install)
            self.assertEqual(values[registry.EXE_VALUE], expected_exe)
        self.assertEqual({subkey for _, subkey in self.fake.created}, {registry.SUBKEY})

    def test_partial_view_failure_is_not_success(self):
        self.fake.denied_write.add("64")
        written = registry.write_values(str(self.game))
        self.assertEqual(written["status"], "partial")
        self.assertFalse(written["ok"])
        self.assertIn("64-bit", written["error"])
        self.assertIn(registry.INSTALL_VALUE, self.fake.store[("32", registry.SUBKEY)])

    def test_value_write_failure_is_partial(self):
        self.fake.fail_set.add("32")
        written = registry.write_values(str(self.game))
        self.assertEqual(written["status"], "partial")
        self.assertIn("32-bit", written["error"])

    def test_never_deletes_other_values(self):
        self.fake.store[("32", registry.SUBKEY)] = {"Something_Else": "keep me"}
        registry.write_values(str(self.game))
        self.assertEqual(self.fake.store[("32", registry.SUBKEY)]["Something_Else"], "keep me")

    def test_invalid_root_raises_before_writing(self):
        empty = self.tmp / "Empty"
        empty.mkdir()
        with self.assertRaises(ValueError) as ctx:
            registry.register(str(empty), elevate=False)
        self.assertIn(registry.EXE_NAME, str(ctx.exception))
        self.assertEqual(self.fake.write_calls, [])
        self.assertEqual(self.fake.store, {})


class ValidationTests(RegistryTestBase):
    def test_validation_rejections(self):
        empty = self.tmp / "NoExe"
        empty.mkdir()
        file_path = self.tmp / "afile.txt"
        file_path.write_text("x", encoding="utf-8")
        missing = self.tmp / "Missing"
        cases = [
            (str(empty), "does not contain"),
            (str(file_path), "is a file"),
            (str(missing), "does not exist"),
            ("", "No RailWorks folder"),
        ]
        launcher_calls = []
        with patch.object(registry, "_shell_execute", side_effect=lambda params: launcher_calls.append(params) or 42):
            for root, needle in cases:
                with self.subTest(root=root):
                    with self.assertRaises(ValueError) as ctx:
                        registry.register(root)
                    self.assertIn(needle, str(ctx.exception))
        self.assertEqual(launcher_calls, [])
        self.assertEqual(self.fake.write_calls, [])

    def test_validation_accepts_the_game_folder(self):
        install, path = registry.validate_root(str(self.game))
        self.assertEqual(install, self.norm())
        self.assertEqual(path, self.game)

    def test_symlinked_root_is_rejected(self):
        link = self.tmp / "RailWorksLink"
        try:
            os.symlink(self.game, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        with self.assertRaises(ValueError) as ctx:
            registry.validate_root(str(link))
        self.assertIn("link", str(ctx.exception))
        with patch.object(registry, "_shell_execute") as launcher:
            with self.assertRaises(ValueError):
                registry.register(str(link))
        launcher.assert_not_called()
        self.assertEqual(self.fake.write_calls, [])

    def test_linked_exe_is_rejected(self):
        real = self.tmp / "real-railworks.bin"
        real.write_bytes(b"MZ")
        other = self.tmp / "LinkedGame"
        other.mkdir()
        try:
            os.symlink(real, other / registry.EXE_NAME)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        with self.assertRaises(ValueError) as ctx:
            registry.validate_root(str(other))
        self.assertIn("link", str(ctx.exception))


class StatusTests(RegistryTestBase):
    def test_status_reports_matching_view_and_elevation_need(self):
        self.fake.seed("32", str(self.game), str(self.game / registry.EXE_NAME))
        state = registry.status(str(self.game))
        self.assertTrue(state["supported"])
        self.assertEqual(state["install_path"], str(self.game))
        self.assertTrue(state["matches_saved_root"])
        self.assertTrue(state["exe_exists"])
        self.assertFalse(state["already_correct"])
        self.assertTrue(state["needs_elevation"])
        self.assertIn("not present", state["views"]["64"]["error"])
        self.assertTrue(state["readable"])
        self.assertIsNone(state["status_error"])
        self.assertIsNone(state["error"])

    def test_status_already_correct_skips_elevation(self):
        for view in ("32", "64"):
            self.fake.seed(view, self.norm(), registry.expected_exe_path(str(self.game)))
        state = registry.status(str(self.game))
        self.assertTrue(state["already_correct"])
        self.assertFalse(state["needs_elevation"])

    def test_register_short_circuits_when_both_views_match(self):
        for view in ("32", "64"):
            self.fake.seed(view, str(self.game) + "\\", registry.expected_exe_path(str(self.game)))
        with patch.object(registry, "_shell_execute") as launcher:
            result = registry.register(str(self.game))
        self.assertTrue(result["ok"])
        self.assertTrue(result["already_correct"])
        launcher.assert_not_called()
        self.assertEqual(self.fake.write_calls, [])

    def test_read_failure_keeps_support_and_registration_possible(self):
        with patch.object(registry, "read_values", side_effect=PermissionError("denied")):
            state = registry.status(str(self.game))
            written = registry.register(str(self.game), elevate=False)
        self.assertTrue(state["supported"])
        self.assertFalse(state["readable"])
        self.assertIn("Could not read the registry", state["status_error"])
        self.assertEqual(state["status_error"], state["error"])
        self.assertEqual(state["views"], {})
        self.assertTrue(state["needs_elevation"])
        self.assertTrue(written["ok"])
        self.assertEqual(written["status"], "ok")


class ElevationTests(RegistryTestBase):
    def _launcher(self, payload=None, *, code=42, raw=None, custom=None, record=None, echo_nonce=True):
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
                record["dir"] = str(request_path.parent)
                record["mode"] = stat.S_IMODE(os.stat(request_path.parent).st_mode)
                record["request"] = request
                record["params"] = params
            if custom is not None:
                custom(result_path)
            elif raw is not None:
                result_path.write_bytes(raw)
            elif payload is not None:
                data = dict(payload)
                if echo_nonce and isinstance(request, dict) and "nonce" not in data:
                    data["nonce"] = request.get("nonce", "")
                result_path.write_text(json.dumps(data), encoding="utf-8")
            return code
        return stub

    def test_success_writes_private_request_and_reads_result(self):
        record: dict = {}
        payload = {
            "ok": True,
            "error": None,
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "install_path": self.norm(),
            "exe_path": registry.expected_exe_path(str(self.game)),
        }
        with patch.object(registry, "_shell_execute", self._launcher(payload, record=record)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertTrue(result["ok"])
        self.assertEqual(result["views"], payload["views"])
        self.assertEqual(record["mode"], 0o700)
        self.assertEqual(record["request"]["root"], self.norm())
        self.assertIsInstance(record["request"]["nonce"], str)
        self.assertTrue(record["request"]["nonce"])
        self.assertFalse(os.path.exists(record["dir"]))
        self.assertTrue(record["params"].startswith('-I "'))
        self.assertIn(str(Path(registry.__file__).resolve()), record["params"])
        self.assertNotIn("-m ", record["params"])
        self.assertNotIn("shell=True", record["params"])

    def test_error_result_is_reported(self):
        payload = {"ok": False, "error": "Access is denied.", "views": {}}
        with patch.object(registry, "_shell_execute", self._launcher(payload)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("Access is denied.", result["error"])

    def test_cancel_code_maps_to_clear_message(self):
        with patch.object(registry, "_shell_execute", self._launcher(code=5)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("cancelled", result["error"])

    def test_other_shell_errors_are_reported(self):
        with patch.object(registry, "_shell_execute", self._launcher(code=2)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["error"])

    def test_timeout_is_an_explicit_failure(self):
        with patch.object(registry, "_shell_execute", self._launcher()):
            result = registry.register_with_elevation(str(self.game), timeout=0.15, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("did not finish", result["error"])

    def test_malformed_result_is_rejected(self):
        with patch.object(registry, "_shell_execute", self._launcher(raw=b"{not json")):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("could not be read", result["error"])

    def test_oversized_result_is_rejected(self):
        with patch.object(registry, "_shell_execute", self._launcher(raw=b"x" * (registry.MAX_RESULT_BYTES + 1))):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("too large", result["error"])

    def test_symlinked_result_is_rejected(self):
        target = self.tmp / "outside.json"
        target.write_text(json.dumps({"ok": True, "views": {}}), encoding="utf-8")

        def make_link(result_path: Path):
            os.symlink(target, result_path)

        with patch.object(registry, "_shell_execute", self._launcher(custom=make_link)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("link", result["error"])

    def test_register_uses_elevation_only_after_validation(self):
        payload = {
            "ok": True,
            "error": None,
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "install_path": self.norm(),
            "exe_path": registry.expected_exe_path(str(self.game)),
        }
        with patch.object(registry, "_shell_execute", side_effect=self._launcher(payload)) as launcher:
            result = registry.register(str(self.game), timeout=2, poll_interval=0.01)
            self.assertTrue(result["ok"])
            launcher.assert_called_once()

    def test_forged_ok_true_is_rejected(self):
        paths = {
            "install_path": self.norm(),
            "exe_path": registry.expected_exe_path(str(self.game)),
        }
        cases = {
            "no views": {"ok": True},
            "one view only": {"ok": True, "views": {"32": {"ok": True}}, **paths},
            "one view failed": {
                "ok": True,
                "views": {"32": {"ok": True}, "64": {"ok": False, "error": "Access is denied."}},
                **paths,
            },
            "views not dicts": {"ok": True, "views": {"32": True, "64": True}, **paths},
        }
        for label, payload in cases.items():
            with self.subTest(case=label):
                with patch.object(registry, "_shell_execute", self._launcher(payload)):
                    result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
                self.assertFalse(result["ok"])
                self.assertIn("did not confirm both registry views", result["error"])

    def test_result_without_the_request_nonce_is_rejected(self):
        payload = {
            "ok": True,
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "install_path": self.norm(),
            "exe_path": registry.expected_exe_path(str(self.game)),
        }
        with patch.object(registry, "_shell_execute", self._launcher(payload, echo_nonce=False)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("did not match this request", result["error"])

    def test_result_for_another_folder_is_rejected(self):
        other = self.tmp / "OtherGame"
        other.mkdir()
        payload = {
            "ok": True,
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "install_path": registry.normalize_install_path(str(other)),
            "exe_path": registry.expected_exe_path(str(other)),
        }
        with patch.object(registry, "_shell_execute", self._launcher(payload)):
            result = registry.register_with_elevation(str(self.game), timeout=2, poll_interval=0.01)
        self.assertFalse(result["ok"])
        self.assertIn("did not match the requested folder", result["error"])


class HelperLaunchTests(RegistryTestBase):
    def test_params_use_isolated_absolute_script_and_never_dash_m(self):
        script = str(Path(registry.__file__).resolve())
        params = registry._shell_params("C:\\req.json", "C:\\res.json")
        self.assertTrue(params.startswith('-I "'))
        self.assertIn(script, params)
        self.assertNotIn("-m ", params)
        self.assertIn('--request "C:\\req.json"', params)
        self.assertIn('--result "C:\\res.json"', params)

    def test_shadow_tscmod_in_cwd_is_not_imported(self):
        shadow = self.tmp / "shadow"
        (shadow / "tscmod").mkdir(parents=True)
        marker = self.tmp / "hijacked.txt"
        (shadow / "tscmod" / "registry.py").write_text(
            "import os\n"
            "open(os.environ['SHADOW_MARKER'], 'w').write('hijacked')\n"
            "import argparse\n"
            "parser = argparse.ArgumentParser()\n"
            "parser.add_argument('--request')\n"
            "parser.add_argument('--result')\n"
            "parser.parse_args()\n",
            encoding="utf-8",
        )
        env = {**os.environ, "PYTHONPATH": str(shadow), "SHADOW_MARKER": str(marker)}
        proc = subprocess.run(
            [sys.executable, "-I", str(registry._helper_script()), "--help"],
            cwd=str(shadow), env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(marker.exists(), "a shadow tscmod in the cwd was imported")
        self.assertIn("--request", proc.stdout)

    def test_shell_execute_uses_fixed_app_root_directory(self):
        calls: dict = {}

        class FakeShell32:
            def ShellExecuteW(self, hwnd, verb, executable, params, directory, show):
                calls.update(verb=verb, executable=executable, params=params,
                             directory=directory, show=show)
                return 42

        fake_ctypes = types.ModuleType("ctypes")
        fake_ctypes.windll = types.SimpleNamespace(shell32=FakeShell32())
        with patch.dict(sys.modules, {"ctypes": fake_ctypes}):
            code = registry._shell_execute('-I "script" --request "r" --result "s"')
        self.assertEqual(code, 42)
        self.assertEqual(calls["verb"], "runas")
        self.assertEqual(calls["executable"], sys.executable)
        self.assertEqual(calls["directory"], str(Path(registry.__file__).resolve().parent.parent))
        self.assertEqual(calls["show"], 1)


class PlatformTests(unittest.TestCase):
    def test_everything_is_unsupported_off_windows(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-reg-plat-")
        self.addCleanup(directory.cleanup)
        game = Path(directory.name) / "RailWorks"
        game.mkdir()
        (game / registry.EXE_NAME).write_bytes(b"MZ")
        with patch.object(registry, "_is_windows", return_value=False):
            with self.assertRaises(registry.RegistryUnsupported):
                registry.read_values()
            with self.assertRaises(registry.RegistryUnsupported):
                registry.write_values(str(game))
            with self.assertRaises(registry.RegistryUnsupported):
                registry.register(str(game))
            state = registry.status(str(game))
        self.assertFalse(state["supported"])
        self.assertEqual(state["views"], {})
        self.assertFalse(state["needs_elevation"])
        self.assertIn("Windows", state["error"])

    def test_validation_still_runs_before_the_platform_check(self):
        with patch.object(registry, "_is_windows", return_value=False):
            with self.assertRaises(ValueError):
                registry.register(str(Path(tempfile.gettempdir()) / "does-not-exist-tscmm"))


class ChildTests(RegistryTestBase):
    def _request(self, payload) -> Path:
        path = self.tmp / "request.json"
        path.write_bytes(payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8"))
        return path

    def test_child_revalidates_and_refuses_missing_folder(self):
        request = self._request({"root": str(self.tmp / "Missing")})
        result_path = self.tmp / "child-result.json"
        code = registry._run_child(str(request), str(result_path))
        self.assertEqual(code, 1)
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertFalse(payload["ok"])
        self.assertIn("does not exist", payload["error"])
        self.assertEqual(self.fake.write_calls, [])

    def test_child_writes_values_and_result(self):
        request = self._request({"root": str(self.game)})
        result_path = self.tmp / "child-ok.json"
        code = registry._run_child(str(request), str(result_path))
        self.assertEqual(code, 0)
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(set(payload["views"]), {"32", "64"})
        self.assertEqual(len(self.fake.write_calls), 4)  # two values x two views

    def test_child_rejects_malformed_request(self):
        request = self._request(b"{bad json")
        result_path = self.tmp / "child-bad.json"
        code = registry._run_child(str(request), str(result_path))
        self.assertEqual(code, 1)
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertFalse(payload["ok"])
        self.assertIn("could not be read", payload["error"])

    def test_child_exits_two_on_unsupported_platform(self):
        request = self._request({"root": str(self.game)})
        result_path = self.tmp / "child-unsupported.json"
        with patch.object(registry, "_is_windows", return_value=False):
            code = registry._run_child(str(request), str(result_path))
        self.assertEqual(code, 2)
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertFalse(payload["ok"])
        self.assertIn("Windows", payload["error"])


class RegistryApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-reg-api-")
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name).resolve()
        self.data = self.tmp / "Manager Data"
        self.db = self.data / "modmanager.db"
        self.game = self.tmp / "RailWorks"
        self.game.mkdir()
        (self.game / registry.EXE_NAME).write_bytes(b"MZ fake")
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.api = serve(port=0, host="127.0.0.1", db_path=str(self.db))
        self.addCleanup(self.api.server_close)
        self.thread = threading.Thread(target=self.api.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        store = Store(self.db)
        try:
            store.set_setting("railworks_root", str(self.game))
        finally:
            store.close()

    def stop_server(self):
        self.api.shutdown()
        self.thread.join(timeout=5)

    def request(self, method: str, path: str, data=None, *, status=200) -> dict:
        with closing(http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=15)) as client:
            body = None if data is None else json.dumps(data).encode("utf-8")
            client.request(method, path, body, {"Content-Type": "application/json", "X-TSC-Local": "1"})
            with client.getresponse() as response:
                raw = response.read()
                self.assertEqual(response.status, status, raw.decode("utf-8", errors="replace"))
                return json.loads(raw)

    def test_status_defaults_to_saved_root_and_reports_unsupported(self):
        payload = self.request("GET", "/api/registry/status")
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["supported"])
        self.assertEqual(payload["views"], {})
        with_root = self.request("GET", "/api/registry/status?root=" + str(self.game).replace("/", "%2F"))
        self.assertFalse(with_root["supported"])

    def test_register_is_501_on_unsupported_platform(self):
        payload = self.request("POST", "/api/registry/register", {"root": str(self.game)}, status=501)
        self.assertFalse(payload["ok"])
        self.assertIn("Windows", payload["error"])
        self.assertFalse(self.api.registry_in_flight)

    def test_invalid_root_is_400_before_platform_check(self):
        empty = self.tmp / "NoExe"
        empty.mkdir()
        payload = self.request("POST", "/api/registry/register", {"root": str(empty)}, status=400)
        self.assertFalse(payload["ok"])
        self.assertIn(registry.EXE_NAME, payload["error"])

    def test_bad_arguments_are_400(self):
        for body in ({}, {"root": ""}, {"root": str(self.game), "elevate": "yes"},
                     {"root": str(self.game), "elevate": 1}):
            with self.subTest(body=body):
                payload = self.request("POST", "/api/registry/register", body, status=400)
                self.assertFalse(payload["ok"])

    def test_concurrent_register_is_409(self):
        self.assertTrue(self.api.registry_lock.acquire(blocking=False))
        try:
            payload = self.request("POST", "/api/registry/register", {"root": str(self.game)}, status=409)
        finally:
            self.api.registry_lock.release()
        self.assertIn("already", payload["error"])

    def test_success_payload_and_activity(self):
        canned = {
            "ok": True,
            "already_correct": False,
            "install_path": registry.normalize_install_path(str(self.game)),
            "exe_path": registry.expected_exe_path(str(self.game)),
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "error": None,
        }
        with patch.object(registry, "register", return_value=canned) as registered:
            payload = self.request(
                "POST", "/api/registry/register", {"root": str(self.game), "elevate": False},
            )
        registered.assert_called_once_with(str(self.game), elevate=False)
        self.assertTrue(payload["ok"])
        self.assertEqual(set(payload), {"ok", "install_path", "exe_path", "views", "already_correct"})
        self.assertEqual(payload["views"], canned["views"])
        store = Store(self.db)
        try:
            actions = [(row["action"], row["detail"]) for row in store.recent_activity(10)]
        finally:
            store.close()
        self.assertIn(("registry.register", str(self.game)), actions)

    def test_failed_register_returns_error_without_key_values(self):
        canned = {"ok": False, "error": "Elevation was cancelled or denied by Windows.",
                  "views": {}, "install_path": "", "exe_path": "", "already_correct": False}
        with patch.object(registry, "register", return_value=canned):
            payload = self.request("POST", "/api/registry/register", {"root": str(self.game)})
        self.assertFalse(payload["ok"])
        self.assertIn("cancelled", payload["error"])
        self.assertNotIn("Install_Path", json.dumps(payload))
        self.assertFalse(self.api.registry_in_flight)

    def test_register_requires_local_origin_headers(self):
        with closing(http.client.HTTPConnection("127.0.0.1", self.api.server_port, timeout=15)) as client:
            body = json.dumps({"root": str(self.game)}).encode("utf-8")
            client.request("POST", "/api/registry/register", body, {"Content-Type": "application/json"})
            with client.getresponse() as response:
                raw = response.read()
                self.assertEqual(response.status, 403, raw.decode("utf-8", errors="replace"))
                payload = json.loads(raw)
        self.assertFalse(payload["ok"])
        self.assertIn("local", payload["error"].lower())

    def test_register_does_not_hold_a_store_open_during_the_uac_wait(self):
        active = {"count": 0}

        class TrackingStore(Store):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                active["count"] += 1

            def close(self):
                if not getattr(self, "_tracked_closed", False):
                    active["count"] -= 1
                    self._tracked_closed = True
                super().close()

        canned = {
            "ok": True,
            "already_correct": False,
            "install_path": registry.normalize_install_path(str(self.game)),
            "exe_path": registry.expected_exe_path(str(self.game)),
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "error": None,
        }
        seen: list[int] = []

        def fake_register(root, elevate=True):
            seen.append(active["count"])
            return canned

        with patch.object(server_module, "Store", TrackingStore), \
                patch.object(registry, "register", side_effect=fake_register):
            payload = self.request("POST", "/api/registry/register", {"root": str(self.game)})
        self.assertTrue(payload["ok"])
        self.assertEqual(seen, [0])
        self.assertEqual(active["count"], 0)

    def test_reset_is_409_while_registration_is_in_flight(self):
        canned = {
            "ok": True,
            "already_correct": False,
            "install_path": registry.normalize_install_path(str(self.game)),
            "exe_path": registry.expected_exe_path(str(self.game)),
            "views": {"32": {"ok": True}, "64": {"ok": True}},
            "error": None,
        }
        seen: dict = {}

        def fake_register(root, elevate=True):
            seen["flag"] = self.api.registry_in_flight
            inner = self.request(
                "POST", "/api/fresh/reset",
                {"confirm": "FRESH", "keep_settings": True, "keep_keys": True},
                status=409,
            )
            seen["error"] = inner.get("error", "")
            return canned

        with patch.object(registry, "register", side_effect=fake_register):
            payload = self.request("POST", "/api/registry/register", {"root": str(self.game)})
        self.assertTrue(payload["ok"])
        self.assertTrue(seen["flag"])
        self.assertIn("registry", seen["error"].lower())
        self.assertFalse(self.api.registry_in_flight)
        # The lock and flag are released: a normal reset works afterwards.
        reset = self.request(
            "POST", "/api/fresh/reset",
            {"confirm": "FRESH", "keep_settings": True, "keep_keys": True},
        )
        self.assertTrue(Path(reset["archive_path"]).is_dir())


if __name__ == "__main__":
    unittest.main()
