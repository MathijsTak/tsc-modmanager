#!/usr/bin/env python3
"""Build a clean release zip from an explicit allowlist (no inspect/, caches, databases or keys).

Usage:
    python3 tools/make_release.py           build the source-only release archive
    python3 tools/make_release.py --check   report allowlist coverage, write nothing
    python3 tools/make_release.py --windows-7zip-stage DIR
        build the Windows x64 ZIP and co-located corresponding-source attachment
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import stat
import struct
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.8.0"
HUB_IMAGE = "ghcr.io/mathijstak/tscmod-hub"

# Independently reviewed exact upstream 7-Zip 26.06 bytes (S8-01). Updating these
# pins requires a new provenance, architecture, compatibility and licensing review.
SEVEN_ZIP_VERSION = "26.06"
UPSTREAM_RELEASE = f"https://github.com/ip7z/7zip/releases/download/{SEVEN_ZIP_VERSION}"
WINDOWS_DIR = "vendor/7zip/windows-x64"
BUNDLE_PINS = {
    f"{WINDOWS_DIR}/7z.exe": (574_464, "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76"),
    f"{WINDOWS_DIR}/7z.dll": (1_897_984, "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e"),
    f"{WINDOWS_DIR}/License.txt": (6_031, "519ac0a4bded9c18ea02e0afb71f663d8c47373bd9facd3ac96a79f51d77765d"),
    "vendor/7zip/LGPL-2.1.txt": (27_032, "1e7e6bae5a5bde32f1ae5a7c37a082d1ab03cf89354f7f936ac40be9e39a6531"),
    "vendor/7zip/unRarLicense.txt": (1_921, "17bd9fa4399092c777536fff045b41df76ec9d2ac4c9b8e7345d3b8b6ccc7976"),
}
SOURCE_NAME = "7z2606-src.tar.xz"
SOURCE_PIN = (1_567_328, "a4e374c8f864f51df48c2cfd0e1413ec3b2ea030deae852d6a655402ebb61ac4")
NOTICE_PATH = "vendor/7zip/NOTICE.txt"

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

FORBIDDEN_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".zip", ".7z", ".rar", ".exe", ".dll", ".env", ".pem", ".key", ".xz"}
FORBIDDEN_PARTS = {".git", "__pycache__", "hub-data", "packages", "inspect", "dist", "agile"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_pin(data: bytes, pin: tuple[int, str], label: str) -> None:
    size, checksum = pin
    if len(data) != size or sha(data) != checksum:
        raise SystemExit(f"pinned size or SHA-256 mismatch: {label}")


def safe_kind(info: os.stat_result, kind) -> bool:
    return (kind(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def checked_stat(path: Path, kind, label: str) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError:
        raise SystemExit(f"missing or unreadable Windows staging path: {label}") from None
    if not safe_kind(info, kind):
        raise SystemExit(f"unexpected file type, symlink or reparse point in Windows staging: {label}")
    return info


def stage_layout(stage: Path) -> tuple[dict[Path, os.stat_result], dict[str, os.stat_result]]:
    """Require precisely the staged inputs plus their immediate parent dirs."""
    if ".." in stage.parts:
        raise SystemExit("Windows staging directory must not contain '..'")
    dirs = {ancestor: checked_stat(ancestor, stat.S_ISDIR, "staging directory")
            for ancestor in reversed((stage, *stage.parents))}
    if os.name == "posix" and (dirs[stage].st_uid != os.geteuid() or dirs[stage].st_mode & 0o022):
        raise SystemExit("Windows staging must be owned by the builder and not writable by others")
    expected: dict[Path, set[str]] = {}
    for name in (*BUNDLE_PINS, SOURCE_NAME):
        path = Path(name)
        for child in (path, *path.parents):
            if child != Path("."):
                expected.setdefault(child.parent, set()).add(child.name)
    for directory in sorted(expected, key=lambda path: len(path.parts)):
        names = expected[directory]
        path = stage / directory
        dirs[path] = checked_stat(path, stat.S_ISDIR, directory.as_posix())
        try:
            actual = set(os.listdir(path))
        except OSError:
            raise SystemExit(f"cannot list Windows staging directory: {directory}") from None
        if actual != names:
            # Do not print arbitrary local names in build logs.
            missing = ", ".join(sorted(names - actual)) or "none"
            raise SystemExit(f"unexpected Windows staging inventory in {directory}; missing: {missing}")
    inputs = {name: checked_stat(stage / name, stat.S_ISREG, name) for name in (*BUNDLE_PINS, SOURCE_NAME)}
    return dirs, inputs


def read_pinned(stage: Path, rel: str, info: os.stat_result, pin: tuple[int, str]) -> bytes:
    if info.st_size != pin[0]:
        raise SystemExit(f"pinned size or SHA-256 mismatch: {rel}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        with os.fdopen(os.open(stage / rel, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not safe_kind(opened, stat.S_ISREG) or not os.path.samestat(info, opened):
                raise SystemExit(f"staged file changed before reading: {rel}")
            data = stream.read(pin[0] + 1)
    except OSError:
        raise SystemExit(f"cannot read pinned Windows input: {rel}") from None
    verify_pin(data, pin, rel)
    return data


def verify_pe(data: bytes, rel: str) -> None:
    try:
        pe = struct.unpack_from("<I", data, 60)[0]
        machine, = struct.unpack_from("<H", data, pe + 4)
        opt_size, characteristics, magic = struct.unpack_from("<HHH", data, pe + 20)
    except struct.error:
        raise SystemExit(f"invalid Windows PE header: {rel}") from None
    if data[:2] != b"MZ" or pe < 64 or data[pe:pe + 4] != b"PE\0\0":
        raise SystemExit(f"invalid Windows PE header: {rel}")
    if machine != 0x8664 or magic != 0x20B or opt_size < 112 or pe + 24 + opt_size > len(data):
        raise SystemExit(f"expected AMD64 PE32+ Windows image: {rel}")
    if not characteristics & 0x2 or bool(characteristics & 0x2000) != rel.endswith(".dll"):
        raise SystemExit(f"unexpected PE executable/DLL type: {rel}")


def source_attachment() -> dict:
    return {
        "filename": SOURCE_NAME, "size": SOURCE_PIN[0], "sha256": SOURCE_PIN[1],
        "upstream_url": f"{UPSTREAM_RELEASE}/{SOURCE_NAME}",
        "release_url": f"https://github.com/MathijsTak/tsc-modmanager/releases/download/v{VERSION}/{SOURCE_NAME}",
    }


def windows_notice() -> bytes:
    source = source_attachment()
    return f"""Third-party notices — 7-Zip {SEVEN_ZIP_VERSION} (Windows x64)

