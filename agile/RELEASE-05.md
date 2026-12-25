# Sprint 5 — Release Engineering Report — v0.5.0

**Role:** `release_engineer`
**Sprint:** 5 — One launcher, manager-data reset in Settings, UTF-8 console fix, RailWorks registry registration
**Date:** 2026-12-25
**Artifact:** `dist/TSC-ModManager-0.5.0.zip`
**Build ID:** `450e81fe59988ac6`
**Archive SHA-256:** `b0fe397c313d7de4ffdcfb74e2b30d4d772cfe5efb59121fd59a69154c19e03d`
**Archive size:** 311,466 bytes
**File count:** 65 allowlisted files + generated `RELEASE.json` inside the archive (66 zip entries); `dist/RELEASE.json` and `dist/MANIFEST.sha256` regenerated (65 manifest lines).
**Source state:** uncommitted Sprint 5 candidate working tree — `git status --short` shows 2 staged entries (`D TSC-ModManager-Fresh.bat`, modified `README.md`) and 9 unstaged modifications (`tests/gui-smoke.cjs`, `tests/test_fresh.py`, `tests/test_fresh_qa.py`, `tools/make_release.py`, `tscmod/__init__.py`, `tscmod/containers.py`, `tscmod/server.py`, `web/app.js`, `web/index.html`) plus 10 untracked Sprint 5 paths (`agile/REVIEW-06.md`, `agile/SECURITY-06.md`, `agile/SECURITY-07.md`, `agile/SPRINT-05.md`, `agile/UX-05.md`, `tests/test_encoding.py`, `tests/test_registry.py`, `tests/test_sprint5_qa.py`, `tscmod/registry.py`). No production code was edited by this gate; the only release-side change is the v0.5.0 allowlist in `tools/make_release.py`, already modified in the candidate working tree.

## Sprint 5 items covered by this build

1. **S5-01** — non-UTF-8 7-Zip console output no longer crashes the reader thread (`tscmod/containers.py::decode_console`, `_extract_7z` captures bytes).
2. **S5-02** — single launcher `TSC-ModManager.bat` (removed `TSC-ModManager-Fresh.bat`), Settings **Manager data → Remove manager data…** reusing the existing FRESH-typed reset modal/endpoint.
3. **S5-03** — `tscmod/registry.py` reads/writes `HKLM\SOFTWARE\Railsimulator.com\RailWorks` `Install_Path`/`EXE_Path` in both registry views with UAC elevation, `/api/registry/status` + `/api/registry/register`, Settings **RailWorks registry** card.
4. **S5-04** — README, independent tests, `__version__`/`APP_VERSION` = `0.5.0`, this report.

## Allowlist (`tools/make_release.py`)

- `VERSION` → `0.5.0`.
- `TSC-ModManager-Fresh.bat` dropped (deleted from the tree via `git rm`); no other `.bat` is listed or matched.
- `agents/AGILE-RULES.md`, `agents/team-manifest.json`, `agents/validate_team.py` still included (team manifest resolves inside the archive).
- `tscmod/*.py` glob now picks up `tscmod/registry.py`; `tests/test_*.py` glob picks up `tests/test_encoding.py`, `tests/test_registry.py`, `tests/test_sprint5_qa.py`; `tests/gui-smoke.cjs` explicit; `agile/*.md` glob picks up the Sprint 5 review/security/UX/sprint records.
- Existing entries preserved: `app.py`, `TSC-ModManager.bat`, `README.md`, `TEAM.md`, `tscmod/*.py`, `web/{index.html,app.js,style.css}`, `tests/test_*.py`, `tests/gui-smoke.cjs`, `agile/*.md`, `tools/make_release.py`.
- `.exe`/`.dll`, `inspect/`, caches, DBs, keys and `dist/` remain outside the allowlist by construction.
- Allowlist size: 65 files.

## Build command and result

```text
cd /home/node/.openclaw/workspace-mathijs/tsc-modmanager
python3 tools/make_release.py
```

Result:

```json
{
  "archive": "/home/node/.openclaw/workspace-mathijs/tsc-modmanager/dist/TSC-ModManager-0.5.0.zip",
  "build_id": "450e81fe59988ac6",
  "sha256": "b0fe397c313d7de4ffdcfb74e2b30d4d772cfe5efb59121fd59a69154c19e03d",
  "files": 65
}
```

