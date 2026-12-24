#!/usr/bin/env python3
"""Build a clean release zip from an explicit allowlist (no inspect/, caches, databases or keys)."""
from __future__ import annotations
import hashlib, json, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.4.0"
INCLUDE = ["app.py", "TSC-ModManager.bat", "TSC-ModManager-Fresh.bat", "README.md", "TEAM.md"]
INCLUDE += ["agents/AGILE-RULES.md", "agents/team-manifest.json", "agents/validate_team.py"]
INCLUDE += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tscmod").glob("*.py"))]
INCLUDE += [f"web/{n}" for n in ("index.html", "app.js", "style.css")]
INCLUDE += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tests").glob("*.py"))]
INCLUDE += ["tests/gui-smoke.cjs"]
INCLUDE += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "agile").glob("*.md"))]
INCLUDE += ["tools/make_release.py"]

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def main() -> None:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    files = []
    for rel in INCLUDE:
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

if __name__ == "__main__":
    main()