TSC ModManager uses the unmodified 7-Zip command line program (7z.exe) and
its adjacent archive library (7z.dll), Copyright (C) 1999-2026 Igor Pavlov.
7-Zip is licensed under the GNU LGPL version 2.1 or later, with BSD-licensed
portions and an unRAR restriction on some code. The restriction forbids using
that code to recreate the proprietary RAR compression algorithm; see the terms.
See windows-x64/License.txt, LGPL-2.1.txt and unRarLicense.txt in this directory.
Project: https://www.7-zip.org/

Corresponding upstream source for both binaries: {source['filename']}
SHA-256: {source['sha256']}
Obtain it as a separate attachment at the same release location as this ZIP:
{source['release_url']}
Exact upstream source: {source['upstream_url']}
Windows build instructions: DOC/readme.txt in the source archive.
CLI makefile: CPP/7zip/UI/Console/makefile (7z.exe).
Archive library makefile: CPP/7zip/Bundles/Format7zF/makefile (7z.dll).
""".encode("utf-8")


def read_windows_stage(directory: Path) -> tuple[dict[str, bytes], bytes]:
    # Do not resolve() away symlinks before inspecting every stage component.
    stage = Path.cwd() / directory
    before_dirs, before = stage_layout(stage)
    bundle = {rel: read_pinned(stage, rel, before[rel], pin) for rel, pin in BUNDLE_PINS.items()}
    for name in ("7z.exe", "7z.dll"):
        rel = f"{WINDOWS_DIR}/{name}"
        verify_pe(bundle[rel], rel)
    source = read_pinned(stage, SOURCE_NAME, before[SOURCE_NAME], SOURCE_PIN)
    after_dirs, after = stage_layout(stage)

    def fingerprint(info):
        # Reads may change atime; it is not a write or identity change.
        return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    if (any(not os.path.samestat(info, after_dirs[path]) for path, info in before_dirs.items())
            or any(fingerprint(info) != fingerprint(after[name]) for name, info in before.items())):
        raise SystemExit("Windows staging changed during verification")
    bundle[NOTICE_PATH] = windows_notice()
    return bundle, source


def audit(rel: str) -> None:
    """Reject allowlisted paths that would leak data or machine-specific files."""
    path = Path(rel)
    if path.parts and path.parts[0].casefold() == "vendor":
        raise SystemExit(f"unapproved source release vendor file: {rel}")
    if path.suffix.casefold() in FORBIDDEN_SUFFIXES:
        raise SystemExit(f"forbidden release file type: {rel}")
    if any(part.casefold() in FORBIDDEN_PARTS for part in path.parts):
        raise SystemExit(f"forbidden release path: {rel}")
    if path.is_absolute() or ".." in path.parts or "\\" in rel:
        raise SystemExit(f"unsafe release path: {rel}")
    if path.suffix.casefold() == ".md" and rel not in PUBLIC_DOCS:
        raise SystemExit(f"unapproved release documentation: {rel}")
    for parent in (path, *path.parents):
        try:
            info = (ROOT / parent).lstat()
        except FileNotFoundError:
            continue
        if not safe_kind(info, stat.S_ISREG if parent == path else stat.S_ISDIR):
            raise SystemExit(f"unexpected file type, symlink or reparse point in release path: {rel}")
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


def check(bundle: dict[str, bytes] | None = None) -> int:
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
                "include_count": len(INCLUDE) + len(bundle or {}),
                **({"target": "windows-x64", "verified_bundle_files": list(bundle),
                    "source_attachment": source_attachment()} if bundle is not None else {}),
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


def verify_zip(archive: Path, metadata: dict) -> None:
    with zipfile.ZipFile(archive) as zf:
        prefix = "tsc-modmanager/"
        expected = [prefix + item["path"] for item in metadata["files"]] + [prefix + "RELEASE.json"]
        if zf.namelist() != expected or len({name.casefold() for name in expected}) != len(expected):
            raise SystemExit("ZIP inventory does not match the release allowlist")
        for item in metadata["files"]:
            verify_pin(zf.read(prefix + item["path"]), (item["size"], item["sha256"]), item["path"])
        if json.loads(zf.read(prefix + "RELEASE.json")) != metadata:
            raise SystemExit("ZIP manifest does not match the release metadata")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", "-n", "--dry-run", action="store_true")
    parser.add_argument("--expected-version")
    parser.add_argument("--git-commit", help="verified source revision to record in the manifest")
    parser.add_argument("--output-dir", type=Path, help="default: dist/ for source; dist/windows-x64/ for Windows")
    parser.add_argument("--windows-7zip-stage", type=Path, metavar="DIR",
                        help="explicit Windows x64 target using private prepared 7-Zip inputs")
    args = parser.parse_args()
    if args.git_commit and not re.fullmatch(r"[0-9a-f]{40}", args.git_commit):
        parser.error("--git-commit must be a full lowercase Git commit ID")
    check_versions(args.expected_version)
    bundled = args.windows_7zip_stage is not None
    bundle, source = read_windows_stage(args.windows_7zip_stage) if bundled else ({}, b"")
    if args.check:
        return check(bundle if bundled else None)

    dist = args.output_dir or (ROOT / "dist" / "windows-x64" if bundled else ROOT / "dist")
    if bundled:
        stage, output = args.windows_7zip_stage.resolve(), dist.resolve()
        if stage == output or stage in output.parents:
            parser.error("output directory must not be inside the private Windows input stage")
    for rel in INCLUDE:
        audit(rel)
        if not (ROOT / rel).is_file():
            raise SystemExit(f"missing release file: {rel}")
    archive = dist / f"TSC-ModManager-{VERSION}{'-windows-x64' if bundled else ''}.zip"
    dist.mkdir(parents=True, exist_ok=True)
    files = []
    with tempfile.TemporaryDirectory(prefix=".release-", dir=dist) as temporary:
        temp = Path(temporary)
        candidate = temp / archive.name
        with zipfile.ZipFile(candidate, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel in [*INCLUDE, *bundle]:
                # Bundle exceptions are reachable only from the fixed, fully verified
                # in-memory map above; no binary path exception in the source audit.
                data = bundle[rel] if rel in bundle else (ROOT / rel).read_bytes()
                files.append({"path": rel, "size": len(data), "sha256": sha(data)})
                add_zip_entry(zf, rel, data)
            build_id = sha("\n".join(f"{f['path']}:{f['sha256']}" for f in files).encode())[:16]
            metadata = {"version": VERSION, "build_id": build_id, "files": files}
            if args.git_commit:
                metadata["git_commit"] = args.git_commit
            if bundled:
                metadata.update(target="windows-x64", source_attachment=source_attachment())
            add_zip_entry(zf, "RELEASE.json", json.dumps(metadata, indent=2).encode())
        verify_zip(candidate, metadata)
        archive_sha = sha(candidate.read_bytes())
        (temp / "RELEASE.json").write_text(json.dumps({
            **metadata, "archive": archive.name, "archive_sha256": archive_sha,
        }, indent=2), encoding="utf-8")
        (temp / "MANIFEST.sha256").write_text(
            "\n".join(f"{f['sha256']}  {f['path']}" for f in files) + "\n", encoding="utf-8")
        outputs = [archive.name, "MANIFEST.sha256", "RELEASE.json"]
        if bundled:
            (temp / SOURCE_NAME).write_bytes(source)
            verify_pin((temp / SOURCE_NAME).read_bytes(), SOURCE_PIN, SOURCE_NAME)
            outputs.insert(0, SOURCE_NAME)
            with (temp / "MANIFEST.sha256").open("a", encoding="utf-8") as manifest:
                manifest.write(f"{SOURCE_PIN[1]}  {SOURCE_NAME}\n")
        for name in outputs:
            (temp / name).replace(dist / name)
    print(json.dumps({"archive": str(archive), "build_id": build_id, "sha256": archive_sha, "files": len(files)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
