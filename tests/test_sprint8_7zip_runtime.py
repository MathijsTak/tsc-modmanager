"""Offline Sprint 8 checks: synthetic bytes, mocked platform and subprocesses."""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tscmod import config, containers, installer
from tscmod.containers import ExtractResult


class _FakeStore:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=""):
        return self.settings.get(key, default)

    def all_active_mod_files(self):
        return []


class WindowsBundleDiscoveryTests(unittest.TestCase):
    EXE = b"synthetic console executable"
    DLL = b"synthetic codecs library"
    RAR_FORMATS = b"Formats:\n 0 O Rar rar R a r !\n 0 O Rar5 rar R a r !\nCodecs:\n"

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.temp / "app"
        self.bundle = self.app / "vendor" / "7zip" / "windows-x64"
        self.bundle.mkdir(parents=True)
        self.exe = self.bundle / "7z.exe"
        self.dll = self.bundle / "7z.dll"
        self.restore_pair()
        self.store = Mock()
        self.store.get_setting.return_value = ""
        self.enterContext(patch.object(config, "_APP_ROOT", self.app, create=True))
        self.enterContext(patch.object(config, "_native_windows_x64", return_value=True, create=True))
        self.enterContext(patch.object(config.sys, "platform", "win32"))
        self.enterContext(patch.dict(os.environ, {"PATH": ""}))
        self.enterContext(patch.object(config, "_sevenzip_windows_dirs", return_value=[]))
        self.pins = {name: (len(data), hashlib.sha256(data).hexdigest())
                     for name, data in (("7z.exe", self.EXE), ("7z.dll", self.DLL))}
        self.enterContext(patch.object(config, "_SEVENZIP_BUNDLE_PINS", self.pins, create=True))
        self.run = self.enterContext(patch.object(config.subprocess, "run"))
        self.run.return_value = subprocess.CompletedProcess([], 0, self.RAR_FORMATS, b"")

    def restore_pair(self):
        self.exe.write_bytes(self.EXE)
        self.dll.write_bytes(self.DLL)
        self.exe.chmod(0o700)

    def external(self, name="7zz.exe"):
        path = self.temp / "external" / name
        path.parent.mkdir(exist_ok=True)
        path.touch(mode=0o700)
        return path

    def test_verified_pair_is_selected_only_for_rar_callers(self):
        external = self.external()
        self.store.get_setting.return_value = str(external)
        os.environ["PATH"] = str(external.parent)
        self.assertEqual(config.find_sevenzip(self.store), str(external))
        self.run.assert_not_called()
        self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(self.exe))
        self.assertEqual(self.run.call_args.args[0], [str(self.exe), "i", "-sccUTF-8"])
        self.assertEqual(self.run.call_args.kwargs["cwd"], self.bundle)

    def test_missing_wrong_length_and_same_length_substitutions_never_run(self):
        self.store.get_setting.return_value = str(self.exe)
        os.environ["PATH"] = str(self.bundle)
        for path in (self.exe, self.dll):
            for replacement in (None, b"short", b"!" * path.stat().st_size):
                with self.subTest(path=path.name, replacement=replacement):
                    if replacement is None:
                        path.unlink()
                    else:
                        path.write_bytes(replacement)
                    self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
                    self.assertIsNone(config.find_sevenzip(self.store))
                    self.run.assert_not_called()
                    self.restore_pair()

    def test_exact_notice_names_allowed_but_no_unapproved_siblings(self):
        (self.bundle / "License.txt").write_text("Synthetic notice", encoding="utf-8")
        for name in ("NOTICE.txt", "LGPL-2.1.txt", "unRarLicense.txt"):
            (self.bundle.parent / name).write_text("Synthetic notice", encoding="utf-8")
        self.assertIsNone(config.find_sevenzip(self.store))
        self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(self.exe))
        self.run.reset_mock()
        for name in ("Codecs", "Formats", "7z.exe.local", "7z.exe.manifest", "extra.dll", "license.TXT"):
            with self.subTest(name=name):
                item = self.bundle / name
                if item.exists():
                    continue  # Case-insensitive filesystems cannot add this distinct alias.
                if name in {"Codecs", "Formats", "7z.exe.local"}:
                    item.mkdir()
                else:
                    item.touch()
                self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
                self.run.assert_not_called()
                item.rmdir() if item.is_dir() else item.unlink()
        (self.bundle.parent / "other.dll").touch()
        self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.run.assert_not_called()

    def symlink(self, path, target, *, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Cannot create a synthetic link: {exc}")

    def test_exact_bytes_via_symlink_and_reparse_rejected(self):
        outside = self.temp / "dll-copy"
        self.dll.rename(outside)
        self.symlink(self.dll, outside)
        self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.dll.unlink()
        outside.rename(self.dll)
        real_lstat = Path.lstat
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT
        for candidate in (self.app, self.bundle.parent, self.bundle, self.dll):
            with self.subTest(candidate=candidate):
                def lstat(path):
                    result = real_lstat(path)
                    return SimpleNamespace(st_mode=result.st_mode, st_file_attributes=reparse) if path == candidate else result

                with patch.object(Path, "lstat", lstat):
                    self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.run.assert_not_called()

    def test_directory_link_and_resolved_alias_cannot_bypass_integrity(self):
        relocated = self.temp / "relocated"
        self.bundle.rename(relocated)
        self.symlink(self.bundle, relocated, directory=True)
        self.store.get_setting.return_value = str(self.exe)
        self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.bundle.unlink()
        relocated.rename(self.bundle)
        self.dll.write_bytes(b"tampered")
        alias = self.temp / "external-alias"
        self.symlink(alias, self.bundle, directory=True)
        self.store.get_setting.return_value = str(alias / self.exe.name)
        os.environ["PATH"] = str(alias)
        self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.run.assert_not_called()

    def test_falls_back_to_configured_then_absolute_path_without_cwd(self):
        self.dll.unlink()
        configured = self.external("chosen.exe")
        external = self.external("7zz.exe")
        (self.bundle / "7zz.exe").touch(mode=0o700)
        os.environ["PATH"] = os.pathsep.join(("", ".", "relative", str(self.bundle), str(external.parent)))
        self.store.get_setting.return_value = f'"{configured}"'
        self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(configured))
        configured.unlink()
        self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(external))
        self.assertEqual([call.args[0][0] for call in self.run.call_args_list], [str(configured), str(external)])
        os.environ["PATH"] = "."
        self.store.get_setting.return_value = str(external.relative_to(self.temp))
        self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))

    def test_broken_vendor_link_does_not_disable_external_tools(self):
        vendor = self.bundle.parent
        vendor.rename(self.temp / "saved-vendor")
        self.symlink(vendor, vendor, directory=True)
        external = self.external()
        os.environ["PATH"] = str(external.parent)
        self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(external))
        self.assertEqual(self.run.call_args.args[0][0], str(external))

    def test_rejects_non_exe_and_alternate_stream_before_probe(self):
        self.dll.unlink()
        for name in ("7z.cmd", "alternate.txt:7z.exe"):
            with self.subTest(name=name):
                # No need to create a named stream on native Windows.
                self.store.get_setting.return_value = str(self.temp / name)
                self.assertFalse(config._is_windows_executable_path(Path(self.store.get_setting.return_value)))
                self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.run.assert_not_called()

    def test_external_rar_requires_both_formats_and_never_probes_limited_cli(self):
        self.dll.unlink()
        limited = self.external("7za.exe")
        external = self.external("7zz.exe")
        self.store.get_setting.return_value = str(limited)
        os.environ["PATH"] = str(external.parent)
        self.run.return_value = subprocess.CompletedProcess([], 0, self.RAR_FORMATS.replace(b"Rar5", b"Other"), b"")
        self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][0], str(external))
        self.assertEqual(config.find_sevenzip(self.store), str(limited))

    def test_non_native_windows_and_linux_do_not_use_pair(self):
        self.store.get_setting.return_value = str(self.exe)
        with patch.object(config, "_native_windows_x64", return_value=False):
            self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
        linux_tool = self.external("7z")
        with patch.object(config.sys, "platform", "linux"), \
             patch.object(config.shutil, "which", side_effect={"7z": str(linux_tool)}.get):
            self.store.get_setting.return_value = ""
            self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(linux_tool))
        self.assertEqual([call.args[0][0] for call in self.run.call_args_list], [str(linux_tool)])

    def test_launch_revalidates_pair_after_discovery_and_does_not_spawn(self):
        tool = config.find_sevenzip(self.store, for_rar=True)
        self.assertEqual(tool, str(self.exe))
        self.dll.write_bytes(b"changed since discovery")
        self.run.reset_mock()
        source = self.temp / "synthetic.rar"
        source.write_bytes(b"Rar!\x1a\x07\x00")
        with patch.object(containers.subprocess, "Popen") as popen:
            result = containers.extract_rar_to(source, self.temp / "rar-out", tool)
        self.assertEqual(result.error_reason, containers.ArchiveReason.RAR_TOOL_MISSING)
        self.assertFalse((self.temp / "rar-out").exists())
        self.assertIsNotNone(containers.extract_7z_generic(source, self.temp / "7z-out", tool).error)
        popen.assert_not_called()
        self.run.assert_not_called()

    def test_after_rar_listing_revalidates_instead_of_starting_extraction(self):
        from test_rar_s7 import fake_listing, file_record, synthetic_rar4

        tool = config.find_sevenzip(self.store, for_rar=True)
        self.assertEqual(tool, str(self.exe))
        source = self.temp / "synthetic.rar"
        source.write_bytes(synthetic_rar4())

        def list_and_tamper(command, stdout, stderr, **kwargs):
            self.assertEqual(command[1], "l")
            self.assertEqual(kwargs["cwd"], self.bundle)
            self.assertEqual(kwargs["env"]["PATH"], "")
            stdout.write(fake_listing(file_record()))
            (self.bundle / "Formats").mkdir()
            return 0

        dest = self.temp / "rar-out"
        with patch.object(containers, "_rar_process", side_effect=list_and_tamper) as cli:
            result = containers.extract_rar_to(source, dest, tool)
        self.assertEqual(result.error_reason, containers.ArchiveReason.RAR_TOOL_MISSING)
        self.assertFalse(dest.exists())
        cli.assert_called_once()


