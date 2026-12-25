# Sprint 5 client acceptance — v0.5.0

**Verdict: satisfied** for Sprint 5 (one launcher, manager-data reset in Settings, non-UTF-8 7-Zip console decoding,
RailWorks registry registration) as a disposable-folder pilot. No blockers and no major regressions found in the
packaged build. All four pieces of user feedback are implemented and evidenced on this host; the review/security/UX
findings from `REVIEW-06.md`, `SECURITY-07.md` and `UX-05.md` are fixed and covered by tests. Remaining items are
Low/Info observations and the native-Windows/browser checks listed below.

**Reviewed build:** `dist/TSC-ModManager-0.5.0.zip`
- Build id: `450e81fe59988ac6` (recomputed from the embedded manifest: match)
- Archive SHA-256: `b0fe397c313d7de4ffdcfb74e2b30d4d772cfe5efb59121fd59a69154c19e03d` (recomputed: match)
- Size/count: 311,466 bytes; **66 zip entries** = 65 allowlisted files in `RELEASE.json` plus `RELEASE.json` itself.
  Every declared SHA-256 matches the extracted bytes (65/65, 0 mismatches).
- Archive hygiene: single `tsc-modmanager/` top level; exactly one `.bat` (`TSC-ModManager.bat`); no
  `TSC-ModManager-Fresh.bat`; no `.exe`/`.dll`, `inspect/`, `__pycache__`/`.pyc`, databases/sidecars, `dist/`, or key
  material; no vendor `RegDetectandFix`/`RW3RegFix` binary. Version is `0.5.0` in `tscmod/__init__.py`,
  `tscmod/server.py` (`APP_VERSION`, used by `/api/health`) and `tools/make_release.py`.
- Working tree note: the Sprint 5 candidate is still uncommitted, so the build id pins the allowlisted content rather
  than a Git commit. `agile/RELEASE-05.md` (written after the build) and this verdict are not inside the zip; the
  Sprint 5 plan/review/security/UX records are. Commit the candidate before tagging if a commit-pinned artifact is
  required.

## Verification performed (from the extracted archive)

