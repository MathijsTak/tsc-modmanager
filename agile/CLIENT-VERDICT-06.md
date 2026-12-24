# Sprint 4 client acceptance — Fresh Start v0.4.0

**Verdict: satisfied** for Sprint 4 (Fresh Start mode) as a disposable-folder pilot. No blockers, no major regressions, and all Sprint 4 acceptance criteria that can be checked on this host are met in the packaged build. The Medium rework item from `agile/REVIEW-05.md` (double-submit while a reset is pending) is fixed and covered by a deferred-fetch regression in the GUI smoke. Remaining items are Low/Info observations and the Windows/browser checks listed below.

**Reviewed build:** `dist/TSC-ModManager-0.4.0.zip`
- Build id: `79f7b7c21c6b4df4`
- Archive SHA-256: `783ca0781bc59e165596567a81cbba05376a6d182b355b100975c15af32355e5` (recomputed and matched)
- Size/count: 226,936 bytes; **56 zip entries** = 55 allowlisted files declared in the embedded `RELEASE.json` plus `RELEASE.json` itself. All 55 declared SHA-256 values match the extracted bytes; every allowlisted file in the working tree matches the archive byte-for-byte. `dist/MANIFEST.sha256` (55 entries) matches too.
- Archive hygiene: single `tsc-modmanager/` top level; no `__pycache__`/`.pyc`, `inspect/`, `dist/`, databases/sidecars, `.exe`/`.dll`, path traversal, backslashes or symlinks. Version is `0.4.0` in `tscmod/__init__.py` and `tscmod/server.py`; team manifest validation passes.
- Working tree note: the Sprint 4 candidate is still uncommitted, so the build id pins the allowlisted content rather than a Git commit. `agile/RELEASE-04.md` (written after the build) and this verdict are not inside the zip; the review/security/UX reports for Sprint 4 are.

## Verification performed (from the extracted archive)

- `python3 -m unittest discover -s tests -p 'test_*.py'` → **Ran 119 tests in 82.286s — OK** (exit 0; includes the expected synthetic-failure tracebacks). `tests/test_fresh.py` has 22 tests and `tests/test_fresh_qa.py` has 40; the rest are prior-sprint regression suites.
- `NODE_PATH=/home/node/.openclaw/workspace/apps/dashboard/node_modules node tests/gui-smoke.cjs` → **passed** ("all ten tabs … Fresh Start tab/checklist, confirm gating, reset payload/response and modal error handling. Not a browser rendering test.").
- `node --check web/app.js`, `node --check tests/gui-smoke.cjs`, `python3 -m compileall -q tscmod app.py`, `python3 agents/validate_team.py` → all passed.
- `--fresh` CLI runs with a temporary `XDG_DATA_HOME`/`--data` parent (disposable folders only):
  - `app.py --fresh --no-browser` created `…/TscModManager-Fresh-20261224-191000/modmanager.db` with `fresh_start=1` and zero mods.
  - `app.py --fresh --data <parent>` created a timestamped child directory under `<parent>` (never using `<parent>` itself as the target) and printed the banner with `Data dir:` and `Database:` lines.
  - `app.py --data <dir>` alone used that exact directory and left `fresh_start` unset — unchanged behavior.
  - `--fresh --data <file>/sub` printed `Could not create the Fresh Start data directory: …` to stderr and exited 1 without binding a port.
- Launchers (contents inspected and asserted by QA): `TSC-ModManager-Fresh.bat` passes `--fresh %*`; `TSC-ModManager.bat` now forwards `%*`; both keep the `where py` / `python` fallback and the `if errorlevel 1 pause` error pause.
- Independent reset probe with synthetic temp data (dummy key, no real data or game tree): DB + `staging/` + `backups/` + `trash/` moved (not deleted) into `data/archive-YYYYMMDD-HHMMSS/`; active directory left with only the new `modmanager.db` and the archive; archived files retained their contents; a sentinel file in a synthetic RailWorks tree was byte-identical after reset and the game tree had no new entries; the dummy key value did not appear in the JSON response; `keep_settings=True, keep_keys=True` carried settings (except `fresh_start`, still `1`) and the key; `keep_*=False` carried neither; archive collision produced `archive-YYYYMMDD-HHMMSS-2`; a legacy `archive-…` folder was untouched.
- Checklist API (live computation): five items in stable order with targets `settings`, `scanner`, `settings`, `mods`, `install`; on an empty fresh database `no_legacy_adopted_mods` is done and the other four are pending; with a valid root, saved library root and a stored scan the matching flags flip, and `first_package_installed` ignores adopted/manual mods and a cancelled `exe-run` row with zero captured files.
- UI code and smoke: Fresh Start tab in navigation; copy says adoption tools are optional, the checklist is "a guide, not a gate", and reset "does not uninstall or delete game files"; modal requires exact, case-sensitive `FRESH` (lowercase / trailing space rejected), Keep settings/Keep keys default off, Cancel/Escape/backdrop close without an API call when idle, submit locks and Cancel/close/escape/backdrop are refused while a reset request is held, retyping `FRESH` while pending does not re-enable submit or issue a second POST, 409 stays in the modal with an inline `role="alert"` error and restored controls, success closes, refreshes the checklist, and names the archive folder; the mode pill distinguishes `--fresh` launch from reset-created fresh data. All server values in the new paths use `esc()`; checklist targets are allowlisted.

