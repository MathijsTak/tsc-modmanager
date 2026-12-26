"""Release ZIP regressions for the Sprint 7 client findings."""

from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGER = ROOT / "tools" / "make_release.py"
PREFIX = "tsc-modmanager/"
PUBLIC_DOCS = {"README.md", "hub/README.md"}


class ReleaseBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packager = runpy.run_path(str(PACKAGER))
        cls.version = cls.packager["VERSION"]
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.source = cls.root / "source"

        def put(rel, text):
            path = cls.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

        for file in (
            *PUBLIC_DOCS, "app.py", "TSC-ModManager.bat", ".dockerignore",
            "hub/Dockerfile", "hub/static/index.html", "hub/static/app.js",
            "hub/static/style.css", "web/index.html", "web/app.js",
            "web/style.css", "tests/gui-smoke.cjs",
        ):
            put(file, "# Synthetic release fixture\n")
        put("tscmod/__init__.py", f"__version__ = {cls.version!r}\n")
        put("hub/__init__.py", f"HUB_VERSION = {cls.version!r}\n")
        put("docker-compose.yml", f"services:\n  hub:\n    image: {cls.packager['HUB_IMAGE']}:{cls.version}\n")

        # Match the reported workspace path shape, but use invented users and paths.
        cls.markers = (
            "/home/release-fixture/" + ".openclaw/workspace-fixture/tsc-modmanager/private",
            "/tmp/release-fixture-review/private",
            "unapproved-report-synthetic-marker",
        )
        cls.internal = {
            "agile/CLIENT-VERDICT-06.md": cls.markers[0],
            "agile/REVIEW-07.md": cls.markers[1],
            "agile/scratch-unapproved.md": cls.markers[2],
            "agile/nested/scratch.md": cls.markers[2],
            "TEAM.md": cls.markers[2],
            "agents/AGILE-RULES.md": cls.markers[2],
            "agents/team-manifest.json": cls.markers[2],
            "agents/validate_team.py": cls.markers[2],
        }
        for file, marker in cls.internal.items():
            put(file, marker + "\n")
        (cls.source / "tools").mkdir()
        shutil.copyfile(PACKAGER, cls.source / "tools" / "make_release.py")
        shutil.copyfile(ROOT / "hub" / ".env.example", cls.source / "hub" / ".env.example")

        cls.first = cls.build("first")

    @classmethod
    def build(cls, output):
        dest = cls.root / output
        subprocess.run(
            [sys.executable, "tools/make_release.py", "--expected-version", cls.version,
             "--output-dir", str(dest)],
            cwd=cls.source, check=True, capture_output=True, text=True,
        )
        return dest / f"TSC-ModManager-{cls.version}.zip"

    def test_internal_reports_and_private_path_markers_do_not_ship(self):
        with zipfile.ZipFile(self.first) as archive:
            for name in archive.namelist():
                with self.subTest(member=name):
                    self.assertNotIn("agile", Path(name).parts)
                    self.assertNotIn(name.removeprefix(PREFIX), self.internal)
                    for marker in self.markers:
                        self.assertNotIn(marker.encode(), archive.read(name))
        for file, marker in self.internal.items():
            self.assertEqual((self.source / file).read_text(encoding="utf-8"), marker + "\n")

    def test_archive_auditor_rejects_unapproved_paths(self):
        for name in (
            "agile/notes.md", "docs/agile/evidence.txt", "AGILE/notes.md",
            r"agile\notes.md", "tests/fixtures/internal-notes.md",
        ):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.packager["audit"](name)

    def test_only_public_docs_ship(self):
        with zipfile.ZipFile(self.first) as archive:
            docs = {name.removeprefix(PREFIX) for name in archive.namelist() if name.endswith(".md")}
            self.assertEqual(docs, PUBLIC_DOCS)

    def test_safe_environment_guidance_ships(self):
        with zipfile.ZipFile(self.first) as archive:
            example = archive.read(PREFIX + "hub/.env.example").decode()
            self.assertRegex(example, r"(?i)\bnew dedicated dataset\b")
            self.assertRegex(example, r"(?i)\btargeted ACL\b")
            self.assertIn("hub/README.md", example)
            self.assertNotRegex(example, r"\bchown\s+[^\n]*?(?:--recursive\b|-[A-Za-z]*R)")

    def test_canonical_zip_is_reproducible_and_matches_its_manifest(self):
        self.assertEqual(self.first.read_bytes(), self.build("second").read_bytes())
        with zipfile.ZipFile(self.first) as archive:
            self.assertIsNone(archive.testzip())
            metadata = json.loads(archive.read(PREFIX + "RELEASE.json"))
            self.assertEqual(metadata["version"], self.version)
            self.assertEqual(archive.namelist(), [PREFIX + entry["path"] for entry in metadata["files"]]
                             + [PREFIX + "RELEASE.json"])
            self.assertEqual(len(archive.namelist()), len(set(archive.namelist())))
            for entry in metadata["files"]:
                data = archive.read(PREFIX + entry["path"])
                self.assertEqual(entry["size"], len(data))
                self.assertEqual(entry["sha256"], self.packager["sha"](data))


if __name__ == "__main__":
    unittest.main()
