# Sprint 4 — Release Engineering Report — v0.4.0 Fresh Start

**Role:** `release_engineer`
**Sprint:** 4 — Fresh Start mode
**Date:** 2026-12-24
**Artifact:** `dist/TSC-ModManager-0.4.0.zip`
**Build ID:** `79f7b7c21c6b4df4`
**Archive SHA-256:** `783ca0781bc59e165596567a81cbba05376a6d182b355b100975c15af32355e5`
**Archive size:** 226,936 bytes
**File count:** 55 allowlisted files + `RELEASE.json` inside the archive (56 zip entries); `dist/RELEASE.json` and `dist/MANIFEST.sha256` regenerated.
**Source state:** uncommitted Sprint 4 candidate working tree (`git status --short` shows 11 modified files and the new Fresh Start paths). No production code was edited by this gate; only `tools/make_release.py` was updated for the v0.4.0 allowlist.

## Allowlist change (`tools/make_release.py` only)

- `VERSION` → `0.4.0`.
- Added `TSC-ModManager-Fresh.bat`.
- Added `agents/AGILE-RULES.md`, `agents/team-manifest.json`, `agents/validate_team.py` so `TEAM.md` links resolve inside the archive.
- Existing allowlist preserved: `app.py`, `TSC-ModManager.bat`, `README.md`, `TEAM.md`, `tscmod/*.py`, `web/{index.html,app.js,style.css}`, `tests/test_*.py`, `tests/gui-smoke.cjs`, `agile/*.md`, `tools/make_release.py`.
- No `.bat` filtering exception was needed beyond the explicit allowlist; `.exe`/`.dll` remain excluded.

## Build command and result

```text
cd /home/node/.openclaw/workspace-mathijs/tsc-modmanager
python3 tools/make_release.py
```

Result:

```json
{
  "archive": "/home/node/.openclaw/workspace-mathijs/tsc-modmanager/dist/TSC-ModManager-0.4.0.zip",
  "build_id": "79f7b7c21c6b4df4",
  "sha256": "783ca0781bc59e165596567a81cbba05376a6d182b355b100975c15af32355e5",
  "files": 55
}
```

## Archive audit

Audit script checks on `dist/TSC-ModManager-0.4.0.zip`:

| Check | Result |
|---|---|
| SHA-256 re-computed | matches `783ca0781bc59e165596567a81cbba05376a6d182b355b100975c15af32355e5` |
| Single top-level prefix | `tsc-modmanager/` only |
| `inspect/` present | **no** |
| `__pycache__` / `.pyc` present | **no** |
| `dist/` present | **no** |
| `*.db` / `*.sqlite*` / `-wal` / `-shm` / `-journal` present | **no** |
| `.exe` / `.dll` present | **no** (`.bat` launchers included as intended) |
| Real keys / key-shaped data files present | **no** |
| Per-file hashes in embedded `RELEASE.json` | all match extracted bytes (0 mismatches) |
| Required v0.4.0 additions present | `TSC-ModManager-Fresh.bat`, `agents/AGILE-RULES.md`, `agents/team-manifest.json`, `agents/validate_team.py` all present |
| Version in archive | `0.4.0` (`RELEASE.json`; `tscmod/__init__.py` and `tscmod/server.py` from the allowlisted candidate) |

Extracted file list (55 allowlisted files; `RELEASE.json` is generated inside the zip):

```text
app.py
TSC-ModManager.bat
TSC-ModManager-Fresh.bat
README.md
TEAM.md
agents/AGILE-RULES.md
agents/team-manifest.json
agents/validate_team.py
tscmod/__init__.py
tscmod/config.py
tscmod/containers.py
tscmod/fresh.py
tscmod/installer.py
tscmod/keys.py
tscmod/library.py
tscmod/naming.py
tscmod/native_scanner.py
tscmod/scanner.py
tscmod/server.py
tscmod/store.py
tscmod/updates.py
web/index.html
web/app.js
web/style.css
tests/test_feedback2.py
tests/test_fresh.py
tests/test_fresh_qa.py
tests/test_native_scanner.py
tests/test_regressions.py
tests/test_retry.py
tests/test_round3_qa.py
tests/test_sprint2_qa.py
tests/test_team_charter.py
tests/test_workflows.py
tests/gui-smoke.cjs
agile/CLIENT-ACCEPTANCE.md
agile/CLIENT-VERDICT-01.md
agile/CLIENT-VERDICT-02.md
agile/CLIENT-VERDICT-03.md
agile/CLIENT-VERDICT-04.md
agile/CLIENT-VERDICT-05.md
agile/GATE-04.md
agile/REVIEW-01.md
agile/REVIEW-02.md
agile/REVIEW-03.md
agile/REVIEW-04.md
agile/REVIEW-05.md
agile/SECURITY-04.md
agile/SECURITY-05.md
agile/SPRINT-01.md
agile/SPRINT-02.md
agile/SPRINT-03.md
agile/SPRINT-04.md
agile/UX-04.md
tools/make_release.py
```

