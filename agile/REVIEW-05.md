# Sprint 4 head developer review — Fresh Start

**Reviewer:** `head_developer` · **Date:** 2026-12-24
**Scope:** S4-01…S4-04 candidate in the working tree (`app.py`, `tscmod/fresh.py`, `tscmod/config.py`, `tscmod/server.py`, `tscmod/store.py`, `web/*`, `tests/test_fresh.py`, `tests/test_fresh_qa.py`, `tests/gui-smoke.cjs`, `.bat` launchers, README).
**No production code edited by this review.** This file is the only repository write.

## Verification run

- `python3 -m compileall -q tscmod app.py` — passed
- `node --check web/app.js` — passed
- `python3 -m unittest discover -s tests` — **105 tests, OK** (74 before `tests/test_fresh_qa.py` landed; 105 with it)
- `NODE_PATH=/home/node/.openclaw/workspace/apps/dashboard/node_modules node tests/gui-smoke.cjs` — passed (10 tabs; `linkedom` is not installed in the repo or `/app/node_modules` on this host)
- Windows/manual checks (both `.bat` files, browser render/focus, real RailWorks tree) remain **unverified**.

## Verdict

No Critical or High findings. One **Medium** frontend robustness finding should be fixed before release (it can issue two resets); the Low findings are safe to schedule or document. With the Medium fixed and the Security/UX gates completed, the Head Developer gate is satisfied.

## Ranked findings

### 1. Medium — Reset submit can be re-enabled while a reset request is in flight → duplicate reset

**Where:** `web/app.js:114`, `web/app.js:116`, `web/app.js:119-137`, `web/app.js:21`

**Why:** `run()` disables `#fresh-submit` while `submitFreshReset` is pending, but the input listener unconditionally sets
`$('fresh-submit').disabled = $('fresh-confirm').value !== 'FRESH'`. If the user edits the confirm field while the
first POST is still pending and brings it back to exactly `FRESH`, the button becomes enabled again and Enter/click can
submit a second reset. The server serialises both via `operation_lock` and accepts both (no one-shot guard).

**Consequence:** the first reset archives the old data and creates a fresh DB; the second reset then archives that new
DB and creates another fresh DB. Settings/keys carried over by the first reset end up only in the second archive, and
the user sees two archives/toasts. Data is recoverable from the archive, so this is not data loss, but it is a wrong
outcome for a destructive-looking action.

**Reproduction (code path / DOM):** focus the modal, type `FRESH`, click Submit; while the fetch is pending (slow disk
or a delayed mock), select-all and type `FRESH` again (or delete/retype one character) → `#fresh-submit.disabled`
flips to `false`; click it/Enter → `resetCalls.length === 2`. A delayed-fetch mock in `tests/gui-smoke.cjs` would
demonstrate this deterministically.

**Fix:** track a `freshResetPending` flag inside the modal/closures; in the input and Enter handlers never enable the
submit while pending; in `submitFreshReset` set pending true/false and set `submit.disabled` from pending + confirm
state after completion (do not rely on `run()`'s unconditional `finally { button.disabled = false }`, or stop wrapping
this one with `run`). Add a gui-smoke case with a deferred reset promise asserting only one call.

### 2. Low — Scan worker publishes `state="done"` before closing its SQLite store

**Where:** `tscmod/server.py:211-228` (done/error at 218/224, `store.close()` at 228); reset guard at `tscmod/server.py:566-568`

**Why:** the reset guard only checks `job["state"] == "running"`. The worker sets `state="done"` (or `"error"`) before
`finally: store.close()`. A reset arriving in that window passes the guard while the worker's connection is still
open. On Windows this is the SQLite-lock scenario the sprint risk list calls out: the DB move can fail and return a
500 with rollback (safe, but a surprise retry); on POSIX the move succeeds while the worker still holds the old inode
(harmless since it performs no further writes).

**Reproduction:** patch `native_scanner.scan_routes` to return normally and delay/block `Store.close`; poll
`/api/scanner/jobs/<id>` until `state=="done"` and POST `/api/fresh/reset` before close completes.

**Fix:** close the worker store before publishing the terminal state (e.g. close in an inner `finally` before
`set_job(state="done"/"error")`, or set a `finishing` state that the reset guard also treats as busy). Keep the
existing outer `finally` idempotent.

