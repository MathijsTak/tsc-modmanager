import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tscmod.installer import _copy_with_retry


class RetryTests(unittest.TestCase):
    def test_temporary_lock_retries_before_replacing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'file.bin'
            path.write_bytes(b'original')
            delays = []
            replace = Mock(side_effect=[PermissionError('lock'), PermissionError('lock'), None])
            with patch('tscmod.installer.os.replace', replace), patch('tscmod.installer.shutil.copy2'):
                self.assertEqual(_copy_with_retry('source', path, 5, 5, delays.append), (True, 'COPIED', 2))
            self.assertEqual(delays, [5, 5])
            self.assertEqual(replace.call_count, 3)

    def test_permanent_disk_error_does_not_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'file.bin'
            path.write_bytes(b'original')
            delays = []
            with patch('tscmod.installer.shutil.copy2', side_effect=OSError(errno.ENOSPC, 'disk full')):
                ok, status, attempts = _copy_with_retry('source', path, 5, 5, delays.append)
            self.assertFalse(ok)
            self.assertTrue(status.startswith('ERROR'))
            self.assertEqual(attempts, 0)
            self.assertEqual(delays, [])
            self.assertEqual(path.read_bytes(), b'original')
