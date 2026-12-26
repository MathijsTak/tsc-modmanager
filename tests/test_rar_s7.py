"""Sprint 7 RAR checks, entirely synthetic and confined to disposable staging."""
from __future__ import annotations

import hashlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

from tscmod import config, containers, installer
from tscmod.store import Store


PAYLOAD = b"Sprint 7 synthetic RAR verification\n"
MEMBER = "Assets/Sprint7/RarSample/payload.bin"


def synthetic_rar4() -> bytes:
    """Generate an original single-file RAR4 (STORE method, no encryption).

    Construct the RAR4 signature, main header, file header, bytes and end
    header directly from constants in this test. Header checksums are the low
    16 bits of CRC-32; the file checksum is the CRC-32 of the synthetic bytes.
    No binary fixture, proprietary archive, or archive writer is required.
    """
    def header(kind, flags, body=b""):
        data = struct.pack("<BHH", kind, flags, len(body) + 7) + body
        return struct.pack("<H", zlib.crc32(data) & 0xffff) + data

    name = MEMBER.replace("/", "\\").encode("ascii")
    dos_date = (46 << 25) | (1 << 21) | (1 << 16)  # 2026-01-01
    file_body = struct.pack(
        "<IIBIIBBHI", len(PAYLOAD), len(PAYLOAD), 2, zlib.crc32(PAYLOAD),
        dos_date, 20, 0x30, len(name), 0x20,
    ) + name
    return b"Rar!\x1a\x07\x00" + header(0x73, 0, b"\0" * 6) + header(0x74, 0x8000, file_body) + PAYLOAD + header(0x7b, 0)


def synthetic_rar5() -> bytes:
    """Generate the same stored member in RAR5, with original bytes and headers."""
    def vint(value):
        encoded = bytearray()
        while value >= 0x80:
            encoded.append((value & 0x7f) | 0x80)
            value >>= 7
        encoded.append(value)
        return bytes(encoded)

    def header(kind, flags, body):
        data = vint(kind) + vint(flags) + body
        data = vint(len(data)) + data
        return struct.pack("<I", zlib.crc32(data)) + data

    name = MEMBER.encode()
    file_body = (vint(len(PAYLOAD)) + vint(4) + vint(len(PAYLOAD)) + vint(0x20)
                 + struct.pack("<I", zlib.crc32(PAYLOAD)) + b"\0\0" + vint(len(name)) + name)
    return b"Rar!\x1a\x07\x01\x00" + header(1, 0, b"\0") + header(2, 2, file_body) + PAYLOAD + header(5, 0, b"\0")


def fake_listing(*records: str) -> bytes:
    return ("7-Zip\n\n--\nPath = input.rar\nType = Rar\n\n----------\n" + "\n\n".join(records) + "\n").encode()


def file_record(name=MEMBER, *, encrypted="-", attributes="A", extra="") -> str:
    return f"Path = {name}\nFolder = -\nSize = {len(PAYLOAD)}\nAttributes = {attributes}\nEncrypted = {encrypted}{extra}"


class RarTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="tsc-rar-s7-")
        self.addCleanup(work.cleanup)
        self.temp = Path(work.name)
        self.data = self.temp / "data"
        env = patch.dict(os.environ, {"TSCMM_DATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.source = self.temp / "private-package-name.rar"
        self.source.write_bytes(synthetic_rar4())
        self.game = self.temp / "Game"
        self.game.mkdir()
        self.store = Store(self.temp / "metadata.db")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.game))

    def _fake_cli(self, name):
        path = self.temp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o700)
        return path

    def test_path_prefers_verified_full_cli_over_limited_or_no_codec(self):
        limited, broken, full = map(self._fake_cli, ("7za", "7z", "7zz"))
        self.store.set_setting("sevenzip_path", str(limited))
        formats = b"Formats:\n 0  ...................  Rar      rar   R a r !\n 0  ...................  Rar5     rar   R a r !\nCodecs:\n"
        with patch.object(config.sys, "platform", "linux"), \
             patch.object(config.shutil, "which", side_effect={"7z": str(broken), "7zz": str(full), "7za": str(limited)}.get), \
             patch.object(config.subprocess, "run") as run:
            run.side_effect = [subprocess.CompletedProcess([], 0, b"Formats:\n 0  7z\n", b""),
                               subprocess.CompletedProcess([], 0, formats, b"")]
            self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(full))
            self.assertEqual([call.args[0][0] for call in run.call_args_list], [str(broken), str(full)])

    def test_limited_only_supported_for_other_callers(self):
        limited = self._fake_cli("7za")
        with patch.object(config.sys, "platform", "linux"), \
             patch.object(config.shutil, "which", side_effect={"7za": str(limited)}.get), \
             patch.object(config.subprocess, "run") as run:
            self.assertIsNone(config.find_sevenzip(self.store, for_rar=True))
            self.assertEqual(config.find_sevenzip(self.store), str(limited))
            run.assert_not_called()

    def test_windows_installed_exe_and_quoted_configured_directory(self):
        full = self._fake_cli("Program Files/7-Zip/7zz.exe")
        with patch.object(config.sys, "platform", "win32"), \
             patch.dict(config.os.environ, {"ProgramW6432": str(full.parent.parent)}), \
             patch.object(config.shutil, "which", return_value=None), \
             patch.object(config, "_sevenzip_supports_rar", return_value=True) as probe:
            self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(full))
            self.store.set_setting("sevenzip_path", f'"{full.parent}"')
            self.assertEqual(config.find_sevenzip(self.store, for_rar=True), str(full))
            self.assertEqual(probe.call_count, 2)

    def _assert_failed_preview(self, reason, *, supplied=None, tool="7zz"):
        with patch.object(config, "find_sevenzip", return_value=tool):
            with self.assertRaises(containers.ArchivePreviewError) as ctx:
                installer.analyze(self.store, str(self.source), overrides={"password": supplied})
        self.assertEqual(ctx.exception.reason, reason.value)
        self.assertEqual(str(ctx.exception), str(containers.ArchivePreviewError(reason)))
        for private in (str(self.temp), self.source.name, "SYNTHETIC-KEY", "raw diagnostic marker", "-pSYNTHETIC"):
            self.assertNotIn(private, str(ctx.exception))
        self.assertEqual(list(config.staging_dir().iterdir()), [])
        self.assertEqual(list(self.game.iterdir()), [])
        self.assertEqual(self.store.all_active_mod_files(), [])

    def test_missing_full_tool_returns_actionable_error(self):
        self._assert_failed_preview(containers.ArchiveReason.RAR_TOOL_MISSING, tool=None)

    def _synthetic_tool(self, step, script):
        """Keep the real process lifecycle; replace only the launched executable."""
        children = []
        popen = subprocess.Popen

        def launch(command, **kwargs):
            if command[1] == step:
                code = script
                if step == "x":
                    root = next(arg[2:] for arg in command if arg.startswith("-o"))
                    code = f"from pathlib import Path\nPath({root!r}, 'partial').write_text('incomplete')\n" + code
            else:
                code = f"import sys; sys.stdout.buffer.write({fake_listing(file_record())!r})"
            child = popen([sys.executable, "-u", "-c", code], **kwargs)
            children.append((command[1], child))
            self.addCleanup(self._reap_test_child, child)
            return child

        return patch.object(containers.subprocess, "Popen", side_effect=launch), children

    @staticmethod
    def _reap_test_child(child):
        if child.poll() is None:
            child.kill()
        child.wait()

    def test_live_output_limit_kills_tool_and_caps_each_staging_file(self):
        for step, stream, fixture in (
            ("l", "stdout", synthetic_rar4),
            ("l", "stderr", synthetic_rar5),
            ("x", "stderr", synthetic_rar4),
        ):
            with self.subTest(step=step, stream=stream):
                self.source.write_bytes(fixture())
                finished = self.temp / f"{step}-{stream}-finished"
                launch, children = self._synthetic_tool(
                    step,
                    "import sys, time\nfrom pathlib import Path\n"
                    f"sys.{stream}.write('raw diagnostic marker\\n' * 32)\n"
                    f"time.sleep(2)\nPath({str(finished)!r}).touch()\n",
                )
                captures = []
                temp_file = tempfile.TemporaryFile

                class Capture:
                    def __init__(self, **kwargs):
                        self.file = temp_file(**kwargs)

                    def __enter__(self):
                        return self.file

                    def __exit__(self, *exc):
                        with self.file:
                            self.file.flush()
                            captures.append(os.fstat(self.file.fileno()).st_size)

                with launch, patch.object(containers, "_RAR_LIST_BYTES", 256), \
                     patch.object(containers, "_RAR_ERROR_BYTES", 64), \
                     patch.object(containers.tempfile, "TemporaryFile", side_effect=Capture):
                    self._assert_failed_preview(containers.ArchiveReason.LIMIT, supplied="SYNTHETIC-KEY")
                self.assertEqual(children[-1][0], step)
                self.assertNotIn(children[-1][1].returncode, (None, 0))
                self.assertFalse(finished.exists())
                # Listing's stderr capture closes before its stdout capture.
                if step == "x":
                    self.assertEqual(captures, [0, len(fake_listing(file_record())), 64])
                else:
                    self.assertEqual(captures, [0, 256] if stream == "stdout" else [64, 0])

    def test_tool_drains_both_pipes_to_independent_exact_limits(self):
        stdout, stderr = io.BytesIO(), io.BytesIO()
        out_size, err_size = 96 * 1024, 128 * 1024
        result = containers._rar_process(
            [sys.executable, "-c", "import sys; "
             f"sys.stdout.buffer.write(b'o' * {out_size}); "
             f"sys.stderr.buffer.write(b'e' * {err_size})"],
            stdout, stderr, timeout=5, stdout_limit=out_size, stderr_limit=err_size,
        )
        self.assertEqual(result, 0)
        self.assertEqual(stdout.getvalue(), b"o" * out_size)
        self.assertEqual(stderr.getvalue(), b"e" * err_size)

    def test_timeout_cleans_staging_without_leaking_command(self):
        started = self.temp / "extract-started"
        launch, children = self._synthetic_tool(
            "x", "import sys, time\nsys.stderr.write('raw diagnostic marker')\n"
            f"Path({str(started)!r}).touch()\ntime.sleep(4)\n",
        )
        run = containers._rar_process

        def short_timeout(command, *args, **kwargs):
            if command[1] == "x":
                kwargs["timeout"] = 1
            return run(command, *args, **kwargs)

        with launch, patch.object(containers, "_rar_process", side_effect=short_timeout):
            self._assert_failed_preview(containers.ArchiveReason.TIMEOUT, supplied="SYNTHETIC-KEY")
        self.assertEqual([step for step, _ in children], ["l", "x"])
        self.assertTrue(started.exists())
        self.assertNotIn(children[-1][1].returncode, (None, 0))
        self.assertIsNone(children[-1][1].stdout)  # Extraction stdout remains discarded.

    def test_password_required_before_extracting_encrypted_members(self):
        def cli(command, stdout, stderr, **kwargs):
            self.assertEqual(command[1], "l")
            stdout.write(fake_listing(file_record(encrypted="+")))
            return 0

        with patch.object(containers, "_rar_process", side_effect=cli) as run:
            self._assert_failed_preview(containers.ArchiveReason.PASSWORD_REQUIRED)
            self.assertEqual(run.call_count, 1)

    def test_rejected_password_and_ambiguous_errors_are_distinct(self):
        for diagnostic, reason in (
            (b"ERROR: Wrong password : raw diagnostic marker\n", containers.ArchiveReason.PASSWORD_INVALID),
            (b"ERROR: Data Error in encrypted file. Wrong password? : raw diagnostic marker\n", containers.ArchiveReason.INVALID),
        ):
            with self.subTest(reason=reason):
                def cli(command, stdout, stderr, **kwargs):
                    stderr.write(diagnostic)
                    return 2

                with patch.object(containers, "_rar_process", side_effect=cli):
                    self._assert_failed_preview(reason, supplied="SYNTHETIC-KEY")

    def test_unsafe_listing_rejected_before_extracting(self):
        for records in (
            (file_record("../outside.bin"),),
            (file_record("Assets/invalid:stream"),),
            (file_record(attributes="lrwxrwxrwx"),),
            (file_record(extra="\nHard Link = elsewhere.bin"),),
            (file_record(), file_record(MEMBER.upper())),
        ):
            with self.subTest(records=records):
                def cli(command, stdout, stderr, **kwargs):
                    self.assertEqual(command[1], "l")
                    stdout.write(fake_listing(*records))
                    return 0

                with patch.object(containers, "_rar_process", side_effect=cli) as run:
                    self._assert_failed_preview(containers.ArchiveReason.UNSAFE)
                    self.assertEqual(run.call_count, 1)

    def test_postcheck_rejects_unlisted_output(self):
        def cli(command, stdout, stderr, **kwargs):
            if command[1] == "l":
                stdout.write(fake_listing(file_record()))
            else:
                root = Path(next(arg[2:] for arg in command if arg.startswith("-o")))
                (root / "unlisted.bin").write_bytes(PAYLOAD)
            return 0

        with patch.object(containers, "_rar_process", side_effect=cli):
            self._assert_failed_preview(containers.ArchiveReason.UNSAFE)

    def test_postcheck_rejects_hardlinked_output_without_touching_link_target(self):
        sentinel = self.temp / "sentinel.bin"
        sentinel.write_bytes(PAYLOAD)

        def cli(command, stdout, stderr, **kwargs):
            if command[1] == "l":
                stdout.write(fake_listing(file_record()))
            else:
                root = Path(next(arg[2:] for arg in command if arg.startswith("-o")))
                output = root / MEMBER
                output.parent.mkdir(parents=True)
                try:
                    os.link(sentinel, output)
                except OSError as exc:
                    self.skipTest(f"Hard links unavailable on the test filesystem: {exc.__class__.__name__}")
            return 0

        with patch.object(containers, "_rar_process", side_effect=cli):
            self._assert_failed_preview(containers.ArchiveReason.UNSAFE)
        self.assertEqual(sentinel.read_bytes(), PAYLOAD)
        self.assertEqual(sentinel.stat().st_nlink, 1)

    def _real_tool(self):
        tool = config.find_sevenzip(self.store, for_rar=True)
        if not tool:
            self.skipTest("Full RAR-capable 7-Zip unavailable; install 7z or 7zz on PATH")
        return tool

    def test_real_full_tool_previews_synthetic_rar_in_staging_only(self):
        self._real_tool()
        for fixture in (synthetic_rar4, synthetic_rar5):
            with self.subTest(fixture=fixture.__name__):
                self.source.write_bytes(fixture())
                self._assert_successful_preview()

    def _assert_successful_preview(self):
        plan = installer.analyze(self.store, str(self.source))
        self.assertEqual(plan["source_type"], "rar")
        self.assertEqual(plan["source"], str(self.source.resolve()))
        self.assertEqual(plan["source_sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual([entry["target"] for entry in plan["files"]], [MEMBER])
        staged_file = Path(plan["entries"][0]["src"])
        token_dir = config.staging_dir() / plan["token"]
        self.assertEqual(staged_file, token_dir / "root" / MEMBER)
        self.assertEqual(staged_file.read_bytes(), PAYLOAD)
        self.assertEqual({child.name for child in token_dir.iterdir()}, {"root", "plan.json"})
        self.assertEqual(list(self.game.iterdir()), [])
        self.assertEqual(self.store.all_active_mod_files(), [])
        installer.discard_plan(plan["token"])
        self.assertFalse(token_dir.exists())

    def test_real_full_tool_previews_rar_nested_in_zip(self):
        self._real_tool()
        source = self.temp / "wrapper.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("nested.rar", synthetic_rar4())
        plan = installer.analyze(self.store, str(source))
        self.assertEqual(plan["source_type"], "rar")
        self.assertEqual(plan["source"], str(source.resolve()))
        self.assertEqual(plan["nested_depth"], 1)
        self.assertEqual(Path(plan["entries"][0]["src"]).read_bytes(), PAYLOAD)
        installer.discard_plan(plan["token"])
        self.assertEqual(list(config.staging_dir().iterdir()), [])

    def test_real_full_tool_reports_corrupt_synthetic_rar(self):
        tool = self._real_tool()
        self.source.write_bytes(synthetic_rar4()[:25])
        self._assert_failed_preview(containers.ArchiveReason.INVALID, tool=tool)

    def test_rwp_and_zip_still_preview_with_no_external_tool(self):
        for ext in (".zip", ".rwp"):
            with self.subTest(ext=ext):
                source = self.temp / f"test{ext}"
                with zipfile.ZipFile(source, "w") as archive:
                    archive.writestr(MEMBER, PAYLOAD)
                with patch.object(config, "find_sevenzip", side_effect=AssertionError("ZIP shouldn't need 7-Zip")):
                    plan = installer.analyze(self.store, str(source))
                self.assertEqual(plan["source_type"], ext[1:])
                self.assertEqual([entry["target"] for entry in plan["files"]], [MEMBER])
                installer.discard_plan(plan["token"])


if __name__ == "__main__":
    unittest.main()