`dist/RELEASE.json` records the same `version`, `build_id`, `archive`, `archive_sha256` and the 65 per-file hashes; `dist/MANIFEST.sha256` has 65 lines.

## Archive audit

Checks run against `dist/TSC-ModManager-0.5.0.zip` with Python `zipfile` (read-only after build):

| Check | Result |
|---|---|
| SHA-256 re-computed | matches `b0fe397c313d7de4ffdcfb74e2b30d4d772cfe5efb59121fd59a69154c19e03d` |
| Archive size | 311,466 bytes; 66 zip entries |
| Top-level prefix | `tsc-modmanager/` only |
| `.bat` entries | exactly one: `tsc-modmanager/TSC-ModManager.bat` (sha256 `aa60c124bb3055ac0190ea71c44dbb2006d3c05b046c3363dc05170a9d21be5c`) |
| `TSC-ModManager-Fresh.bat` in archive | **absent** (no entry; allowlist has no such entry) |
| `inspect/` present | **no** |
| `__pycache__` / `*.pyc` present | **no** |
| `dist/` present | **no** |
| `*.db` / `*.sqlite*` / `-wal` / `-shm` / `-journal` present | **no** |
| `.exe` / `.dll` / `.pem` / `.key` / `.pfx` / `.p12` / `.jks` present | **no** |
| Hidden/dot files inside entries | **no** |
| Per-file hashes + sizes in embedded `RELEASE.json` | 65/65 match extracted bytes (0 mismatches) |
| Unexpected extra zip entries | none (only `RELEASE.json` beyond the 65) |
| Version in archive | `0.5.0` in `RELEASE.json`; `tscmod/__init__.py` `__version__ = "0.5.0"`; `tscmod/server.py` `APP_VERSION = "0.5.0"` |
| Vendored `RegDetectandFix.exe` / `RW3RegFix` | **absent** (no `.exe`; not in allowlist) |
| Required v0.5.0 additions present | `tscmod/registry.py`, `tests/test_encoding.py`, `tests/test_registry.py`, `tests/test_sprint5_qa.py`, `agents/{AGILE-RULES.md,team-manifest.json,validate_team.py}` |

### `TSC-ModManager-Fresh` references in packaged files

No live reference exists in shipped runtime/launcher/doc files: `README.md`, `TSC-ModManager.bat`, `tools/make_release.py`, `web/*`, `tscmod/*` contain no occurrence (grep clean, 0 hits).

The literal string still appears in two packaged **test** files as negative assertions proving the launcher is gone, and in packaged **historical** `agile/` records:

- `tests/test_fresh_qa.py:217` — `self.assertFalse((REPO_ROOT / "TSC-ModManager-Fresh.bat").exists())`
- `tests/test_sprint5_qa.py:42` — `self.assertFalse((REPO_ROOT / "TSC-ModManager-Fresh.bat").exists())`
- `tests/test_sprint5_qa.py:63` — `self.assertNotIn("TSC-ModManager-Fresh", text)` (on README/bat/web)
- `agile/CLIENT-VERDICT-06.md`, `agile/GATE-04.md`, `agile/RELEASE-04.md`, `agile/REVIEW-06.md`, `agile/SECURITY-04.md`, `agile/SECURITY-06.md`, `agile/SPRINT-04.md`, `agile/SPRINT-05.md` — Sprint 4 history and Sprint 5 plan text.

These are assertions/history, not launchable paths: there is no `.bat` to execute and no code path that invokes one. The allowlist no longer contains the entry and `tests/test_sprint5_qa.py::test_release_allowlist_drops_the_fresh_bat` enforces that. No test file was edited by release engineering.

## Extraction and verification from the extracted archive

Extraction directory: `/tmp/tsc-mm-v050/tsc-modmanager` (disposable; created with Python `zipfile` — `unzip` is not installed on this host). All commands below ran from the **extracted** tree, not the working copy.

```text
cd /tmp/tsc-mm-v050/tsc-modmanager
```

### 1. Static checks (in the working copy, before build)

| Command | Result |
|---|---|
| `node --check web/app.js` | exit 0 |
| `node --check tests/gui-smoke.cjs` | exit 0 |
| `python3 -m compileall -q tscmod app.py` | exit 0 |
| `python3 agents/validate_team.py` | `Team: Mathijs Delivery Team — 13 roles` … `VALID`, exit 0 |

### 2. Full Python suite (from extracted archive)