## Verification from the extracted archive

Extraction directory: `/tmp/tsc-mm-v040/tsc-modmanager` (disposable; created with Python `zipfile`, since `unzip` is not installed on this host).

| Command | Result |
|---|---|
| `python3 -m unittest discover -s tests -p 'test_*.py'` (run in extracted archive) | **Ran 119 tests in 92.250s — OK** (exit 0). Includes expected synthetic-failure tracebacks from QA failure-path tests. |
| `node --check web/app.js` | passed (exit 0) |
| `node --check tests/gui-smoke.cjs` | passed (exit 0) |
| `NODE_PATH=/home/node/.openclaw/workspace/apps/dashboard/node_modules node tests/gui-smoke.cjs` (extracted archive) | **passed**: all ten tabs, root status, settings, nonmutating preview, accented install, masked dummy key, confirmed uninstall, Fresh Start tab/checklist, confirm gating, reset payload/response and modal error handling. Not a browser rendering test. (exit 0) |
| `python3 agents/validate_team.py` (extracted archive) | `Team: Mathijs Delivery Team — 13 roles` … `VALID` (exit 0) |
| Archive authenticity | re-hashed `dist/TSC-ModManager-0.4.0.zip`; matches recorded SHA-256 |

Note: `tests/gui-smoke.cjs` requires `linkedom`; it is used via `NODE_PATH` from the dashboard install and is not vendored in the archive.

## Release gate status

**Clean-build/audit gate: PASS for this artifact.** The archive contains only allowlisted files, is free of caches/inspect data/databases/binaries/keys, and its full Python suite and GUI smoke pass from a fresh extraction.

Remaining caveats for the Coordinator / Client gate:

- The source tree is still uncommitted, so `build_id` pins the allowlisted content, not a Git commit. Commit the candidate (including `tools/make_release.py`) and rebuild if a commit-pinned artifact is required; zip timestamps also mean the archive SHA is not byte-reproducible across rebuilds unless timestamps are normalized.
- `agile/RELEASE-04.md` (this report) is written after the build and is therefore not inside `TSC-ModManager-0.4.0.zip`; the archive includes the pre-build `agile/*.md` set above.
- Client acceptance (`agile/CLIENT-VERDICT-06.md`) against build id `79f7b7c21c6b4df4` / SHA-256 `783ca0781bc59e165596567a81cbba05376a6d182b355b100975c15af32355e5` is still required before release/tagging.

## Remaining Windows / manual checks (unverified on this host)

- Run `TSC-ModManager.bat`, `TSC-ModManager.bat --fresh`, and `TSC-ModManager-Fresh.bat` on Windows; confirm `py`/`python` fallback, argument forwarding (`%*`), error pause, and the `%LOCALAPPDATA%\TscModManager-Fresh-YYYYMMDD-HHMMSS` directory + startup banner.
- Confirm SQLite/file-lock behavior around reset/archive on Windows (close-before-move, `os.replace` swap, and a scan immediately followed by reset).
- Real browser render: Fresh Start tab at narrow width, modal focus trap/return, native focus-visible ring, screen-reader announcement.
- Verify against a real (or synthetic Windows) RailWorks tree that reset leaves game files untouched and archives land outside the game tree.
- Verify directory/file ACL inheritance for the 0700/0600 intent on Windows (`%LOCALAPPDATA%`), plus archive retention/plaintext-key warning in the README.

## Read-only gate statement

No production code, tests, web assets, or agent files were modified by the Release Engineer. Only `tools/make_release.py` (the allowlist/version) was updated, and the release outputs `dist/TSC-ModManager-0.4.0.zip`, `dist/RELEASE.json`, `dist/MANIFEST.sha256` were generated.
