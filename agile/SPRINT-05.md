# Sprint 5 — One launcher, manager-data reset in Settings, UTF-8 crash fix, registry registration

**Owner:** Product Owner · **Plan date:** 2026-12-25 · **Baseline:** v0.4.0, 119 tests passing
(`python3 -m unittest discover -s tests -p 'test_*.py'` → `Ran 119 tests in 82.286s — OK`, evidence in
`agile/CLIENT-VERDICT-06.md`).
**Target version:** v0.5.0.

## User feedback (verbatim intent, 4 items)

1. "Two `.bat` files is confusing — I want one launcher." Keep `TSC-ModManager.bat` only; it already forwards
   `%*`, so `TSC-ModManager.bat --fresh` must work. Remove `TSC-ModManager-Fresh.bat`. Add a **remove manager data**
   option in Settings for people who do not use Fresh Start.
2. Windows crash: traceback in the subprocess reader thread,
   `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xb8 in position …`. The app must not crash on 7-Zip console
   output in a non-UTF-8 code page.
3. Use the supplied `RegDetectandFix.exe` / `RW3RegFix` behaviour to register the correct RailWorks path.
4. Version `0.5.0`.

## Input evidence and inspection result (read-only, nothing executed)

Inspected file: `media/inbound/openclaw-staged-…/input-RegDetectandFix---e05112f3-….exe`
(221,064 bytes, `MZ`/PE, machine `0x14c`, 3 sections). Findings:

- .NET 2.0 **WinForms** assembly, internal name `RW3RegFix.exe`, `Form1` with fields
  `rwRegRoot`, `steamRegRoot`, `rwPath`, `rwExe`, `rwCurrentRegPath`, `rwCurrentRegExe`.
- Manifest: `<requestedExecutionLevel level="requireAdministrator">` — it re-launches elevated and expects UAC.
- Embedded strings (UTf-16LE resources) confirm the exact target:
  `HKEY_LOCAL_MACHINE\SOFTWARE\Railsimulator.com\RailWorks`, values `Install_Path` and `EXE_Path`.
