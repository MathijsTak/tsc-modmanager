"""S7-06 packages: synthetic data only; never touch a real install or Hub."""
from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import unicodedata
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tscmod import tracked_package
from tscmod.store import Store
from tscmod.tracked_package import TrackedPackageError, review_tracked, stage_tracked


class TrackedPackageTests(unittest.TestCase):
    limit = 1024 * 1024

    def setUp(self):
        arena = tempfile.TemporaryDirectory()
        self.addCleanup(arena.cleanup)
        self.cwd = Path(arena.name).resolve()
        self.root = self.cwd / "Synthetic RailWorks"
        self.root.mkdir()
        self.staging = self.cwd / "staging"
        self.staging.mkdir()
        self.store = Store(self.cwd / "synthetic.sqlite")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.root))
        self.mod = self.store.create_mod(uid="synthetic", name="Árvíztűrő #1", version="1.2", provider="Example",
                                         product="Demo", category="freeware",
                                         source_path=str(self.cwd / "private-original.exe"), source_type="exe-run",
                                         key_id=42, notes="private mock notes")
        self.temp_paths = []
        real_temp = tempfile.TemporaryDirectory

        def temp_in_fixture(**kwargs):
            directory = real_temp(dir=self.staging, **kwargs)
            self.temp_paths.append(Path(directory.name))
            return directory

        temp_patch = patch.object(tracked_package.tempfile, "TemporaryDirectory", side_effect=temp_in_fixture)
        temp_patch.start()
        self.addCleanup(temp_patch.stop)

    def put(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def record(self, rel, data=b"example", *, state="installed", digest=None, size=None, write=True, mod_id=None):
        if write:
            self.put(rel, data)
        self.store.add_mod_file(self.mod if mod_id is None else mod_id, rel,
                                hashlib.sha256(data).hexdigest() if digest is None else digest,
                                len(data) if size is None else size, state)

    def review(self, *, limit=None):
        return review_tracked(self.store, self.mod, self.limit if limit is None else limit)

    def stage(self, fingerprint, *, limit=None):
        return stage_tracked(self.store, self.mod, self.limit if limit is None else limit, fingerprint)

    def assertNoStaging(self):
        self.assertEqual(list(self.staging.iterdir()), [])
        for path in self.temp_paths:
            self.assertFalse(path.exists())

    def assertStageRefused(self, fingerprint, *, limit=None, message=None):
        with self.assertRaises(TrackedPackageError) as refusal:
            with self.stage(fingerprint, limit=limit):
                self.fail("unsafe staging yielded a ZIP")
        self.assertNotIn(str(self.cwd), str(refusal.exception))
        self.assertNotIn("private-original", str(refusal.exception))
        if message is not None:
            self.assertIn(message, str(refusal.exception))
        self.assertNoStaging()

    def test_review_and_deterministic_zip_contain_only_active_manifest(self):
        expected = {"Assets/Example/Demo/café.bin": b"alpha", "Content/Routes/route.bin": b"beta",
                    "Manuals/Example/readme.txt": b""}
        for (path, data), state in zip(expected.items(), ("installed", "preexisting", "captured_changed")):
            self.record(path, data, state=state)
        self.record("Assets/Example/Demo/inactive.bin", b"not included", state="removed", digest="")
        self.put("Assets/Example/Demo/untracked.bin", b"not included")
        self.put("Assets/package.ap", b"not included")
        other_mod = self.store.create_mod(uid="other", name="Other")
        self.record("Assets/Other/other.bin", b"not included", mod_id=other_mod)
        self.store.update_mod(self.mod, file_count=3, size_bytes=9)
        review = self.review()
        self.assertEqual(review, {"id": self.mod, "name": "Árvíztűrő #1", "version": "1.2", "provider": "Example",
                                  "product": "Demo", "category": "freeware", "files": list(expected),
                                  "file_count": 3, "total_bytes": 9, "files_truncated": False,
                                  "fingerprint": review["fingerprint"]})
        self.assertRegex(review["fingerprint"], r"^[0-9a-f]{64}$")
        self.assertEqual(self.temp_paths, [])
        fingerprint = review["fingerprint"]
        with self.stage(fingerprint) as package:
            first = package.read_bytes()
            self.assertEqual(package.name, f"tracked-mod-{self.mod}.zip")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(package.parent.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(package.stat().st_mode) & 0o077, 0)
            with zipfile.ZipFile(package) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(archive.namelist(), list(expected))
                self.assertEqual({path: archive.read(path) for path in archive.namelist()}, expected)
                self.assertEqual({i.date_time for i in archive.infolist()}, {(1980, 1, 1, 0, 0, 0)})
                self.assertEqual({i.extra for i in archive.infolist()}, {b""})
            self.assertNotIn(os.fsencode(self.root), first)
        self.assertNoStaging()
        with self.stage(fingerprint) as retry:
            self.assertEqual(retry.read_bytes(), first)
        self.assertNoStaging()
        for path, data in expected.items():
            self.assertEqual((self.root / path).read_bytes(), data)

    def test_zip_cleanup_when_caller_fails(self):
        self.record("Assets/a.bin")
        fingerprint = self.review()["fingerprint"]
        with self.assertRaisesRegex(RuntimeError, "synthetic transfer failure"):
            with self.stage(fingerprint) as package:
                self.assertTrue(package.is_file())
                raise RuntimeError("synthetic transfer failure")
        self.assertNoStaging()

    def test_changed_manifest_even_when_count_and_size_unchanged(self):
        self.record("Assets/a.bin")
        fingerprint = self.review()["fingerprint"]
        self.store.set_mod_file_state(self.mod, "Assets/a.bin", "preexisting")
        self.assertStageRefused(fingerprint, message="Review")

    def test_changed_metadata_and_configured_root_invalidate_review(self):
        self.record("Assets/a.bin")
        fingerprint = self.review()["fingerprint"]
        self.store.update_mod(self.mod, version="2.0")
        self.assertStageRefused(fingerprint, message="Review")
        renewed = self.review()["fingerprint"]
        self.root = self.cwd / "Alternative RailWorks"
        self.put("Assets/a.bin", b"example")
        self.store.set_setting("railworks_root", str(self.root))
        self.assertStageRefused(renewed, message="Review")

    def test_unrelated_metadata_does_not_invalidate_review(self):
        self.record("Assets/a.bin")
        reviewed = self.review()["fingerprint"]
        self.store.update_mod(self.mod, notes="another private mock note", key_id=123)
        self.assertEqual(self.review()["fingerprint"], reviewed)

    def test_inactive_partial_empty_or_incomplete_records_refused(self):
        with self.assertRaisesRegex(TrackedPackageError, "incomplete"):
            self.review()
        self.record("Assets/a.bin")
        for status in ("partial", "installing", "uninstalled", "removed"):
            with self.subTest(status=status):
                self.store.update_mod(self.mod, status=status)
                with self.assertRaisesRegex(TrackedPackageError, "active Installed Mod"):
                    self.review()
        self.store.update_mod(self.mod, status="installed")
        self.record("Assets/b.bin", state="failed", write=False)
        with self.assertRaisesRegex(TrackedPackageError, "incomplete"):
            self.review()
        self.store.set_mod_file_state(self.mod, "Assets/b.bin", "removed")
        self.assertEqual(self.review()["files"], ["Assets/a.bin"])
        self.store.update_mod(self.mod, file_count=2)
        with self.assertRaisesRegex(TrackedPackageError, "incomplete"):
            self.review()

    def test_missing_integrity_metadata_refused(self):
        for digest, size in (("", 7), ("g" * 64, 7), ("01" * 32, -3), ("01" * 32, "invalid")):
            with self.subTest(digest=digest, size=size):
                self.record("Assets/a.bin", digest=digest, size=size)
                with self.assertRaisesRegex(TrackedPackageError, "incomplete"):
                    self.review()

    def test_nonportable_paths_and_conflicts_do_not_reach_filesystem(self):
        for rel in ("/absolute", "\\\\host\\share\\x", "C:\\x", "C:x", "Assets/../x", "Assets//x", "Assets/./x",
                    "Assets/aux.txt", "Assets/COM¹.log", "Assets/x. ", "Assets/p:x", "Assets/x\x00b", "Assets/x\n"):
            with self.subTest(rel=rel):
                self.record(rel, write=False)
                with self.assertRaisesRegex(TrackedPackageError, "unsafe"):
                    self.review()
                self.store.remove_mod_file(self.mod, rel)
        decomposed = unicodedata.normalize("NFD", "café")
        pairs = (("Assets/X.bin", "assets/x.bin"), ("Assets/a/x", "Assets/A/y"),
                 ("Assets/café", f"Assets/{decomposed}"), ("Assets/leaf", "Assets/LEAF/data.bin"),
                 ("Assets/leaf", "Assets/leaf/data.bin"), ("Assets\\file", "Assets/file"))
        for a, b in pairs:
            with self.subTest(a=a, b=b):
                self.record(a, write=False)
                self.record(b, write=False)
                with self.assertRaisesRegex(TrackedPackageError, "conflicting"):
                    self.review()
                self.store.remove_mod_file(self.mod, a)
                self.store.remove_mod_file(self.mod, b)

    def test_noncanonical_single_filename_maps_to_normalized_zip_name(self):
        rel = unicodedata.normalize("NFD", "Assets/café.bin")
        self.put(rel, b"example")
        self.record(rel.replace("/", "\\"), write=False)
        review = self.review()
        self.assertEqual(review["files"], ["Assets/café.bin"])
        with self.stage(review["fingerprint"]) as package, zipfile.ZipFile(package) as archive:
            self.assertEqual(archive.read("Assets/café.bin"), b"example")

    def test_original_source_path_or_hash_is_not_exported(self):
        for method in ("path", "digest"):
            with self.subTest(method=method):
                original = self.put("Assets/local-source.exe", b"example")
                self.store.update_mod(self.mod, source_path=str(original), source_sha256="")
                if method == "path":
                    self.record("Assets/local-source.exe", write=False)
                    with self.assertRaisesRegex(TrackedPackageError, "unsafe"):
                        self.review()
                    self.store.remove_mod_file(self.mod, "Assets/local-source.exe")
                else:
                    self.store.update_mod(self.mod, source_sha256=hashlib.sha256(b"example").hexdigest())
                    self.record("Assets/renamed-copy.bin")
                    with self.assertRaisesRegex(TrackedPackageError, "unsafe"):
                        self.review()
                    self.store.remove_mod_file(self.mod, "Assets/renamed-copy.bin")

    def test_detects_missing_changed_size_and_same_size_wrong_hash(self):
        for failure in ("missing", "size", "hash", "dir"):
            with self.subTest(failure=failure):
                filename = f"Assets/{failure}.bin"
                if failure == "size":
                    self.put(filename, b"large or wrong")
                elif failure == "hash":
                    self.put(filename, b"wrong!!")
                elif failure == "dir":
                    (self.root / filename).mkdir(parents=True)
                self.record(filename, write=False)
                if failure == "hash":
                    self.assertStageRefused(self.review()["fingerprint"], message="changed")
                else:
                    with self.assertRaises(TrackedPackageError) as error:
                        self.review()
                    self.assertNotIn(str(self.cwd), str(error.exception))
                self.store.remove_mod_file(self.mod, filename)

    def test_raw_and_final_zip_size_limits_are_separate_and_bounded(self):
        self.record("Assets/a.bin", b"a" * 50)
        for limit in (49, 50):
            with self.assertRaisesRegex(TrackedPackageError, "limit"):
                self.review(limit=limit)
        review = self.review()
        fingerprint = review["fingerprint"]
        with self.stage(fingerprint) as package:
            actual = package.stat().st_size
        with self.stage(fingerprint, limit=actual) as package:
            self.assertEqual(package.stat().st_size, actual)
        self.assertStageRefused(fingerprint, limit=actual - 1, message="limit")
        volumes = []
        real_write = tracked_package._BoundedWriter.write
        real_zip = zipfile.ZipFile

        def observe(writer, data):
            try:
                return real_write(writer, data)
            finally:
                volumes.extend(file.stat().st_size for sub in self.staging.iterdir() for file in sub.iterdir())

        def unexpected_overhead(*args):
            archive = real_zip(*args)
            archive.comment = b"synthetic additional archive overhead"
            return archive

        with patch.object(tracked_package._BoundedWriter, "write", observe), \
                patch.object(tracked_package.zipfile, "ZipFile", side_effect=unexpected_overhead):
            self.assertStageRefused(fingerprint, limit=actual, message="limit")
        self.assertTrue(volumes)
        self.assertLessEqual(max(volumes), actual)
        self.assertNoStaging()

    def test_review_list_bounded_but_fingerprint_covers_hidden_entries(self):
        self.record("Assets/a.bin")
        self.record("Assets/b.bin")
        with patch.object(tracked_package, "_REVIEW_FILES", 1):
            review = self.review()
        self.assertEqual(review["files"], ["Assets/a.bin"])
        self.assertTrue(review["files_truncated"])
        self.assertEqual(review["file_count"], 2)
        self.store.set_mod_file_state(self.mod, "Assets/b.bin", "preexisting")
        self.assertStageRefused(review["fingerprint"], message="Review")

    @unittest.skipIf(os.name == "nt", "POSIX synthetic filesystem path tests")
    def test_linked_root_ancestor_root_parent_leaf_and_hardlink_are_refused(self):
        outside = self.cwd / "outside"
        outside.mkdir()
        (outside / "file.bin").write_bytes(b"example")
        (self.root / "Alias").symlink_to(outside, target_is_directory=True)
        self.record("Alias/file.bin", write=False)
        with self.assertRaisesRegex(TrackedPackageError, "unlinked"):
            self.review()
        self.store.remove_mod_file(self.mod, "Alias/file.bin")
        (self.root / "leaf.bin").symlink_to(outside / "file.bin")
        self.record("leaf.bin", write=False)
        with self.assertRaisesRegex(TrackedPackageError, "unlinked"):
            self.review()
        self.store.remove_mod_file(self.mod, "leaf.bin")
        os.link(outside / "file.bin", self.root / "hard.bin")
        self.record("hard.bin", write=False)
        with self.assertRaisesRegex(TrackedPackageError, "unlinked"):
            self.review()
        self.store.remove_mod_file(self.mod, "hard.bin")
        self.record("Assets/a.bin")
        alias = self.cwd / "linked-root"
        alias.symlink_to(self.root, target_is_directory=True)
        self.store.set_setting("railworks_root", str(alias))
        with self.assertRaisesRegex(TrackedPackageError, "reparse-point components"):
            self.review()
        alias.unlink()
        alias.symlink_to(self.cwd, target_is_directory=True)
        self.store.set_setting("railworks_root", str(alias / self.root.name))
        with self.assertRaisesRegex(TrackedPackageError, "reparse-point components"):
            self.review()

    @unittest.skipUnless(os.name == "nt", "native Windows junction test")
    def test_native_windows_rejects_junction_parent_and_root(self):
        import subprocess

        outside = self.cwd / "outside"
        outside.mkdir()
        (outside / "file.bin").write_bytes(b"example")
        junction = self.root / "Aliased"
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
                                capture_output=True, timeout=10)
        if result.returncode:
            self.skipTest("test environment cannot create a local junction")
        self.addCleanup(os.rmdir, junction)
        self.record("Aliased/file.bin", write=False)
        with self.assertRaisesRegex(TrackedPackageError, "unlinked"):
            self.review()
        self.store.set_setting("railworks_root", str(junction))
        with self.assertRaisesRegex(TrackedPackageError, "reparse-point components"):
            self.review()

    @unittest.skipIf(os.name == "nt", "POSIX synthetic nonregular file")
    def test_refuses_fifo_without_opening_it_for_read(self):
        os.mkfifo(self.root / "pipe")
        self.record("pipe", write=False)
        with self.assertRaisesRegex(TrackedPackageError, "regular"):
            self.review()

    def test_reparse_attribute_is_rejected_even_for_directory_or_regular_mode(self):
        from types import SimpleNamespace
        for mode, directory in ((stat.S_IFDIR, True), (stat.S_IFREG, False)):
            reparse = SimpleNamespace(st_mode=mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            self.assertFalse(tracked_package._kind(reparse, directory))

    def test_same_bytes_replacement_after_review_stales_fingerprint(self):
        self.record("Assets/a.bin")
        reviewed = self.review()["fingerprint"]
        replacement = self.put("Assets/replacement.bin", b"example")
        os.replace(replacement, self.root / "Assets/a.bin")
        self.assertStageRefused(reviewed, message="Review")

    @unittest.skipIf(os.name == "nt", "POSIX rename while source fd is held")
    def test_after_first_byte_read_replacement_with_same_bytes_is_refused(self):
        self.record("Assets/a.bin")
        reviewed = self.review()["fingerprint"]
        replacement = self.put("Assets/replacement.bin", b"example")
        read = os.read
        replaced = False

        def replace_during_read(fd, length):
            nonlocal replaced
            actual = read(fd, length)
            if actual and not replaced:
                os.replace(replacement, self.root / "Assets/a.bin")
                replaced = True
            return actual

        with patch.object(tracked_package.os, "read", side_effect=replace_during_read):
            self.assertStageRefused(reviewed, message="changed")
        self.assertTrue(replaced)
        self.assertEqual(len(self.temp_paths), 1)

    @unittest.skipIf(os.name == "nt", "POSIX rename while staging a separate source")
    def test_file_replaced_after_its_write_before_zip_finalization_is_refused(self):
        self.record("Assets/a.bin", b"first")
        self.record("Assets/b.bin", b"second")
        reviewed = self.review()["fingerprint"]
        replacement = self.put("Assets/replacement.bin", b"first")
        read = os.read
        data_reads = []

        def replace_first_file_during_second_read(fd, length):
            data = read(fd, length)
            if data:
                data_reads.append(data)
            if data == b"second":
                os.replace(replacement, self.root / "Assets/a.bin")
            return data

        with patch.object(tracked_package.os, "read", side_effect=replace_first_file_during_second_read):
            self.assertStageRefused(reviewed, message="changed")
        self.assertEqual(data_reads, [b"first", b"second"])

    @unittest.skipIf(os.name == "nt", "POSIX rename while a parent fd is held")
    def test_parent_replaced_with_link_during_staging_refuses_before_content_read(self):
        self.record("Assets/a.bin")
        reviewed = self.review()["fingerprint"]
        outside = self.cwd / "outside"
        outside.mkdir()
        (outside / "a.bin").write_bytes(b"example")
        native_open = os.open
        native_read = os.read
        replaced = False

        def replace_parent(name, flags, *args, **kwargs):
            nonlocal replaced
            if name == "a.bin" and self.temp_paths and not replaced:
                assets = self.root / "Assets"
                assets.rename(self.root / "Assets.old")
                assets.symlink_to(outside, target_is_directory=True)
                replaced = True
            return native_open(name, flags, *args, **kwargs)

        with patch.object(tracked_package, "_node_type", return_value=tracked_package._PosixNode), \
                patch.object(tracked_package.os, "open", side_effect=replace_parent), \
                patch.object(tracked_package.os, "read", wraps=native_read) as observed_read:
            self.assertStageRefused(reviewed, message="unlinked")
            observed_read.assert_not_called()
        self.assertTrue(replaced)

    def test_manifest_changed_while_writing_never_yields(self):
        self.record("Assets/a.bin")
        reviewed = self.review()["fingerprint"]
        initial = tracked_package._write_member

        def change_manifest(*args):
            initial(*args)
            self.store.update_mod(self.mod, product="stale during staging")

        with patch.object(tracked_package, "_write_member", side_effect=change_manifest):
            self.assertStageRefused(reviewed, message="Review")


if __name__ == "__main__":
    unittest.main()