class WindowsBundleCallSiteTests(unittest.TestCase):
    EXE = b"synthetic console executable"
    DLL = b"synthetic codecs library"
    RAR_FORMATS = b"Formats:\n 0 O Rar rar R a r !\n 0 O Rar5 rar R a r !\nCodecs:\n"

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.temp / "app"
        self.bundle = self.app / "vendor" / "7zip" / "windows-x64"
        self.bundle.mkdir(parents=True)
        self.exe = self.bundle / "7z.exe"
        self.dll = self.bundle / "7z.dll"
        self.exe.write_bytes(self.EXE)
        self.dll.write_bytes(self.DLL)
        self.exe.chmod(0o700)
        self.store = _FakeStore()
        self.enterContext(patch.object(config, "_APP_ROOT", self.app, create=True))
        self.enterContext(patch.object(config, "_native_windows_x64", return_value=True, create=True))
        self.enterContext(patch.object(config.sys, "platform", "win32"))
        self.enterContext(patch.dict(os.environ, {
            "PATH": "",
            "TSCMM_DATA": str(self.temp / "data"),
        }))
        self.enterContext(patch.object(config, "_sevenzip_windows_dirs", return_value=[]))
        self.pins = {name: (len(data), hashlib.sha256(data).hexdigest())
                     for name, data in (("7z.exe", self.EXE), ("7z.dll", self.DLL))}
        self.enterContext(patch.object(config, "_SEVENZIP_BUNDLE_PINS", self.pins, create=True))
        self.run = self.enterContext(patch.object(config.subprocess, "run"))
        self.run.return_value = subprocess.CompletedProcess([], 0, self.RAR_FORMATS, b"")

    def external_exe(self, name="7zz.exe"):
        path = self.temp / "external" / name
        path.parent.mkdir(exist_ok=True)
        path.touch(mode=0o700)
        return path

    def exe_fixture(self, name="setup.exe"):
        path = self.temp / name
        path.write_bytes(b"MZ" + b"\x00" * 32)
        return path

    def nested_exe_fixture(self, name="wrapper.zip"):
        path = self.temp / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("nested/setup.exe", b"MZ" + b"\x00" * 32)
        return path

    def rar_fixture(self, name="synthetic.rar"):
        path = self.temp / name
        path.write_bytes(b"Rar!\x1a\x07\x00")
        return path

    def test_top_level_benign_exe_does_not_select_or_launch_bundle(self):
        source = self.exe_fixture()
        with patch.object(installer, "extract_exe_with_7z") as extract_exe:
            plan = installer.analyze(self.store, str(source))
        extract_exe.assert_not_called()
        self.run.assert_not_called()
        self.assertEqual(plan["source_type"], "exe")
        self.assertTrue(plan["needs_run"])

    def test_nested_benign_exe_does_not_select_or_launch_bundle(self):
        source = self.nested_exe_fixture()
        with patch.object(installer, "extract_exe_with_7z") as extract_exe:
            plan = installer.analyze(self.store, str(source))
        extract_exe.assert_not_called()
        self.run.assert_not_called()
        self.assertEqual(plan["nested_depth"], 1)
        self.assertEqual(plan["source_type"], "exe")
        self.assertTrue(plan["needs_run"])

    def test_top_level_exe_uses_explicit_configured_external_only(self):
        external = self.external_exe()
        self.store.settings["sevenzip_path"] = str(external)
        source = self.exe_fixture()
        with patch.object(installer, "extract_exe_with_7z",
                          return_value=ExtractResult(kind="exe-unpacked")) as extract_exe:
            installer.analyze(self.store, str(source))
        extract_exe.assert_called_once()
        self.assertEqual(extract_exe.call_args.args[2], str(external))
        self.assertNotEqual(extract_exe.call_args.args[2], str(self.exe))
        self.run.assert_not_called()

    def test_nested_exe_uses_explicit_configured_external_only(self):
        external = self.external_exe()
        self.store.settings["sevenzip_path"] = str(external)
        source = self.nested_exe_fixture()
        with patch.object(installer, "extract_exe_with_7z",
                          return_value=ExtractResult(kind="exe-unpacked")) as extract_exe:
            installer.analyze(self.store, str(source))
        extract_exe.assert_called_once()
        self.assertEqual(extract_exe.call_args.args[2], str(external))
        self.assertNotEqual(extract_exe.call_args.args[2], str(self.exe))
        self.run.assert_not_called()

    def test_rar_call_site_still_selects_bundle(self):
        source = self.rar_fixture()
        with patch.object(installer, "extract_rar_to",
                          return_value=ExtractResult(kind="rar")) as extract_rar:
            plan = installer.analyze(self.store, str(source))
        extract_rar.assert_called_once()
        self.assertEqual(extract_rar.call_args.args[2], str(self.exe))
        self.assertEqual(plan["source_type"], "rar")
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][0], str(self.exe))
        self.assertEqual(self.run.call_args.kwargs["cwd"], self.bundle)

    def test_rar_call_site_preserves_explicit_configured_fallback(self):
        self.dll.unlink()  # Clean bundle no longer verifies.
        external = self.external_exe()
        self.store.settings["sevenzip_path"] = str(external)
        source = self.rar_fixture()
        with patch.object(installer, "extract_rar_to",
                          return_value=ExtractResult(kind="rar")) as extract_rar:
            installer.analyze(self.store, str(source))
        extract_rar.assert_called_once()
        self.assertEqual(extract_rar.call_args.args[2], str(external))
        self.assertEqual([call.args[0][0] for call in self.run.call_args_list], [str(external)])


class WindowsBundleProductionPinsTests(unittest.TestCase):
    def test_pins_match_independently_reviewed_26_06_payload(self):
        self.assertEqual(config._SEVENZIP_BUNDLE_PINS, {
            "7z.exe": (574464, "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76"),
            "7z.dll": (1897984, "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e"),
        })

    def test_extended_windows_paths_map_back_to_reserved_location(self):
        for extended, normal in (
            (r"\\?\C:\App\vendor\7zip\windows-x64\7z.exe", r"C:\App\vendor\7zip\windows-x64\7z.exe"),
            (r"\\?\UNC\host\share\app\vendor\7zip\7z.exe", r"\\host\share\app\vendor\7zip\7z.exe"),
        ):
            self.assertEqual(config._windows_path_without_prefix(PureWindowsPath(extended)), PureWindowsPath(normal))
