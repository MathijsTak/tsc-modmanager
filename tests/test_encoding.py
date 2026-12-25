"""S5-01: 7-Zip console output must never crash the decoder."""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from tscmod import containers


class DecodeConsoleTests(unittest.TestCase):
    def test_empty_and_bom(self):
        self.assertEqual(containers.decode_console(b""), "")
        self.assertEqual(containers.decode_console(b"\xef\xbb\xbfHello"), "Hello")

    def test_utf8_is_preferred(self):
        text = "Ошибка: файл не найден"
        self.assertEqual(containers.decode_console(text.encode("utf-8")), text)

    def test_cp1251_line_with_byte_b8(self):
        # cp1251 text containing 0xb8 ("ё" in cp1251) is invalid UTF-8.
        raw = "Ошибка доступа: ещё".encode("cp1251") + b"\r\nERROR: Can not open file\r\n"
        decoded = containers.decode_console(raw)
        self.assertIsInstance(decoded, str)
        self.assertIn("ERROR: Can not open file", decoded)

    def test_lone_byte_b8(self):
        decoded = containers.decode_console(b"\xb8")
        self.assertIsInstance(decoded, str)
        self.assertNotIn("\\xb8", decoded)

    def test_gbk_bytes_decode_as_gbk(self):
        raw = "错误：无法打开文件".encode("gbk")
        self.assertEqual(containers.decode_console(raw), "错误：无法打开文件")

    def test_pure_high_byte_garbage_does_not_raise(self):
        raw = bytes(range(0x80, 0x100)) * 3
        decoded = containers.decode_console(raw)
        self.assertIsInstance(decoded, str)
        self.assertTrue(decoded)

    def test_invalid_utf8_sequences_do_not_raise(self):
        for raw in (b"\xff\xfe\xfd", b"\xf0\x28\x8c\x28", b"\xc3\x28", b"\xe2\x82"):
            with self.subTest(raw=raw):
                decoded = containers.decode_console(raw)
                self.assertIsInstance(decoded, str)

    def test_nul_bytes_and_ascii_are_preserved(self):
        decoded = containers.decode_console(b"exit\x00 7-Zip\x00ERROR")
        self.assertIn("exit", decoded)
        self.assertIn("7-Zip", decoded)
        self.assertIn("ERROR", decoded)

    def test_already_decoded_text_is_passed_through(self):
        # A stubbed subprocess in existing tests may return str already.
        self.assertEqual(containers.decode_console("ERROR: nope"), "ERROR: nope")


class Extract7zEncodingTests(unittest.TestCase):
    """End-to-end: a stub 7-Zip writes a cp866 error line and exits 2."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tsc-enc-")
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.sevenzip = self.tmp / "fake7z.py"
        self.write_stub(
            r"""
import sys
sys.stderr.buffer.write(b"7-Zip 23.01\r\n")
sys.stderr.buffer.write(b"ERROR: Can not open file \xb8\r\n")
sys.stderr.buffer.flush()
raise SystemExit(2)
"""
        )
        self.source = self.tmp / "broken.rar"
        self.source.write_bytes(b"Rar!\x1a\x07\x00not really a rar")

    def write_stub(self, body: str, *, output: str = "") -> None:
        script = f"#!{sys.executable}\nimport sys\n{body}\n{output}"
        self.sevenzip.write_text(script, encoding="utf-8")
        self.sevenzip.chmod(self.sevenzip.stat().st_mode | stat.S_IXUSR)

    def test_extract_7z_reports_readable_error_without_traceback(self):
        result = containers._extract_7z(self.source, self.tmp / "out", str(self.sevenzip))
        self.assertIsNotNone(result.error)
        self.assertIn("7-Zip could not extract:", result.error)
        self.assertIn("ERROR: Can not open file", result.error)
        self.assertNotIn("Traceback", result.error)
        self.assertNotIn("UnicodeDecodeError", result.error)
        self.assertNotIn("\\xb8", result.error)
        self.assertEqual(result.entries, [])

    def test_extract_7z_does_not_leak_the_password_or_command(self):
        result = containers._extract_7z(
            self.source, self.tmp / "out-key", str(self.sevenzip), password="TOP-SECRET-KEY",
        )
        self.assertIsNotNone(result.error)
        self.assertNotIn("TOP-SECRET-KEY", result.error)
        self.assertNotIn("-p", result.error)
        self.assertNotIn(str(self.source), result.error)

    def test_extract_7z_falls_back_to_exit_code_message(self):
        self.write_stub("raise SystemExit(1)")  # no output at all
        result = containers._extract_7z(self.source, self.tmp / "out-silent", str(self.sevenzip))
        self.assertEqual(result.error, "7-Zip could not extract: exit 1")

    def test_extract_7z_classification_still_works_on_cp866_text(self):
        # The password classification uses ASCII tokens; cp866 keeps them.
        self.write_stub(
            r"""
import sys
sys.stderr.buffer.write("Wrong password or encrypted archive".encode("cp866") + b"\r\n")
sys.stderr.buffer.flush()
raise SystemExit(2)
"""
        )
        result = containers._extract_7z(self.source, self.tmp / "out-pw", str(self.sevenzip))
        self.assertEqual(result.error, "This package is key/password protected. Enter the vendor key and analyse again.")

    def test_extract_7z_captures_bytes_not_text(self):
        # Regression guard: text=True was the crash source. The stub exits 0
        # so extraction succeeds; the call must not raise on the console bytes.
        self.write_stub(
            r"""
import sys, pathlib
out = None
for i, arg in enumerate(sys.argv):
    if arg.startswith("-o"):
        out = arg[2:]
if out:
    target = pathlib.Path(out) / "Assets" / "Synthetic"
    target.mkdir(parents=True, exist_ok=True)
    (target / "payload.bin").write_bytes(b"ok")
sys.stdout.buffer.write(b"\xb8\xb8\xb8")
raise SystemExit(0)
"""
        )
        result = containers._extract_7z(self.source, self.tmp / "out-ok", str(self.sevenzip))
        self.assertIsNone(result.error)
        self.assertEqual([e.rel for e in result.entries], ["Assets/Synthetic/payload.bin"])


if __name__ == "__main__":
    unittest.main()
