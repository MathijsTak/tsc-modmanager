# Sprint 4 rework — Security verification — Fresh Start reset, archive, checklist

**Role:** `security_reviewer`
**Sprint/build:** Sprint 4 rework (v0.4.0), **uncommitted working tree** — no build id or SHA-256 yet; release gate not reached.
**Date:** 2026-12-24
**Scope reviewed:** `tscmod/fresh.py`, `tscmod/config.py` (`data_dir`, `fresh_data_dir`), `tscmod/store.py` (`Store.__init__` file mode), `tscmod/server.py` (scan-job worker, reset handler, `_with_store`/`_run_with_store`), `app.py` (`--fresh`/`--data`), `TSC-ModManager*.bat`, `web/app.js` reset response rendering, `README.md` Fresh Start section, `tests/test_fresh.py`, `tests/test_fresh_qa.py`.
**Verification target:** the seven items from `agile/SECURITY-04.md` — F1 temp-DB-before-archive + atomic replace, F2 data-dir/RailWorks overlap refusal, F3 0700/0600 permissions, F4 `-journal` archive, F5 worker closes `Store` before terminal job state, F6 `db_path.parent` as authoritative dir, plus no key leakage.
**Write scope:** `agile/SECURITY-05.md` only. No production code edited.

**Verdict:** **PASS — no Critical or High findings; all six SECURITY-04 findings are fixed in code, with two residual Low issues (neither gate-blocking).** F1 is now failure-safe in both pre-move failure directions and reports the archive path on a failed activation; F2 refuses overlapping paths inside `fresh.reset`; F3 creates private directories and files; F4 archives the rollback journal; F5 closes the worker's `Store` before marking the job terminal; F6 derives the archive/staging/backups/trash location from `store.path`; no key values appeared in any response, activity line, error text, or traceback checked. Residuals: an empty `archive-*` directory is left when the replacement DB fails to build (F8), and the overlap guard is skipped when no `railworks_root` has been saved (F9).

---

## Commands run

| Command | Result |
|---|---|
| `python3 -m unittest tests.test_fresh -v` | **Ran 22 tests in 27.901s — OK** |
| `python3 -m unittest tests.test_fresh_qa` | **Ran 31 tests in 50.299s — OK** |
| `python3 -m unittest discover -s tests -p "test_*.py"` | **Ran 110 tests in 85.825s — OK** (expected synthetic-failure tracebacks in output) |
| Ad-hoc A: patch `tscmod.fresh.os.replace` to raise after archive move; reset with `keep_settings=True, keep_keys=True` | Error `Could not activate the fresh database (synthetic replace failure); old data is preserved in .../data/archive-...`; old DB **in archive**; active `modmanager.db` absent; `modmanager.db.new` present with 1 key row; error/response/archive path contain **no** key value (`leaks key in error: False`); next `Store(db)` silently creates empty DB with `fresh_start=0` (expected per fix note) |
| Ad-hoc carry-over failure: subclass `Store` raising in `set_setting("fresh_start")` on the temp DB | Old `modmanager.db` intact (`max_retries=7`, 1 key); `modmanager.db.new*` removed; only an empty `archive-*` directory left in the data dir |
| Ad-hoc F2: reset with `railworks_root` set to (a) parent of data dir, (b) equal to data dir, (c) child of data dir | `ValueError` → HTTP 400 (`test_overlapping_railworks_root_is_refused_without_changes` passes); no archive, staging/DB/keys unchanged |
| Ad-hoc F2 edge: same tree but **no `railworks_root` saved** (`get_setting("railworks_root","")` → `""`) | Reset **allowed**; archive created under `RailWorks/manager-data/archive-…`; only paths inside the (misconfigured) data dir touched (see F9) |
| Ad-hoc F6: `TSCMM_DATA` = `other/`, server/reset `db_path` = `real/modmanager.db` | Archive created in `real/`, `real/staging` archived, `other/` untouched (empty) |
| Ad-hoc F3 under `umask 0o022` (sandbox; see note): `fresh_data_dir`, `data_dir`, archive dir, active DB, archived DB | `fresh_data_dir` 0o700; archive dir 0o700; new DB / archive DB no group/other bits; `Store` calls `os.chmod(path, 0o600)` (store.py:132); `config.data_dir()` chmods 0o700 (config.py:44) |
| Ad-hoc symlinked data dir resolving into `railworks_root` | Refused with the overlap `ValueError` (`_paths_overlap` resolves both sides) |
| Ad-hoc key leak: reset with `keep_keys=True` | Key absent from JSON response; new DB has 1 key; activity detail `kept_keys=True (1 key entries)` — count only, no value |
| `grep -n "rmtree\\|unlink(\\|os.remove\\|os.rmdir" tscmod/fresh.py tscmod/server.py` | Only `fresh.py:156` (`_remove_db_files` on the `*.new` temp path); no deletion of original/archived data |
| `grep -n "threading.Thread" tscmod/*.py` | Only the scan worker (`server.py:237`); no other background DB writer |

