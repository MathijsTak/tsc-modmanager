"""Synthetic regression coverage for the explicit Windows release target."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGER = ROOT / "tools/make_release.py"
PREPARER = ROOT / "tools/prepare_7zip_bundle.py"
WINDOWS = "vendor/7zip/windows-x64/"
SOURCE = "7z2606-src.tar.xz"


def digest(data):
    return len(data), hashlib.sha256(data).hexdigest()


def pe(dll=False):
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 64)
    struct.pack_into("<4sHHIIIHHH", data, 64, b"PE\0\0", 0x8664, 1, 0, 0, 0, 240,
                     0x2002 if dll else 0x2, 0x20B)
    return bytes(data)


class WindowsReleaseTests(unittest.TestCase):
    def setUp(self):
        loaded = runpy.run_path(str(PACKAGER))
        self.packager = loaded['main'].__globals__
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage = self.root / "stage"
        self.stage.mkdir(mode=0o700)
        if os.name == "posix":
            self.stage.chmod(0o700)
        self.data = {
            WINDOWS + "7z.exe": pe(),
            WINDOWS + "7z.dll": pe(dll=True),
            WINDOWS + "License.txt": b"synthetic upstream terms\n",
            "vendor/7zip/LGPL-2.1.txt": b"synthetic LGPL\n",
            "vendor/7zip/unRarLicense.txt": b"synthetic unRAR terms\n",
            SOURCE: b"synthetic source attachment\n",
        }
        for rel, content in self.data.items():
            path = self.stage / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        keys = {rel: digest(content) for rel, content in self.data.items() if rel != SOURCE}
        self.patches = {"BUNDLE_PINS": keys, "SOURCE_PIN": digest(self.data[SOURCE])}

    def call(self, *args):
        argv = [str(PACKAGER), *map(str, args)]
        with patch.dict(self.packager, self.patches), patch("sys.argv", argv):
            return self.packager["main"]()

    def test_bundled_build_and_attachment_match_manifest_and_rebuild(self):
        outputs = [self.root / "one", self.root / "two"]
        for out in outputs:
            self.assertEqual(self.call("--windows-7zip-stage", self.stage, "--output-dir", out), 0)
        archive = f"TSC-ModManager-{self.packager['VERSION']}-windows-x64.zip"
        notice = "vendor/7zip/NOTICE.txt"
        with zipfile.ZipFile(outputs[0] / archive) as zf:
            prefix = "tsc-modmanager/"
            manifest = json.loads(zf.read(prefix + "RELEASE.json"))
            expected = set(self.packager['INCLUDE']) | (set(self.data) - {SOURCE}) | {notice}
            self.assertEqual(set(zf.namelist()), {prefix + x for x in expected | {"RELEASE.json"}})
            self.assertEqual(len(zf.namelist()), len(expected) + 1)
            self.assertEqual({e['path'] for e in manifest['files']}, expected)
            for item in manifest['files']:
                self.assertEqual(digest(zf.read(prefix + item['path'])), (item['size'], item['sha256']))
            for name, data in self.data.items():
                if name != SOURCE:
                    self.assertEqual(zf.read(prefix + name), data)
            terms = zf.read(prefix + notice).decode()
            for needle in ("GNU LGPL", "unRAR", "https://www.7-zip.org/", SOURCE,
                           digest(self.data[SOURCE])[1], "DOC/readme.txt", "same release"):
                self.assertIn(needle, terms)
            self.assertEqual(manifest['source_attachment']['filename'], SOURCE)
            self.assertEqual(manifest['source_attachment']['sha256'], digest(self.data[SOURCE])[1])
        for name in (archive, SOURCE, 'RELEASE.json', 'MANIFEST.sha256'):
            self.assertEqual((outputs[0] / name).read_bytes(), (outputs[1] / name).read_bytes())
        self.assertEqual((outputs[0] / SOURCE).read_bytes(), self.data[SOURCE])
        self.assertIn(f"{digest(self.data[SOURCE])[1]}  {SOURCE}\n", (outputs[0] / 'MANIFEST.sha256').read_text())

    def test_dry_run_verifies_official_input_contract_and_writes_nothing(self):
        out = self.root / "dry-run"
        self.assertEqual(self.call("--dry-run", "--windows-7zip-stage", self.stage, "--output-dir", out), 0)
        self.assertFalse(out.exists())
        (self.stage / SOURCE).write_bytes(b"different attachment")
        with self.assertRaisesRegex(SystemExit, "7z2606-src.tar.xz"):
            self.call("--dry-run", "--windows-7zip-stage", self.stage, "--output-dir", out)
        self.assertFalse(out.exists())

    def test_binary_exceptions_are_not_available_in_source_audit(self):
        for name in (WINDOWS + "7z.exe", WINDOWS + "7z.dll", WINDOWS + "7za.exe",
                     "tests/fixtures/input.exe", "tests/fixtures/input.dll", "tests/fixtures/" + SOURCE,
                     WINDOWS + "License.txt"):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.packager['audit'](name)
        self.assertEqual(self.call("--check"), 0)

    def test_missing_case_alias_or_extra_component_refuses_before_output(self):
        binary = self.stage / (WINDOWS + "7z.dll")
        binary.unlink()
        dest = self.root / "refused"
        with self.assertRaises(SystemExit):
            self.call("--windows-7zip-stage", self.stage, "--output-dir", dest)
        binary.write_bytes(self.data[WINDOWS + "7z.dll"])
        for rel in (WINDOWS + "7Z.DLL", WINDOWS + "Codecs", WINDOWS + "Formats",
                    WINDOWS + "7zFM.exe", "vendor/other", "extra.txt"):
            with self.subTest(rel=rel):
                extra = self.stage / rel
                try:
                    if rel.endswith(("Codecs", "Formats")):
                        extra.mkdir()
                    else:
                        extra.write_text("unexpected", encoding="utf-8")
                    with self.assertRaises(SystemExit):
                        self.call("--windows-7zip-stage", self.stage, "--output-dir", dest)
                finally:
                    if extra.is_dir():
                        extra.rmdir()
                    else:
                        extra.unlink()
        self.assertFalse(dest.exists())

    def test_archives_exact_verified_bytes_without_reopening_the_stage(self):
        original = self.packager['read_windows_stage']
        path = self.stage / (WINDOWS + "7z.dll")

        def verify_then_swap(stage):
            verified = original(stage)
            path.write_bytes(b"not the verified DLL")
            return verified

        dest = self.root / "snapshot"
        with patch.dict(self.packager, {"read_windows_stage": verify_then_swap}):
            self.assertEqual(self.call("--windows-7zip-stage", self.stage, "--output-dir", dest), 0)
        archive = f"TSC-ModManager-{self.packager['VERSION']}-windows-x64.zip"
        with zipfile.ZipFile(dest / archive) as zf:
            self.assertEqual(zf.read("tsc-modmanager/" + WINDOWS + "7z.dll"), self.data[WINDOWS + "7z.dll"])

    def test_extracts_embedded_stream_only_with_the_fixed_native_tool(self):
        if not PREPARER.exists():
            self.skipTest("build-side package preparation tool does not ship")
        with patch.object(sys, "path", [str(PREPARER.parent), *sys.path]):
            loaded = runpy.run_path(str(PREPARER))
        preparer = loaded['extract_windows'].__globals__
        marker = b"7z\xbc\xaf'\x1c"
        sfx = b'MZ' + b'\0' * (preparer['SFX_PAYLOAD_OFFSET'] - 2) + marker

        def fake_linux_native(argv, **kwargs):
            tool = Path(argv[0])
            self.assertEqual(tool, self.root / "7zz")
            self.assertEqual(tool.read_bytes(), b"synthetic native tool never executed")
            self.assertEqual(argv[-3:-1], ["--", str(self.root / "embedded.7z")])
            self.assertIn("-so", argv)
            self.assertEqual((self.root / "embedded.7z").read_bytes(), marker)
            self.assertTrue(kwargs['check'])
            return type("Result", (), {"stdout": self.data[WINDOWS + argv[-1]]})()

        with patch.dict(preparer, self.patches), patch('subprocess.run', side_effect=fake_linux_native) as run:
            with self.assertRaisesRegex(SystemExit, "embedded 7z stream"):
                preparer['extract_windows'](b'MZ only', b'', self.root)
            run.assert_not_called()
            result = preparer['extract_windows'](sfx, b"synthetic native tool never executed", self.root)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(result, {name: value for name, value in self.data.items() if name.startswith(WINDOWS)})

    def test_rejects_wrong_hash_wrong_machine_and_substituted_pe_type(self):
        rel = WINDOWS + "7z.dll"
        path = self.stage / rel
        for offset, error, update_pin in ((-1, "SHA-256", False), (68, "AMD64", True), (87, "DLL", True)):
            with self.subTest(offset=offset):
                mutated = bytearray(self.data[rel])
                mutated[offset] ^= 0x20 if offset == 87 else 0x01
                path.write_bytes(mutated)
                if update_pin:
                    self.patches['BUNDLE_PINS'][rel] = digest(mutated)
                with self.assertRaisesRegex(SystemExit, error):
                    self.call("--windows-7zip-stage", self.stage, "--check")

    def test_rejects_links_for_stage_root_vendor_parents_and_files(self):
        path = self.stage / (WINDOWS + "7z.dll")
        for target in (self.stage, self.stage / "vendor", self.stage / WINDOWS, path):
            with self.subTest(target=target):
                moved = target.with_name(target.name + "-real")
                target.rename(moved)
                try:
                    try:
                        target.symlink_to(moved, target_is_directory=moved.is_dir())
                    except (OSError, NotImplementedError):
                        self.skipTest("symbolic link creation unavailable")
                    with self.assertRaises(SystemExit):
                        self.call("--windows-7zip-stage", self.stage, "--dry-run")
                finally:
                    if target.is_symlink():
                        target.unlink()
                    moved.rename(target)

    @unittest.skipUnless(os.name == "posix", "POSIX staging permissions")
    def test_rejects_stage_writable_by_other_users(self):
        self.stage.chmod(0o777)
        with self.assertRaisesRegex(SystemExit, "not writable by others"):
            self.call("--windows-7zip-stage", self.stage, "--dry-run")


if __name__ == "__main__":
    unittest.main()