### 3. Low — Stale SQLite `-journal` file is not archived

**Where:** `tscmod/fresh.py:83-89`

**Why:** `_archive_sources` deliberately includes `modmanager.db-wal` and `modmanager.db-shm` but not
`modmanager.db-journal`. `Store` uses the default rollback journal. A crash/power loss can leave a hot
`modmanager.db-journal`; reset moves the old DB but leaves that journal beside the *new* DB, and the next SQLite open
may roll old pages into the fresh database (corruption / old data reappearing).

**Reproduction:** create `modmanager.db-journal` (or copy one from a crashed DB) next to `modmanager.db`, call
`fresh.reset`, then open the new DB and inspect. No existing test covers it.

**Fix:** add `db_path.parent / (db_path.name + "-journal")` to `_archive_sources` before `db_path` (and a unit test
asserting it is moved). Since WAL/SHM are already handled, this simply completes the set.

### 4. Low — Failure after the move leaves no active DB; next request auto-creates a blank DB

**Where:** `tscmod/fresh.py:130-132` → `fresh.py:132-156` (no `try` around `Store(db_path)` / carry-over)

**Why:** the spec requires no half-migrated active DB. Archiving and rollback are sound, but once `_move_into_archive`
succeeds, `Store(db_path)` and the carry-over writes are not guarded. If creating the new DB (disk full, permissions)
or a carry-over write fails, the old DB is safe in `archive-*` but the active path is missing; the 500 is reported,
then the very next request's `Store()` constructor creates a blank DB at that path silently (no `fresh_start`, no
settings/keys, no indication that carry-over failed).

**Reproduction:** patch `tscmod.fresh.Store` (or `new_store.set_setting`) to raise after the move; POST reset → 500;
GET `/api/state` → 200 from an auto-created blank DB.

**Fix:** wrap the new-store creation + carry-over in `try/except`; on failure try to restore the archive items to
their original locations (best effort, reporting any restore error) or at minimum leave a marker/error surfaced on
`/api/state`. If restore succeeds, return the error with the original DB intact.

### 5. Low — `/api/fresh/reset` success response omits `"ok": true`

**Where:** `tscmod/server.py:569-571`, `tscmod/fresh.py:158-163`; tests enshrine it at `tests/test_fresh.py:337-341`, `tests/test_fresh_qa.py:608-610`

**Why:** every other JSON endpoint returns `ok: true`; this one returns only the four payload keys. The current
frontend tolerates it (`if (!r.ok || d.ok === false)`), so there is no live break, but any new client using
`if (!d.ok)` will treat a successful reset as a failure. It is also the only endpoint whose success shape differs.

**Fix:** return `{"ok": True, **fresh.reset(...)}` from the handler and update the two exact-key assertions; or
document the shape as intentional in the API section. No frontend change needed.

### 6. Low — Checklist ticks "First package installed" for a cancelled EXE installer run

**Where:** `tscmod/fresh.py:29-32`; `tscmod/installer.py:905-921`, `956-962`

**Why:** `first_package_installed` accepts `status in ("installed", "partial")`. Run-and-capture EXE installs create
their mod row as `source_type="exe-run", status="partial"` *before* the vendor installer runs; if the user cancels or
the installer changes no files, the row stays `partial` with zero captured files, so the checklist still says the
first package was installed. (QA's synthetic `partial` expectations at `tests/test_fresh_qa.py:1052-1055` codify
partial-as-done generally, so changing this needs a PO decision and coordinated test update.)

**Fix:** count a `partial` mod only when it has at least one installed/captured file row (e.g. query
`mod_files` for `state in ("installed","captured_changed")`), or require `status == "installed"` for
`source_type == "exe-run"`; keep the existing `installed` case.

### 7. Info — Fresh-mode pill says "active (--fresh)" after any reset

**Where:** `web/app.js:75`

**Why:** reset sets `fresh_start=1` too, and no separate launch-flag is persisted, so a standard launch followed by a
reset displays "Fresh Start mode: active (--fresh)" although the app was not launched with `--fresh`. The GUI smoke
test asserts this string after reset (`tests/gui-smoke.cjs`), so the wording is effectively the intended signal for
"fresh-start state". Consider "Fresh Start mode: active" or persisting a `launched_with_fresh` marker if the
distinction matters.