```text
NODE_PATH=/app/node_modules python3 -m unittest discover -s tests -p 'test_*.py'
```

Result: **`Ran 224 tests in 145.180s` — `OK`**. Baseline before Sprint 5 was 119 tests (`agile/CLIENT-VERDICT-06.md`); the 105 new tests are `tests/test_encoding.py`, `tests/test_registry.py`, `tests/test_sprint5_qa.py` and the extended `tests/test_fresh*.py`. Logged tracebacks during the run are expected synthetic-failure fixtures (`synthetic QA scan failure`, `synthetic QA temp build failure`) exercised by the tests; the run exited `0`.

### 3. GUI smoke (from extracted archive)

```text
NODE_PATH=/app/node_modules node tests/gui-smoke.cjs
```

Result (exit 0):

```text
DOM/API smoke passed: all ten tabs, root status, settings, Manager data card and unchanged reset flow, RailWorks registry card/status/register/errors/escaping, nonmutating preview, accented install, masked dummy key, confirmed uninstall, Fresh Start tab/checklist, confirm gating, reset payload/response and modal error handling. Not a browser rendering test.
```

(`linkedom` resolves from `/app/node_modules` via `NODE_PATH`.)

### 4. Launcher regression (covered by the suite)

- `tests/test_sprint5_qa.py::LauncherContractTests` — the only `.bat` in the extracted tree is `TSC-ModManager.bat`; it forwards `%*` twice, keeps `where py`, `python app.py %*`, `py -3 app.py %*`, `if errorlevel 1 pause`; no `--fresh %*` hard-coding; no live reference to the removed launcher in README/web/bat; allowlist contains exactly one `.bat`.
- `tests/test_fresh_qa.py::LauncherScriptQATests` — same contract, independently.

### 5. Key file hashes (from embedded manifest)

| Path | Size | SHA-256 |
|---|---:|---|
| `TSC-ModManager.bat` | 132 | `aa60c124bb3055ac0190ea71c44dbb2006d3c05b046c3363dc05170a9d21be5c` |
| `README.md` | 17,504 | `41deda27493ff8566c7a66540410489cdb059f9401f5ae912b0f0d7f3456e64d` |
| `tscmod/containers.py` | 16,627 | `252c20d11c6edea7724bb811f167185e16b5ed823e0e6a378d28dd9c09109b01` |
| `tscmod/registry.py` | 26,428 | `64c2dce18a978d802bb0def38b7fa096223f22e8bf224a50ca18f9f88e79e96d` |
| `tscmod/server.py` | 32,782 | `5ed0344fe8fd930e3c03a69008bfc52f7cb3a1a345f815ac9f0f39e3fb224d60` |
| `web/index.html` | 19,711 | `3c65287effd117ee63573fffd355b082415a24a650b78a3af7ba0eed7723a29e` |
| `web/app.js` | 50,696 | `738ab6b2dfc91cbd84bc8ed69616e9ebf4a980904f46b91f217334f783650b13` |
| `tests/test_encoding.py` | 6,000 | `460db3f3504ae40d10793b1ace8bb3c55f74af7cc6e207ae914d37a4345fd1c7` |
| `tests/test_registry.py` | 35,851 | `d06e1537b2bc48657cb9e4a01dfa956562a55f371610d7059f8205b5195143d7` |
| `tests/test_sprint5_qa.py` | 30,901 | `5869c7d580f764fa7ea772f99d13f1fbeff22aed2031c5ab6c0da03117dee99f` |
| `tests/gui-smoke.cjs` | 25,543 | `bdd1df6ced2e48b399bc7c1a2662608b3a86e8d5e18393e93e3c294e502ced4c` |
| `tools/make_release.py` | 2,285 | `35f0e2dd1eb753ff344d80575dca6706a51cd4d650c03421de1580c48a4c6d24` |

## Packaged file list (65 allowlisted + generated `RELEASE.json`)