**Sandbox note on modes:** this container's filesystem normalises modes (observed: `chmod 0600` → `0o700`, umask 0o022 file → `0o770`). Exact owner bits are therefore not verifiable here. What *is* verified: the code paths call `os.chmod(..., 0o700)` on `config.data_dir()`, `fresh_data_dir`, and `create_archive_dir` and `os.chmod(..., 0o600)` on every `Store` DB file, and `test_archive_dir_0700_and_new_db_0600` asserts `mode & 0o077 == 0`. On a normal POSIX host these produce 0700/0600.

---

## SECURITY-04 findings — status

### F1 — [Medium] Post-archive swap failure — **FIXED**
**Where now:** `tscmod/fresh.py:163-237`.
The replacement DB is created at `db_path.parent / (db_path.name + ".new")` (`186-189`), settings/keys/`fresh_start=1` are written and the store closed (`189-213`) **before** anything is archived; on any exception in that block the temp DB and its sidecars are removed and the old active DB is untouched (`214-216`). Only then `_move_into_archive(...)` runs (`219-222`); a mid-move failure rolls back and removes the temp DB. Finally `os.replace(tmp_db, db_path)` (`225`) swaps atomically. If activation fails, the error names the archive path and leaves `modmanager.db.new` for recovery (`226-229`).
**Verified:** Ad-hoc A (post-archive failure: archive named, old DB preserved, no key leak), carry-over failure (old DB intact, temp removed), and existing `test_temp_db_build_failure_leaves_old_db_active` / `test_partial_archive_failure_rolls_back_and_keeps_active_db`. Matches the recommended fix including the step-3 error contract.

### F2 — [Low] Data-dir / RailWorks overlap — **FIXED for a saved root; residual F9**
**Where now:** `tscmod/fresh.py:172-180` (`_paths_overlap` at `146-149`, resolved paths; checked before `store.close()` and before any move). Returns `ValueError` → `_run_with_store` maps to HTTP 400 (`server.py:325-326`). Regression test: `test_overlapping_railworks_root_is_refused_without_changes` covers parent/equal/child roots and asserts no archive, intact settings/keys and untouched game tree. Symlinked data dir is caught by `resolve()`.
**Residual:** check is conditional on a saved `railworks_root` (`173`), and `app.py --fresh` still does not pre-check `--data` against the game tree. See F9.

