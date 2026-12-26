#!/usr/bin/env python3
"""Build a clean release zip from an explicit allowlist (no inspect/, caches, databases or keys).

Usage:
    python3 tools/make_release.py           build the release archive
    python3 tools/make_release.py --check   report allowlist coverage, write nothing
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.6.0"

# Required entries: every one must exist before a build is attempted.
REQUIRED = ["app.py", "TSC-ModManager.bat", "README.md", "TEAM.md", ".dockerignore", "docker-compose.yml"]
REQUIRED += ["agents/AGILE-RULES.md", "agents/team-manifest.json", "agents/validate_team.py"]
REQUIRED += ["hub/Dockerfile", "hub/.env.example"]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "hub").glob("*.py"))]
REQUIRED += [f"hub/static/{n}" for n in ("index.html", "app.js", "style.css")]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tscmod").glob("*.py"))]
REQUIRED += [f"web/{n}" for n in ("index.html", "app.js", "style.css")]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tests").glob("*.py"))]
REQUIRED += ["tests/gui-smoke.cjs"]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tests" / "fixtures").glob("**/*")) if p.is_file()]
REQUIRED += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "agile").glob("*.md"))]
REQUIRED += ["tools/make_release.py"]

# Optional entries: included when present, never a reason to fail a build/check.
OPTIONAL = ["hub/README.md", "tests/gui-smoke-hub.cjs"]

INCLUDE = REQUIRED + [rel for rel in OPTIONAL if (ROOT / rel).is_file()]

FORBIDDEN_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".zip", ".7z", ".rar", ".exe", ".dll", ".env", ".pem", ".key"}
FORBIDDEN_PARTS = {".git", "__pycache__", "hub-data", "packages", "inspect", "dist"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def audit(rel: str) -> None:
    """Reject allowlisted paths that would leak data or machine-specific files."""
    path = Path(rel)
    if path.suffix.casefold() in FORBIDDEN_SUFFIXES:
        raise SystemExit(f"forbidden release file type: {rel}")
    if any(part in FORBIDDEN_PARTS for part in path.parts):
        raise SystemExit(f"forbidden release path: {rel}")
    if path.is_absolute() or ".." in path.parts:
        raise SystemExit(f"unsafe release path: {rel}")
    # hub/.env.example is the only permitted dot-env file; it holds placeholders only.
    if path.name.startswith(".env") and rel != "hub/.env.example":
        raise SystemExit(f"forbidden environment file: {rel}")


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


def main() -> int:
    if any(arg in ("--check", "-n", "--dry-run") for arg in sys.argv[1:]):
        return check()

    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    files = []
    for rel in INCLUDE:
        audit(rel)
        path = ROOT / rel
        if not path.is_file():
            raise SystemExit(f"missing release file: {rel}")
        data = path.read_bytes()
        files.append({"path": rel, "size": len(data), "sha256": sha(data)})
    build_id = sha("\n".join(f"{f['path']}:{f['sha256']}" for f in files).encode())[:16]
    archive = dist / f"TSC-ModManager-{VERSION}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE:
            zf.write(ROOT / rel, f"tsc-modmanager/{rel}")
        zf.writestr("tsc-modmanager/RELEASE.json", json.dumps({"version": VERSION, "build_id": build_id, "files": files}, indent=2))
    archive_sha = sha(archive.read_bytes())
    (dist / "RELEASE.json").write_text(json.dumps({
        "version": VERSION, "build_id": build_id, "archive": archive.name,
        "archive_sha256": archive_sha, "files": files,
    }, indent=2), encoding="utf-8")
    (dist / "MANIFEST.sha256").write_text(
        "\n".join(f"{sha((ROOT / f['path']).read_bytes())}  {f['path']}" for f in files) + "\n", encoding="utf-8")
    print(json.dumps({"archive": str(archive), "build_id": build_id, "sha256": archive_sha, "files": len(files)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