- `python3 -m unittest discover -s tests -p 'test_*.py'` → **Ran 224 tests in 173.259s — OK** (exit 0; the printed
  tracebacks are the expected synthetic-failure fixtures). Baseline was 119 tests in `CLIENT-VERDICT-06.md`.
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` → **passed**: DOM/API smoke over all ten tabs, the Manager
  data card and unchanged reset flow, and the RailWorks registry card/status/register/errors/escaping. It is not a
  browser render test.
- `node --check web/app.js`, `node --check tests/gui-smoke.cjs`, `python3 -m compileall -q tscmod app.py`,
  `python3 agents/validate_team.py` → all passed (team manifest: 13 roles, VALID).
- `grep -rn "TSC-ModManager-Fresh" README.md web tools TSC-ModManager.bat tscmod app.py` → no matches. The literal
  remaining only in negative test assertions and historical `agile/` records, as documented.
- `grep -rn "text=True" tscmod/*.py` → only the explanatory comment in `containers.py`; no subprocess call decodes
  with the locale codec.

## User feedback status

| Feedback | Status | Evidence in the package |
|---|---|---|
| 1a. Single `.bat` only | Met | Tree and archive contain only `TSC-ModManager.bat` (`cd /d "%~dp0"`, `where py`, `python app.py %*`, `py -3 app.py %*`, `if errorlevel 1 pause`). `%*` appears twice, so `TSC-ModManager.bat --fresh` reaches `app.py` with no hard-coded flag. Fresh bat deleted and dropped from `tools/make_release.py`; QA and `test_fresh_qa.py` assert its absence and the one-bat allowlist; smoke/QA pass. |
| 1b. Remove manager data in Settings | Met | Settings has a **Manager data** card with **Remove manager data…** (`#settings-remove-data`) showing the data directory/database and copy that data is archived, never deleted, archives remain until the user removes them, and the RailWorks folder is untouched. Clicking calls `openFreshReset($('settings-remove-data'))` — the existing S4-03 modal; no second modal or endpoint. Typed, case-sensitive `FRESH` gating, Keep settings/Keep keys off by default, Escape/Cancel with no POST, 400/409 in the modal, unchanged `{confirm, keep_settings, keep_keys}` payload and `POST /api/fresh/reset`. Success shows the archive folder, refreshes, and reloads registry status after a Settings reset; focus returns to the opening button (smoke asserts this for both tabs). |
| 2. Windows `UnicodeDecodeError` 0xb8 | Met | `tscmod/containers.py::decode_console` implements the fixed chain `utf-8-sig → utf-8(strict) → gbk(strict) → cp866(strict) → cp1251/cp437/latin-1(replace)`, never raises for any bytes (including lone `0xb8`, empty, NUL, garbage) and preserves ASCII tokens. `_extract_7z` no longer passes `text=True`, captures bytes and decodes stdout/stderr with the helper; last non-empty line or `exit <code>` fallback, password/encrypted classification, timeout, `stdin=DEVNULL`, `CREATE_NO_WINDOW` and command-line secrecy unchanged. `tests/test_encoding.py` (14 tests) includes a cp866/cp1251 `0xb8` stub 7-Zip end-to-end test. |
| 3. `RegDetectandFix`/`RW3RegFix` behaviour | Met | `tscmod/registry.py` targets `HKLM\SOFTWARE\Railsimulator.com\RailWorks`, values `Install_Path` and `EXE_Path` as `REG_SZ` in both the 32-bit (`KEY_WOW64_32KEY`) and 64-bit views; `Install_Path` has one trailing `\`, `EXE_Path` is `<root>\RailWorks.exe`. Validation (exists, directory, contains `RailWorks.exe`, link/reparse rejection) precedes any elevation; reads tolerate missing keys/access-denied and report a view; writes never delete the key or other values and report a one-view failure as `partial`, not success. The parent does not run the vendor executable; it elevates its own absolute `tscmod/registry.py` helper with `-I` and a fixed app-root working directory via `ShellExecuteW("runas", ...)`, binds the result by nonce, both views and path, and closes the store before the UAC wait. Live UAC behaviour is a manual Windows check below. |
| 4. Version 0.5.0 | Met | `tscmod/__init__.py` `__version__`, `tscmod/server.py` `APP_VERSION` (used in `/api/health` and the server header) and `tools/make_release.py` `VERSION` are `0.5.0`; `RELEASE.json` in the zip says `0.5.0`; README and `agile/RELEASE-05.md` describe the four items. |

## Registry API and Settings card (checked against the package)

- `GET /api/registry/status` (optional `?root=`, otherwise saved root) returns `{ok:true, supported, platform, readable,
  status_error, install_path, exe_path, views, matches_saved_root, exe_exists, needs_elevation, already_correct,
  error}` with HTTP 200; on Linux it reports `supported:false` with a reason and no registry data. `/api/state` is
  unchanged and is not called just by opening Settings.
- `POST /api/registry/register` is behind the existing local-origin (`Host`, `X-TSC-Local`, `Origin`,
  `Sec-Fetch-Site`) boundary; non-Windows returns `501` for a valid root, invalid root `400`, concurrent request
  `409`. Activity logs `registry.register` with the path only — no key values or secrets. A reset while registration
  is in flight is refused with `409`.
- Settings **RailWorks registry** card shows `Install_Path`/`EXE_Path`, matches, per-view pills, source view,
  platform, elevation state and an EXE-at-registry-path row; explains the UAC prompt and target key; disables
  **Register RailWorks path (admin)** with the reason on unsupported platforms; maps read failures to “Status could
  not be read” while still allowing registration for a valid root; labels an unset registry as “Not set in registry”
  rather than “Differs”; and routes all server strings through `textContent`/`esc()` (smoke injects `<img>`/`<b>`
  payloads and asserts no elements). `501`/`400`/`409` remain on the card with role/alert styling.
- The registry module imports only stdlib, imports `winreg` lazily, and raises `RegistryUnsupported` on non-Windows;
  no `subprocess`, `shell=True`, `os.system`, `eval`/`exec`, delete or Steam-key access exists in it.

## Non-blocking observations

1. **Copy ordering on non-Latin consoles (`SECURITY-07.md` I-2):** `gbk` is tried before `cp866`/`cp1251`, so some
   Russian OEM lines can render as CJK mojibake and `cp437` is effectively unreachable. The crash fix and ASCII
   preservation (the reported failure) are unaffected; README explicitly does not claim glyph fidelity.
2. **UAC edge cases remain Low:** the blocking `ShellExecuteW("runas", ...)` call is outside the 120 s result
   timeout and can hold the register slot until the consent UI closes; a timed-out elevated child may still finish
   later; the result file is `lstat`-then-open; the Windows temp directory has no ACL-level privacy; and reset vs
   register is guarded in only one direction. None was reproduced by a failing test and none is a gate blocker; they
   are documented in `SECURITY-07.md` L-1 to L-5 and `REVIEW-06.md` L1–L4.
3. **Settings reset uses the Fresh Start dialog wording** (“Fresh Start reset”, “Fresh Start reset complete”) even
   when opened from Settings; `UX-05.md` L10 notes this. Functionally it is the same modal/endpoint as required.
4. **Narrow-width button wrapping** (`.btn { white-space: nowrap }`, `UX-05.md` L12) and the real `:focus-visible`
   ring are unverified without a browser; no layout claim is made here.
5. **UAC with a different admin account:** the elevated child writes request/result files under the invoking user’s
   `%TEMP%`; if Windows asks for a different administrator’s credentials, confirm that elevated account can read and
   write that directory. This is a manual Windows check, not an observed defect.

## Remaining Windows / manual checks (not verified on this host)

1. **Single launcher on Windows:** double-click `TSC-ModManager.bat`; confirm `py -3` is selected when present, the
   `python` fallback works, `cd /d "%~dp0"` finds the app, and `if errorlevel 1 pause` holds the window on failure.
   Run `TSC-ModManager.bat --fresh` and confirm the v0.4.0 fresh data-directory behaviour through `%*`.
2. **Real UAC + registry write:** Settings → **Register RailWorks path (admin)**, approve the prompt, then check
   `reg query "HKLM\SOFTWARE\Railsimulator.com\RailWorks" /reg:32` and `/reg:64` for `Install_Path` (trailing `\`)
   and `EXE_Path` (`<root>\RailWorks.exe`). Cancel a second prompt and confirm nothing changed and the message says
   elevation was cancelled/denied. Confirm a folder without `RailWorks.exe` is refused before any prompt, and that
   the RailWorks game folder is byte-for-byte untouched.
3. **Real non-English 7-Zip error:** on a Windows locale with a non-UTF-8 OEM code page, trigger a 7-Zip error (for
   example a corrupt `.rar` with a non-ASCII path/message) and confirm a readable error in the UI with no
   `UnicodeDecodeError` traceback. Glyph fidelity is not guaranteed; ASCII/exit context should appear.
4. **Remove manager data on a real profile:** Settings → **Remove manager data…** → type `FRESH` → confirm; verify
   `archive-YYYYMMDD-HHMMSS` under the data directory holds the DB/staging/backups/trash, the fresh DB is empty,
   settings/keys follow the checkboxes, archives remain, and the RailWorks tree is untouched. Check Escape/Cancel and
   wrong-`FRESH` behavior in a real browser.
5. **Registry card first-run states:** a machine with no key, a key pointing elsewhere, access-denied read, and a
   non-Windows host; confirm labels, disabled/enabled states and the reason text. Check the different-admin UAC
   case from observation 5.
6. **Real browser/accessibility:** narrow-width Settings cards (button overflow), native focus ring, focus return
   after modal close/reset, `role=status`/`role=alert` announcements, and the disabled-while-pending Register button.
7. **Earlier manual items unchanged:** real drag-and-drop, accented/long archive names, legacy ZIP encoding fixture,
   real route scan with `serz.exe`, and the remaining Windows checklist in README.

**Scope reminder:** this acceptance reviewed the extracted Linux build with the full headless suite, the DOM/API GUI
smoke, synthetic temp folders and dummy test values. No native Windows run, real browser, real executable/installer,
personal key, live registry access, or RailWorks game data was used. No production code or tests were edited; only
this file was written.