## Sprint 4 acceptance criteria status

| Area | Status | Evidence |
|---|---|---|
| S4-01 `--fresh` timestamped dir, empty DB, banner, collision, `--data` as parent, unchanged `--data`, nonzero failure, launchers | Met | CLI runs above; `tests/test_fresh.py` 01 tests; `tests/test_fresh_qa.py` naming/collision/process/bat tests |
| S4-02 reset validation (400, strict bools, boundary), 409 while scan runs, archive-not-delete, absent dirs skipped, keep settings/keys, no key leaks, fresh DB `fresh_start=1`, no game-tree writes, checklist API | Met | Independent probe; `test_validation_rejects_bad_confirm_and_non_bool_flags`, `test_running_scan_job_returns_409_and_finished_job_does_not_block`, `test_archive_contains_db_and_payloads_preserves_old_archives`, `test_keep_settings_and_keys_matrix_without_key_leaks`, `test_overlap_refusal_for_ancestor_equal_and_descendant_railworks_roots`, `test_temp_db_build_failure_keeps_old_data_active_and_cleans_temp`, `test_replace_failure_reports_archive_with_old_db_preserved` |
| S4-03 Fresh Start tab, 5 checklist items and working targets, optional/guide/not-uninstall copy, typed `FRESH` modal, keep options, double-submit and cancel/escape guards, errors, refresh, `--fresh` note, keyboard/focus/escape, escaping | Met | `web/index.html`, `web/app.js`, `web/style.css`; passing GUI smoke including deferred-reset lock; `agile/UX-04.md` |
| S4-04 README Fresh Start section + exact test commands, unit + QA tests, version 0.4.0, review report | Met | `README.md`; 22 + 40 new tests; full suite 119 OK; `REVIEW-05.md`; version strings and `/api/health` test |
| Rework from `REVIEW-05.md` | Met (with observations) | Medium double-submit fixed; Low 2, 3, 4, 6, 7, 8 addressed in code/docs; Low 5 (`ok` field) remains a documented non-blocking inconsistency |

## Non-blocking observations

1. **`POST /api/fresh/reset` success body has no `"ok": true`.** It returns only `archive_path`, `database_path`, `kept_settings`, `kept_keys` (tests assert that exact set). The shipped frontend uses HTTP status and `d.ok === false`, so nothing breaks, but it is the only JSON endpoint with this shape; a future client checking `if (!d.ok)` would misread success. Worth normalizing when the API is next touched.
2. **Overlap refusal is conditional on a saved RailWorks root.** With no `railworks_root` stored, a manager data directory that overlaps the game tree is not refused (`agile/SECURITY-05.md` F9), while the README sentence reads unconditionally. No game file is moved or modified either way, and the guard works once a root is saved/detected; qualify the README or extend the check to detected/default roots later.
3. **A failure before any move can leave an empty `archive-<timestamp>/` directory** (`SECURITY-05.md` F8). The prior DB and settings remain active and intact; this is cosmetic/support noise.
4. **While a reset is pending, the `FRESH` field and keep checkboxes remain editable** (`agile/UX-04.md` F1). The payload is captured synchronously and submit stays locked, so no double action is possible; disabling them during the request would be clearer.
5. **Adoption tools remain visible and usable** — the sprint explicitly scoped removal/hiding out. Fresh Start communicates that they are optional and the checklist starts with "No legacy adopted mods" satisfied on a clean database.
6. **Bat line endings are LF**, as they were at HEAD before this sprint; no regression, but include both launchers in the Windows pass.
7. **Not commit-pinned:** the archive matches the uncommitted working tree; commit the candidate (including `tools/make_release.py`) before release/tagging if a commit-pinned artifact is required.

## Remaining Windows / manual checks (not verified on this host)

1. Run `TSC-ModManager.bat`, `TSC-ModManager.bat --fresh`, and `TSC-ModManager-Fresh.bat` on Windows; confirm `py`/`python` fallback, `%*` forwarding, error pause, and the `%LOCALAPPDATA%\TscModManager-Fresh-YYYYMMDD-HHMMSS` directory plus startup banner.
2. Confirm SQLite/file-handle behavior around reset on Windows: archive move, `os.replace` swap, and a scan finishing immediately before/while reset is requested (409 expected while running; no half-migrated active DB).
3. Real browser at the supported narrow width: Fresh Start tab layout, reset modal focus trap/return, native `:focus-visible` ring, `aria-busy`/error announcement in a screen reader, and whether the confirm field/checkboxes staying editable during a pending reset is confusing.
4. Verify against a real (or synthetic Windows) RailWorks tree that reset leaves game files untouched and archives land outside the game tree, including the overlap-refusal case with a saved root.
5. Confirm `%LOCALAPPDATA%` file/directory permissions as intended (0700/0600 behavior is POSIX-only), and that the archive-retention/plaintext-key warning is understood by the operator (archives are never auto-deleted).
6. Exercise the keep-settings/keep-keys options with a real saved RailWorks root and library list, and confirm the Fresh Start checklist ticks through a real baseline scan and first package install.

**Scope reminder:** this acceptance used the extracted Linux build, headless tests, synthetic temp folders, a synthetic RailWorks tree and dummy keys. No native Windows run, real browser, real executable/installer, or personal key/RailWorks data was used. No production code was edited; only this file was written.
