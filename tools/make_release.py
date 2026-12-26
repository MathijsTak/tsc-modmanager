#!/usr/bin/env python3
"""Build a clean release zip from an explicit allowlist (no inspect/, caches, databases or keys).

Usage:
    python3 tools/make_release.py           build the release archive
    python3 tools/make_release.py --check   report allowlist coverage, write nothing
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.7.0"
HUB_IMAGE = "ghcr.io/mathijstak/tscmod-hub"

# Only customer-facing documentation ships; team and sprint records stay in the checkout.
PUBLIC_DOCS = ("README.md", "hub/README.md")

# Required entries: every one must exist before a build is attempted.
REQUIRED = ["app.py", "TSC-ModManager.bat", ".dockerignore", "docker-compose.yml", *PUBLIC_DOCS]
REQUIRED += ["hub/Dockerfile", "hub/.env.example"]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "hub").glob("*.py"))]
REQUIRED += [f"hub/static/{n}" for n in ("index.html", "app.js", "style.css")]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tscmod").glob("*.py"))]
REQUIRED += [f"web/{n}" for n in ("index.html", "app.js", "style.css")]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tests").glob("*.py"))]
REQUIRED += ["tests/gui-smoke.cjs"]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tests" / "fixtures").glob("**/*")) if p.is_file()]
REQUIRED += ["tools/make_release.py"]

# Optional entries: included when present, never a reason to fail a build/check.
OPTIONAL = ["tests/gui-smoke-hub.cjs"]

INCLUDE = REQUIRED + [rel for rel in OPTIONAL if (ROOT / rel).is_file()]

FORBIDDEN_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".zip", ".7z", ".rar", ".exe", ".dll", ".env", ".pem", ".key"}
FORBIDDEN_PARTS = {".git", "__pycache__", "hub-data", "packages", "inspect", "dist", "agile"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def audit(rel: str) -> None:
    """Reject allowlisted paths that would leak data or machine-specific files."""
    path = Path(rel)
    if path.suffix.casefold() in FORBIDDEN_SUFFIXES:
        raise SystemExit(f"forbidden release file type: {rel}")
    if any(part.casefold() in FORBIDDEN_PARTS for part in path.parts):
        raise SystemExit(f"forbidden release path: {rel}")
    if path.is_absolute() or ".." in path.parts or "\\" in rel:
        raise SystemExit(f"unsafe release path: {rel}")
    if path.suffix.casefold() == ".md" and rel not in PUBLIC_DOCS:
        raise SystemExit(f"unapproved release documentation: {rel}")
    if any((ROOT / parent).is_symlink() for parent in (path, *path.parents)):
        raise SystemExit(f"symbolic link in release path: {rel}")
    # hub/.env.example is the only permitted dot-env file; it holds placeholders only.
    if path.name.startswith(".env") and rel != "hub/.env.example":
        raise SystemExit(f"forbidden environment file: {rel}")


def source_version(rel: str, name: str) -> str:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in stmt.targets
        ):
            return ast.literal_eval(stmt.value)
    raise SystemExit(f"missing {name} in {rel}")


def check_versions(expected_version: str | None) -> None:
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", VERSION):
        raise SystemExit(f"invalid packaging version: {VERSION}")
    for source, version in (
        ("tscmod/__init__.py", source_version("tscmod/__init__.py", "__version__")),
        ("hub/__init__.py", source_version("hub/__init__.py", "HUB_VERSION")),
        ("expected release version", VERSION if expected_version is None else expected_version),
    ):
        if version != VERSION:
            raise SystemExit(f"version mismatch: {source}={version!r}, packaging={VERSION!r}")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    if not re.search(rf"^\s+image:[ \t]+{re.escape(HUB_IMAGE)}:{re.escape(VERSION)}[ \t]*$", compose, re.M):
        raise SystemExit(f"Compose must pin {HUB_IMAGE}:{VERSION}")


def check() -> int:
    missing_required = [rel for rel in REQUIRED if not (ROOT / rel).is_file()]
    missing_optional = [rel for rel in OPTIONAL if not (ROOT / rel).is_file()]
    for rel in INCLUDE:
        audit(rel)
    print(
        json.dumps(
            {
                "version": VERSION,
                "required": len(REQUIRED),
                "present": len(REQUIRED) - len(missing_required),
                "missing_required": missing_required,
                "missing_optional": missing_optional,
                "include_count": len(INCLUDE),
            },
            indent=2,
        )
    )
    return 1 if missing_required else 0


def add_zip_entry(zf: zipfile.ZipFile, rel: str, data: bytes) -> None:
    # Fixed entry metadata makes the tagged CI ZIP reproducible from the same source.
    entry = zipfile.ZipInfo(f"tsc-modmanager/{rel}")
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    zf.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", "-n", "--dry-run", action="store_true")
    parser.add_argument("--expected-version")
    parser.add_argument("--git-commit", help="verified source revision to record in the manifest")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if args.git_commit and not re.fullmatch(r"[0-9a-f]{40}", args.git_commit):
        parser.error("--git-commit must be a full lowercase Git commit ID")
    check_versions(args.expected_version)
    if args.check:
        return check()

    dist = args.output_dir
    dist.mkdir(parents=True, exist_ok=True)
    files = []
    for rel in INCLUDE:
        audit(rel)
        if not (ROOT / rel).is_file():
            raise SystemExit(f"missing release file: {rel}")
    archive = dist / f"TSC-ModManager-{VERSION}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE:
            data = (ROOT / rel).read_bytes()
            files.append({"path": rel, "size": len(data), "sha256": sha(data)})
            add_zip_entry(zf, rel, data)
        build_id = sha("\n".join(f"{f['path']}:{f['sha256']}" for f in files).encode())[:16]
        metadata = {"version": VERSION, "build_id": build_id, "files": files}
        if args.git_commit:
            metadata["git_commit"] = args.git_commit
        add_zip_entry(zf, "RELEASE.json", json.dumps(metadata, indent=2).encode())
    archive_sha = sha(archive.read_bytes())
    (dist / "RELEASE.json").write_text(json.dumps({
        **metadata, "archive": archive.name, "archive_sha256": archive_sha,
    }, indent=2), encoding="utf-8")
    (dist / "MANIFEST.sha256").write_text(
        "\n".join(f"{f['sha256']}  {f['path']}" for f in files) + "\n", encoding="utf-8")
    print(json.dumps({"archive": str(archive), "build_id": build_id, "sha256": archive_sha, "files": len(files)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