- Its own log lines: `Railworks Install_Path: …\railworks\` (trailing separator) and
  `Railworks EXE_Path: …\railworks\RailWorks.exe`; fallbacks `HKEY_LOCAL_MACHINE\SOFTWARE\Valve\Steam\InstallPath`,
  default Steam location, then a manual "browse to RailWorks.exe" dialog.
- **No CLI**: it is a GUI-only tool (buttons "Reset Registry"/browse, message boxes). It cannot be driven
  non-interactively and it must not be launched by the manager.

**Consequence:** we re-implement the *behaviour* (write the two `REG_SZ` values under that key with UAC elevation) in
Python and do not shell out to the vendor tool. The supplied `.exe` is **not** committed, copied into `tscmod/`, or
shipped in the build.

## Corrections to the incoming draft plan (repository reality)

| Draft plan said | Repo says | Correction |
|---|---|---|
| new `app/util/registry.py` | package is `tscmod/` | `tscmod/registry.py` |
| `core/io.py` | decoding lives in `tscmod/containers.py` | fix `tscmod/containers.py` (+ export helper) |
| `api.py` | HTTP layer is `tscmod/server.py` | endpoints there |
| `/api/status`, `/api/register` | `/api/state` and `/api/health` already exist | `/api/registry/status`, `/api/registry/register` |
| run `RegDetectandFix.exe` via subprocess on button click | tool is GUI-only + `requireAdministrator` | never launch it; write the keys ourselves |
| `docs/CHANGELOG.md` | repo keeps sprint/release docs in `agile/` | `agile/RELEASE-05.md` |
| Linux path raises `NotImplementedError` | it is a platform limit, not a missing feature | dedicated `RegistryUnsupported` → HTTP 501 |
| replace `TSC-ModManager-Fresh.bat` | `TSC-ModManager.bat` already forwards `%*`; release allowlist and a QA test reference the Fresh bat | delete the bat **and** update `tools/make_release.py`, `tests/test_fresh_qa.py`, README |

## Sprint goal

One launcher, one place to reset manager data, no crash on non-UTF-8 7-Zip output, and a Settings action that writes
the same RailWorks registry values the Just Trains tool writes — with the game folder never touched.

**Demo script:** `TSC-ModManager.bat` (no other launcher present) → Settings shows **Manager data** (remove data
button) and **RailWorks registry** cards → click *Remove manager data…* → the existing FRESH-typed archive reset opens
from Settings → confirm → data archived, clean DB. Then click *Register RailWorks path* → UAC prompt → registry shows
`Install_Path`/`EXE_Path` matching the saved root → scanning a `.rar` with a Cyrillic 7-Zip error message shows a
readable error instead of a traceback.

## Scope

**In scope:** S5-01 console decoding; S5-02 single launcher + Settings "remove manager data" (reusing the existing
reset modal/endpoint) + release allowlist/doc updates; S5-03 registry read/write module with UAC elevation, API
status/register endpoints, Settings card, mocked tests; S5-04 docs, tests, version `0.5.0`, release notes.
**Out of scope:** deleting archives automatically or any "purge archives" button (archive-first stays); bundling,
shipping or redistributing the Just Trains `.exe`; live Windows registry writes or native Windows validation in this
environment; changing the vendor tool; rewriting Steam library discovery; auto-writing the registry at startup
(only an explicit user action); code signing; installer/packaging format changes.

## Capacity and ownership

| Role | Items | Write scope |
|---|---|---|
| `backend_senior` | S5-01, S5-03 backend, S5-04 version strings | `tscmod/containers.py`, `tscmod/registry.py` (new), `tscmod/server.py`, `tscmod/__init__.py`, `tests/test_encoding.py` (new), `tests/test_registry.py` (new) |
| `frontend_senior` | S5-02 UI, S5-03 Settings card | `web/index.html`, `web/app.js`, `web/style.css`, `tests/gui-smoke.cjs` (sole writer of `web/*` for the whole sprint, S5-02 then S5-03) |
| `intern` | S5-02 launcher removal, README | `TSC-ModManager.bat` (unchanged/verify), delete `TSC-ModManager-Fresh.bat`, `README.md` |
| `qa_engineer` | independent tests, launcher regression | `tests/test_sprint5_qa.py` (new), `tests/test_fresh_qa.py` (launcher test only) |
| `release_engineer` | S5-02 allowlist, S5-04 build | `tools/make_release.py`, `agile/RELEASE-05.md` |
| `head_developer` | review | none (report only) |
| `security_reviewer` | elevation/registry/path safety | `agile/SECURITY-06.md` |
| `ux_accessibility` | Settings cards, modal reuse | `agile/UX-05.md` |
| `scrum_master` | gate checklist, retro | `agile/GATE-05.md` |
| `client` | acceptance | `agile/CLIENT-VERDICT-07.md` |
| `coordinator` | integration, gate order | integration only |

Sizes: **S** ≤ ½ day, **M** ≈ 1 day.

## Backlog

### S5-01 — Never crash on non-UTF-8 7-Zip console output
**Owner:** `backend_senior` · **Reviewers:** `head_developer`, `security_reviewer` · **Size:** S · **Priority:** Must

**Root cause (verified in code):** `tscmod/containers.py::_extract_7z` calls
`subprocess.run(…, capture_output=True, text=True, …)`. `text=True` decodes the child's stdout/stderr with the
locale encoding (UTF-8 here), and 7-Zip writes its console messages in the OEM code page — `0xb8` is a valid byte in
cp866/cp1251/cp437/GBK but an invalid UTF-8 continuation byte, so the decode raises inside `subprocess`'s reader
thread and the useful error text (plus the return code context) is lost.

**Acceptance criteria**
- New helper `decode_console(data: bytes) -> str` in `tscmod/containers.py` with the fixed chain
  `utf-8-sig` → `utf-8` (strict) → `gbk` (strict) → `cp866` → `cp1251` → `cp437` → `latin-1`, the last three with
  `errors="replace"`. It never raises for any byte string (including lone `0xb8`, empty input, invalid UTF-8
  sequences, NUL bytes).
- Contract stated in the docstring: the helper preserves the ASCII subset (exit codes, file names, `7-Zip`/`ERROR`
  tokens) and never claims exact glyph fidelity for the console language; it is used for *error display only*.
- `_extract_7z` no longer passes `text=True`; it captures bytes and decodes `stdout`/`stderr` with the helper before
  building the error message. Return codes, timeout handling, `stdin=DEVNULL`, `CREATE_NO_WINDOW` and the
  "wrong password"/"encrypted archive" classification are unchanged.
- Error text still contains the last non-empty line and, when no line survives, `exit <code>`; the message never
  contains raw undecodable bytes and never a vendor password (the command line stays out of it).
- `-sccUTF-8` is **not** added: unknown switches make older 7-Zip/p7zip builds exit with an error, which the manager
  would misreport as a broken archive. Recorded here as a considered-and-rejected option; revisit only with a
  documented minimum 7-Zip version.
- No other call site changes: `tscmod/native_scanner.py::_serz_convert` and `tscmod/installer.py` capture bytes and
  never decode console text, so they are already safe (verified: `grep -rn "text=True"` → one hit, in `containers.py`).
- Tests (`tests/test_encoding.py`): the helper against UTF-8, a cp1251 Russian line containing `0xb8`, a GBK byte
  sequence, pure high-byte garbage, empty bytes and invalid sequences — assert no exception and ASCII preserved; plus
  an end-to-end `_extract_7z` test using a stub 7-Zip executable that writes a cp866 error line and exits `2`,
  asserting an `ExtractResult.error` string and no escaping traceback.

### S5-02 — One launcher, and manager-data reset from Settings
**Owner:** `intern` (launcher/README), `frontend_senior` (Settings UI), `release_engineer` (allowlist),
`qa_engineer` (launcher regression) · **Reviewer:** `ux_accessibility`, `head_developer` · **Size:** M · **Priority:** Must

**Acceptance criteria**
- `TSC-ModManager-Fresh.bat` is deleted from the working tree (via `git rm`, not `rm`). `TSC-ModManager.bat` is the
  single launcher, keeps `where py` → `python app.py %*` / `py -3 app.py %*` and `if errorlevel 1 pause`, and
  `TSC-ModManager.bat --fresh` produces exactly the v0.4.0 `--fresh` data directory behaviour (no new flag parsing).
- No live reference to the removed launcher remains outside historical `agile/` records: `grep -rn "TSC-ModManager-Fresh" README.md web tools tests TSC-ModManager.bat`
  returns nothing. Release allowlist in `tools/make_release.py` drops the file, so a build cannot fail on it.
- `tests/test_fresh_qa.py::LauncherScriptQATests` is rewritten: asserts the Fresh bat does **not** exist, that the
  single bat forwards `%*` and both interpreter invocations, keeps `where py` and `if errorlevel 1 pause`, and that
  `make_release.INCLUDE` contains no `TSC-ModManager-Fresh.bat`.
- Settings gains a **Manager data** card with a `Remove manager data…` button. It calls the existing
  `openFreshReset()` (S4-03 modal): typed `FRESH` gating, `Keep settings`/`Keep keys` defaults off, the
  "archives manager data only / does not uninstall or delete game files" warning, `archive-<timestamp>` naming,
  Escape/Cancel closing without an API call, 400/409 shown in the modal, and `POST /api/fresh/reset` are **unchanged**.
  No second modal, no new endpoint, no new reset semantics.
- After a successful reset the Settings view refreshes and the toast/modal names the archive folder; the button is
  keyboard reachable with visible focus, has an accessible name, and its supporting text states that data is archived,
  never deleted, and that the RailWorks folder is untouched.
- `tests/gui-smoke.cjs` covers: the Settings button exists on the Settings tab, opens the modal, `FRESH` gating still
  blocks submit, the posted payload is `{confirm, keep_settings, keep_keys}`, and success/error render as today.

### S5-03 — Registry status and registration (UAC, mocked tests)
**Owner:** `backend_senior` (module/API/tests), `frontend_senior` (Settings card + smoke) · **Reviewers:**
`head_developer`, `security_reviewer` · **Size:** M · **Priority:** Must

**Acceptance criteria — module `tscmod/registry.py` (stdlib only, no third-party deps)**
- Constants: subkey `SOFTWARE\Railsimulator.com\RailWorks`, values `Install_Path` (`REG_SZ`) and `EXE_Path`
  (`REG_SZ`), exe name `RailWorks.exe`. `winreg` is imported lazily inside `os.name == "nt"`-guarded functions so the
  module imports and tests run on Linux; non-Windows entry points raise `RegistryUnsupported` (a dedicated exception,
  not `NotImplementedError`).
- `read_values()` returns per-view results for the 32-bit (`KEY_WOW64_32KEY`) and 64-bit views, tolerating a missing
  key and access-denied, plus a resolved `install_path`/`exe_path` and `source_view`. Reading prefers a view whose
  `Install_Path` validates; a trailing separator is accepted either way.
- `normalize_install_path(root)` returns an absolute path with exactly one trailing `\` (vendor-tool convention) and
  collapses `.`/`..`/forward slashes; `expected_exe_path(root)` returns `<root>\RailWorks.exe`.
- `write_values(root)` writes both values as `REG_SZ` via `CreateKeyEx(…, KEY_SET_VALUE | view_flag)` into the 32-bit
  **and** 64-bit views, returning per-view `ok`/`error`. A view that fails does not abort the other; a partial result is
  reported as `partial`, never as success. It never deletes the key or any other value, and never writes outside this
  subkey.
- Validation before any elevation: the root must exist, be a directory (not a link target outside the chosen path, not
  a file), and contain `RailWorks.exe`; otherwise no elevation is attempted and the API returns 400 with a specific
  message.
- `status(root)` returns `{supported, platform, install_path, exe_path, views, matches_saved_root, exe_exists,
  needs_elevation, error}` and never raises; on Linux it returns `supported:false` with a reason and no registry data.

**Acceptance criteria — elevation**
- `register_with_elevation(root, timeout=120)` creates a private temp dir (`0700`), writes a request JSON
  (`{"root": …}`), and calls
  `ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, '-m tscmod.registry --request "<req>" --result "<res>"', None, 1)`.
  No `shell=True`, no command string interpolation of the path, one fixed module and fixed arguments.
- `ShellExecuteW` returning ≤ 32 maps to a clear error (`5` → "Elevation was cancelled or denied by Windows."), and no
  write is claimed.
- The parent polls the result file (0.2 s interval) until the timeout, accepts only a regular file (rejects a symlink,
  rejects > 8 KiB), parses `{ok, error, views, install_path, exe_path}`, and removes the temp dir in `finally`.
  Timeout, unreadable or malformed result → explicit failure message, never a silent success. While one registration
  is in flight, a second request is rejected (409) to avoid stacked UAC prompts.
- The child entry point (`python -m tscmod.registry --request … --result …`) re-validates the root itself, performs the
  write, writes the result file, exits `0`/`1` (and `2` on unsupported platforms). It prints nothing that contains
  other registry data and logs no key values.

**Acceptance criteria — API and UI**
- `GET /api/registry/status` (optional `?root=`; defaults to the saved root) → `status(...)` payload, `200` even when
  unsupported (with `supported:false`).
- `POST /api/registry/register` with `{"root": "...", "elevate": true}` (bools strict, `elevate` default `true`) →
  validate → elevate → `{ok, install_path, exe_path, views, already_correct}`. Non-Windows → `501` with a plain
  message; invalid root → `400`; concurrent register → `409`. Endpoints live behind the existing local-origin/header
  boundary, and the activity log records `registry.register` with the path only (no key values, nothing secret).
- `/api/state` is **not** changed (no registry read on every refresh); the Settings tab fetches
  `/api/registry/status` when opened.
- Settings gains a **RailWorks registry** card: shows `Install_Path`/`EXE_Path` from the registry, whether they match
  the saved RailWorks root, the view(s) that answered, a `Register RailWorks path (admin)` button that explains the
  UAC prompt and that it writes `HKLM\SOFTWARE\Railsimulator.com\RailWorks`, and the result/`501` state. All server
  values go through `esc()`; the card is keyboard reachable with visible focus, AA contrast, and readable at the
  supported narrow width. On unsupported platforms the button is disabled with the reason shown.
- Tests (`tests/test_registry.py`, no real registry access): a fake `winreg` module in `sys.modules` with a dict store
  covering read both views, missing key, access denied, write both views, partial view failure, normalization
  (trailing separator, forward slashes, `..`), exe expectation, and validation rejections (missing `RailWorks.exe`,
  file path, nonexistent path); `RegistryUnsupported` on Linux and `501` from the API; elevation helper with a stubbed
  launcher writing a canned result (success, error, cancel `5`, timeout, malformed file); assert no write call happens
  when validation fails and that a second in-flight register returns `409`.

### S5-04 — Docs, tests, version 0.5.0, release notes
**Owner:** `intern` (README), `backend_senior` (version strings), `qa_engineer` (independent tests),
`release_engineer` (release notes) · **Reviewer:** `head_developer` · **Size:** S · **Priority:** Must

**Acceptance criteria**
- README: single launcher (`TSC-ModManager.bat`, `--fresh` documented there), Settings **Remove manager data…**
  (what it archives, what it never touches, that archives are kept until the user removes them), the **RailWorks
  registry** card (exact key/values, UAC, that this reproduces the vendor tool's behaviour without shipping or running
  it), the encoding fix under limitations (console output decoding, no claim of perfect non-Latin rendering), the exact
  test command, and any still-unverified Windows checks.
- `tscmod/__init__.py` `__version__` and `tscmod/server.py` `APP_VERSION` are `0.5.0`; `/api/health` reports it.
- `agile/RELEASE-05.md` lists the four items, changed files, the allowlist (no `.bat` other than
  `TSC-ModManager.bat`, no `.exe`/`.dll`, no `inspect/`, no DB), build id and SHA-256 after QA/acceptance.
- Independent `tests/test_sprint5_qa.py`: no-launcher regression, encoding regression with a stub 7-Zip, registry
  API validation paths against a fake `winreg`, settings-card contract at the API level; disposable temp dirs only.
- Full suite green with a recorded count; `node --check web/app.js`, `node --check tests/gui-smoke.cjs`,
  `python3 -m compileall -q tscmod app.py`, `python3 agents/validate_team.py` all pass.

## Test plan

1. **Unit/integration (headless):** `python3 -m unittest discover -s tests -p 'test_*.py'` — baseline 119 tests must
   stay green plus the new `tests/test_encoding.py`, `tests/test_registry.py`, `tests/test_sprint5_qa.py`.
2. **Encoding regression:** stub 7-Zip emitting `0xb8` bytes on stderr → readable error, no traceback.
3. **Registry (mocked):** fake `winreg` store; fake elevation launcher writing result files (success/error/cancel/
   timeout/garbage); Linux `501`; no write on invalid root; `409` on concurrent register.
4. **GUI smoke:** `node tests/gui-smoke.cjs` — Settings data card opens the existing modal and posts the unchanged
   payload; registry card renders status, calls register, shows `501`/error; no `web/*` regressions on the other tabs.
5. **Release:** allowlist build, archive audit (no `.exe`, no removed `.bat`), SHA-256.
6. **Windows/manual (unverified here, must be listed as such):** real `TSC-ModManager.bat --fresh`; a real UAC prompt
   and `reg query HKLM\SOFTWARE\Railsimulator.com\RailWorks` (both views) after register; a real 7-Zip error on a
   non-English Windows; removal of manager data on a real profile.

## Risks

- **HKLM write blast radius:** we write two `REG_SZ` values under one vendor subkey, never delete, never touch
  `HKEY_LOCAL_MACHINE\SOFTWARE\Valve\Steam`. Mitigation: fixed key/value allowlist in code, security review, mocked
  tests asserting the exact key path and value names.
- **32/64-bit view mismatch:** the vendor tool and Steam on this machine are 32-bit-era; another RailWorks consumer may
  read the 64-bit view. Mitigation: write both views, read whichever validates, and surface the answering view in the UI.
- **Elevation trust boundary:** a result file the parent trusts. Mitigation: private `0700` temp dir, fixed module
  target, no shell, regular-file-only result with a size cap, re-validation inside the elevated child.
- **UAC friction / accidental double prompts:** 409 lock while in flight; explicit button, never automatic at startup.
- **Encoding fallback mojibake:** documented contract is "never crash, keep ASCII/exit context"; glyph fidelity for
  non-Latin consoles is not claimed.
- **Launcher removal breaks docs/shortcuts/release allowlist:** grep-based AC plus allowlist and QA regression in the
  same item; historical `agile/` mentions stay untouched.
- **Scope creep to archive deletion:** explicitly out of scope; archives remain until the user removes them.
- **Third-party `.exe` leaking into the repo or build:** `.gitignore`/allowlist audit and an archive scan for `.exe`
  in the release gate.

## Gate plan

1. Plan/backlog approved (PO + Scrum Master): this file; `agile/GATE-05.md` checklist.
2. Implementation in the disjoint write scopes above; `frontend_senior` lands S5-02 UI before S5-03 UI (single writer of
   `web/*`); Coordinator integrates.
3. Independent QA (`qa_engineer`): new QA tests + full-suite count, launcher and encoding regressions.
4. `head_developer` review: no open Critical/High findings (`agile/REVIEW-06.md`).
5. `security_reviewer`: HKLM scope, elevation/result-file trust, path validation, no vendor-exe execution, no key
   material in responses/logs (`agile/SECURITY-06.md`).
6. `ux_accessibility`: Settings cards, modal reuse, focus/contrast/layout, error and unsupported states
   (`agile/UX-05.md`).
7. `release_engineer`: clean v0.5.0 artifact from the updated allowlist, build id + SHA-256, archive audit
   (`agile/RELEASE-05.md`).
8. `client`: independent acceptance on the exact build → `agile/CLIENT-VERDICT-07.md`; blockers/major findings go back
   to the owning implementer with a regression test and a full rerun (max 2 rework loops, then escalate to Mathijs).
9. Mathijs handoff with evidence and the remaining manual Windows checks.