```text
app.py
TSC-ModManager.bat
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
tscmod/registry.py
tscmod/scanner.py
tscmod/server.py
tscmod/store.py
tscmod/updates.py
web/index.html
web/app.js
web/style.css
tests/test_encoding.py
tests/test_feedback2.py
tests/test_fresh.py
tests/test_fresh_qa.py
tests/test_native_scanner.py
tests/test_registry.py
tests/test_regressions.py
tests/test_retry.py
tests/test_round3_qa.py
tests/test_sprint2_qa.py
tests/test_sprint5_qa.py
tests/test_team_charter.py
tests/test_workflows.py
tests/gui-smoke.cjs
agile/CLIENT-ACCEPTANCE.md
agile/CLIENT-VERDICT-01.md
agile/CLIENT-VERDICT-02.md
agile/CLIENT-VERDICT-03.md
agile/CLIENT-VERDICT-04.md
agile/CLIENT-VERDICT-05.md
agile/CLIENT-VERDICT-06.md
agile/GATE-04.md
agile/RELEASE-04.md
agile/REVIEW-01.md
agile/REVIEW-02.md
agile/REVIEW-03.md
agile/REVIEW-04.md
agile/REVIEW-05.md
agile/REVIEW-06.md
agile/SECURITY-04.md
agile/SECURITY-05.md
agile/SECURITY-06.md
agile/SECURITY-07.md
agile/SPRINT-01.md
agile/SPRINT-02.md
agile/SPRINT-03.md
agile/SPRINT-04.md
agile/SPRINT-05.md
agile/UX-04.md
agile/UX-05.md
tools/make_release.py
RELEASE.json (generated inside the zip)
```

## Build note (reproducibility)

This report was written **after** the build and is therefore not inside `TSC-ModManager-0.5.0.zip`; the recorded build id covers exactly the 65 files above. Because the allowlist uses an `agile/*.md` glob, a later rebuild that includes this file will produce a different build id — that is expected, and the SHA-256 `b0fe397c313d7de4ffdcfb74e2b30d4d772cfe5efb59121fd59a69154c19e03d` remains the identity of the accepted artifact. The prior 0.4.0 report handled the same self-reference differently (its own file was already in its payload); no attempt is made here to force a self-referential hash.

## Remaining Windows checks (not verifiable on this Linux host)

These are open manual checks for Mathijs/client acceptance on Windows; none was exercised by this gate:

1. **Single launcher, real Windows:** double-click `TSC-ModManager.bat`; confirm `py -3` is chosen when the launcher is present, `python` fallback otherwise, and `if errorlevel 1 pause` holds the window on failure.
2. **`--fresh` through `%*`:** `TSC-ModManager.bat --fresh` must produce the v0.4.0 behavior — new `TscModManager-Fresh-<timestamp>` data directory, clean DB, old data archived, no hard-coded flag.
3. **UAC + registry write for real:** Settings → **RailWorks registry** → *Register RailWorks path (admin)*; accept the UAC prompt; then in an elevated or normal `cmd`:
   `reg query "HKLM\SOFTWARE\Railsimulator.com\RailWorks" /v Install_Path` and `/v EXE_Path`, plus `reg query "HKLM\SOFTWARE\WOW6432Node\Railsimulator.com\RailWorks"` for the 32-bit view. Expect `Install_Path` with a trailing `\` and `EXE_Path` = `<root>\RailWorks.exe`. Cancel-the-UAC path must report "Elevation was cancelled or denied by Windows." and write nothing.
4. **Non-English 7-Zip error:** on a Windows locale using a non-UTF-8 OEM code page, trigger a 7-Zip error (bad/corrupt archive with a non-ASCII path or message) and confirm a readable error in the UI instead of a `UnicodeDecodeError` traceback. Glyph fidelity for non-Latin console text is explicitly not claimed.
5. **Remove manager data from Settings:** on a real profile, Settings → *Remove manager data…* → type `FRESH` → confirm; verify the data directory is archived as `archive-<timestamp>`, the DB is clean, settings/keys follow the chosen checkboxes, and the RailWorks game folder is untouched.
6. **Registry card on a machine without the key / without `RailWorks.exe`:** confirm the disabled/unsupported states and the validation messages render correctly, and that no UAC prompt appears when validation fails.
7. **Real drag-and-drop, drag of a `.rar` with an accented internal name, and a real game-folder scan** remain manual smoke items from earlier sprints (unchanged by v0.5.0).

## Verdict

**Release gate: PASS for the build.** The v0.5.0 artifact is built from the v0.5.0 allowlist, contains exactly one `.bat` (`TSC-ModManager.bat`), no removed launcher entry, no `.exe`/`.dll`, no `inspect/`, no caches, no DB or key material; embedded hashes match all 65 files; the extracted archive passes 224 Python tests and the GUI smoke. Windows-only behavior (UAC/registry, launcher, real 7-Zip code page) remains listed above as unverified here.