### F3 — [Low] 0700/0600 permissions — **FIXED**
**Where now:** `tscmod/fresh.py:86-92` (`_create_private_dir`: `mkdir()` then `chmod(0o700)` on POSIX), used by `create_archive_dir` (`95-108`); `tscmod/config.py:41-44` (`data_dir` → `chmod 0o700`), `config.py:82-87` (`fresh_data_dir` → `chmod 0o700`); `tscmod/store.py:130-134` (`chmod 0o600` on the DB file, applied to both the active DB and the temp `.new` DB). Archived DB keeps the 0600 mode it had when the live store opened it (the store is opened/chmod'd before archiving); the archive directory itself is 0700. Test `test_archive_dir_0700_and_new_db_0600`; README lines 69-73 now state archives hold plaintext keys. Note: a custom `db_path` whose parent does not exist is created by `Store.__init__` via `mkdir` without chmod (`store.py:126-127`); the default `config.data_dir()` path is covered.

### F4 — [Low] Rollback journal not archived — **FIXED**
**Where now:** `tscmod/fresh.py:111-118` — `_archive_sources` appends `db_path.parent / (db_path.name + "-journal")` before `-wal`/`-shm`/DB. Test `test_stale_journal_is_archived_with_db` (a hot `-journal` written at close is moved into the archive and absent from the active dir) plus `test_archive_sources_include_journal_wal_and_shm`.

### F5 — [Low, Windows-specific] Worker marks job terminal before closing Store — **FIXED**
**Where now:** `tscmod/server.py:212-235`. Success path: `finally: store.close(); store = None` (`220-222`) runs before `set_job(state="done", ...)` (`223`). Error path closes any remaining store (`230-234`) before `set_job(state="error", ...)` (`235`). No other thread holds a `Store` (`grep` confirms one `threading.Thread`). The reset guard (`server.py:573-575`) therefore only sees a finished job after its handle is closed. Windows handle-release timing remains unverified (no Windows host).

### F6 — [Low] `config.data_dir()` vs `store.path` divergence — **FIXED**
**Where now:** `tscmod/fresh.py:171-172` derives `db_path = Path(store.path)` and `data_dir = db_path.parent`; archive creation, `_archive_sources`, staging/backups/trash, and the new DB all use those. Verified ad hoc: with `TSCMM_DATA` pointing elsewhere, the archive and `staging` came from the DB's parent and the other directory was untouched.

### Key leakage — **no leak found**
- Response fields: only `archive_path`, `database_path`, `kept_settings`, `kept_keys` (`fresh.py:231-236`); frontend renders paths with `esc()` (`web/app.js:92`).
- Activity log: `fresh.reset` detail records booleans and `(N key entries)` (`fresh.py:204-209`); verified no dummy key value in activity JSON.
- Errors: overlap `ValueError` and activation `OSError` contain paths/exception text only; verified the synthetic `os.replace` error contains no key value. `traceback.print_exc()` prints no locals.
- Temp DB: on a failed activation `modmanager.db.new` retains copied keys (verified: 1 key row), inside the private data dir, mode 0600 via `Store`; removed on the next reset (`fresh.py:187`) — see F10.

---

## Remaining findings (ranked)

### F8 — [Low] Failed reset before any move leaves an empty `archive-*` directory
**Where:** `tscmod/fresh.py:184-187` (archive dir created before the temp DB is built), and the `_move_into_archive` failure path (empty archive dir remains after rollback).
**Repro (ad-hoc):** with `Store(tmp_db)` raising, data dir afterwards contains `['archive-20261224-185539', 'modmanager.db']` — no data lost, old DB intact and usable, but an empty `archive-…` folder appears and the HTTP 500 does not mention it. The QA test suite only asserts the old DB/staging intact, not the absence of the folder.
**Fix (optional):** build the temp DB first and create the archive directory only after the temp DB is ready (immediately before `_move_into_archive`); or remove the empty directory (`rmdir`, only if empty) in the rollback path. Keep the "never delete existing archive-*" rule.

### F9 — [Low] Overlap refusal is skipped when no `railworks_root` is saved; `--fresh`/`--data` can still create a data dir inside the game tree
**Where:** `tscmod/fresh.py:173-174` (`if railworks_setting:`), `app.py:35-47`, `tscmod/config.py:41-88`.
**Repro (ad-hoc):** a DB with no stored `railworks_root` (`get_setting("railworks_root", "")` returns `""`, not `DEFAULTS`) whose data dir is `RailWorks/manager-data/`: `fresh.reset` proceeds and creates `RailWorks/manager-data/archive-…`. Separately, `config.fresh_data_dir(parent=<RailWorks dir>)` creates `RailWorks/TscModManager-Fresh-…` with no refusal. Only paths inside the data dir are touched (no game files moved), and the moment a root is saved the guard works (F2 tests) — so this is misconfiguration-only, low risk. README lines 66-68 state refusal unconditionally, which overstates the guarantee for an unset root.
**Fix (optional, small):** in `reset`, when no root is stored, also check `config.DEFAULT_RAILWORKS` and `config.detect_railworks(store)` candidates; at `--fresh` start, refuse when the chosen parent overlaps a detected/configured root. Or keep code as-is and qualify the README sentence ("when a RailWorks folder is saved/detected").

### F10 — [Info] A failed activation leaves `modmanager.db.new` (with copied keys) beside a missing active DB
**Where:** `tscmod/fresh.py:225-229`. Reproduced in Ad-hoc A. Old data is in the archive (named in the error), temp file is 0600 in the private data dir and is removed on the next reset, but the next plain launch creates an empty `modmanager.db` and the leftover `.new` is invisible to the user. Not a leak; a support note ("if activation failed, see the archive path and the `.new` file") could help. No fix required for the gate.

---

## Open risks / unverified checks

- **Windows live behaviour still unverified** (as in `GATE-04.md` I7/I9): file-handle timing for the `os.replace` swap and the archive move, `%LOCALAPPDATA%` ACL inheritance, `.bat` `--fresh` launch, real RailWorks tree. F5's ordering is verified in code only; a Windows run with a real scan followed immediately by reset is the remaining empirical check.
- **Two instances on one data dir** (pre-existing): a second instance on an auto-incremented port can still reset while the first holds the DB; on Windows the move would fail visibly (rollback), on Linux the first instance's writes go to the renamed archive. Unchanged from SECURITY-04; single-user assumption.
- **Permissions in this sandbox are masked** (see note above): exact 0700/0600 bits need one run on a normal POSIX host if that is a gate requirement for distribution on Linux/macOS.
- **Archive retention:** unchanged — archives hold a full copy of the old DB including plaintext keys until the user removes them; README now says so. No automatic cleanup (by design, S4).
- **Tests:** the suite is green at 110 tests including the new F1/F2/F3/F4 regression tests; there is no committed test for the post-archive `os.replace` failure path (verified ad hoc here), the empty-archive-dir case (F8), or the unset-root overlap case (F9). Recommend adding the first as a regression, the other two optional.

---

## Gate verdict

**PASS — not blocked.** All SECURITY-04 findings (F1–F6) are addressed in the current working tree, the full Python suite (110 tests) passes, and no key material was observed in responses, logs, or errors. Remaining items F8 and F9 are Low, misconfiguration/cosmetic-only, and do not affect the "reset never loses data, never touches the game tree when configured, never leaks keys" guarantees. Recommend shipping with F8/F9 accepted as known low risks, and completing the Windows verification at the release gate as already recorded.