### 8. Low (docs) — README does not name the exact full-suite command

**Where:** `README.md` Fresh Start section (diff lines ~38-72); S4-04 requires the exact command.

**Why:** the section documents behavior and the Windows-unverified caveat, but no `python3 -m unittest discover -s
tests` / `node tests/gui-smoke.cjs` command or note that gui-smoke needs `linkedom` (not vendored here). The README
should name the exact command as required by S4-04.

## Sound / verified

- **`--fresh` semantics:** `fresh_data_dir` names `TscModManager-Fresh-YYYYMMDD-HHMMSS` in UTC with `-2`, `-3` collision
  suffixes; `--data` is used only as the parent, never the target; `--data` alone is unchanged; creation failure
  prints to stderr and exits nonzero before `serve`; bootstrap writes `fresh_start=1` and closes the DB; banner prints
  data dir + DB path. `.bat` forwarding (`%*`) and Fresh launcher `--fresh %*` preserve the `py`/`python` fallback and
  error pause.
- **Reset validation:** strict `confirm == "FRESH"` (case/whitespace/type rejected) and strict `bool` flags via
  `type(...) is bool`; malformed JSON/Content-Type/non-object handled by the existing JSON reader; Host,
  `X-TSC-Local`, Origin and `Sec-Fetch-Site` boundary applies through `_with_store`.
- **Scan-job guard:** running job → 409 with clear message and no side effects; terminal jobs do not block; new scan
  starts and reset are serialised by `operation_lock` (the worker-close ordering in finding 2 is the only gap).
- **Archive move/rollback:** moves staging, backups, trash, `-wal`, `-shm`, DB last into a unique
  `archive-YYYYMMDD-HHMMSS` dir under the data dir; absent items skipped; rollback restores moved items in reverse on
  a mid-way failure and the active DB remains; existing `archive-*` directories are never touched; archive names are
  timestamp-only (no user-controlled path components); symlinks are moved as links, not followed.
- **DB/store lifecycle:** request store is closed before any move; a new store is created at the original path;
  `_run_with_store`'s secondary `store.close()` is an idempotent double close in sqlite3.
- **Settings/keys carry-over:** all stored settings except `fresh_start` carried when requested; `fresh_start=1`
  always written; keys re-added with label/value/section/note; no key values in API response, activity log, or error
  text (tests assert this); `stored_settings()` excludes defaults, which is equivalent since defaults apply again.
- **Checklist:** a live computation (no cached storage) with stable ids/order, labels, boolean `done`, and allowlisted
  targets (`settings`, `scanner`, `mods`, `install`) consumed by the tab; `railworks_root_valid`, `baseline_scan_done`,
  `library_root_configured`, `no_legacy_adopted_mods` behave as specified; `folder-manual` adopted mods are excluded
  from installed count and flagged as legacy while active.
- **API boundary:** `/api/state` exposes boolean `fresh_start` and array `checklist`; version `0.4.0` in
  `tscmod/__init__.py` and `APP_VERSION`, `/api/health` reports it.
- **Frontend contract:** Fresh Start nav/tab exists; checklist renders from `/api/state` with `esc()` on every server
  value and allowlisted `data-id`; mode/optional/not-a-gate/not-uninstall copy present; reset modal is a labelled
  `role=dialog`/`aria-modal`, focus returns to opener, Tab is trapped across focusable controls, Escape/Cancel close
  without an API call, typed `FRESH` gates submit (case-sensitive, whitespace rejected), checkboxes default off, 400/409
  errors render inside the modal, success updates `freshResult`, archive path and refresh; focus-visible outlines
  added; checklist rows wrap.
- **Regressions:** full suite 105 green including prior sprint regression/QA suites; `node --check` and compileall
  clean; gui-smoke covers the new tab, checklist transitions, gating, payload and error path.

## Unverified / gates still needed

- Windows `.bat` runs, real `%LOCALAPPDATA%` path, native browser focus/contrast/width, and a real RailWorks tree
  untouched check remain unverified on this host.
- Security review (`agile/SECURITY-NN.md`) and UX/accessibility review are still required independent gates.
- Recommended before release: fix finding 1 (Medium) with a regression in `tests/gui-smoke.cjs`; 2–4 are Low and can
  be fixed in the same rework loop if cheap.
