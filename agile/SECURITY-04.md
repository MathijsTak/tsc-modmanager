# Sprint 4 — Security & Safety Review — Fresh Start reset, archive, checklist

**Role:** `security_reviewer`
**Sprint/build:** Sprint 4 (v0.4.0), **uncommitted working-tree candidate** — no build id or SHA-256 yet (release gate not reached). Evidence collected against the tree listed in `agile/GATE-04.md` §4.
**Date:** 2026-12-24
**Scope reviewed:** `app.py`, `tscmod/fresh.py`, `tscmod/server.py` (reset/state/scan-job/job worker/API boundary), `tscmod/config.py`, `tscmod/store.py` (`stored_settings`, `list_keys`, `add_key`, `close`), `TSC-ModManager.bat`, `TSC-ModManager-Fresh.bat`, reset/checklist handling in `web/app.js`, `tests/test_fresh.py`, `tests/gui-smoke.cjs`.
**Write scope:** `agile/SECURITY-04.md` only. No production code edited.

**Verdict/Finding summary:** **PASS for the gate — no Critical or High findings.** Reset moves (never deletes) manager data into a uniquely named `archive-<UTC stamp>` directory under the data directory; the game/RailWorks tree is untouched in the normal configuration; the reset endpoint is behind the same local boundary as the rest of the API; `keep_keys` never puts key values in the response, activity log, or error text; the scan-job guard is correctly serialized with job start. **1 Medium (robustness) and 5 Low findings** are listed below; the Medium is a post-archive swap failure that leaves the active database missing until the next open (data is preserved in the archive, no leak). Recommended before handoff, not gate-blocking.

---

## Commands run

| Command | Result |
|---|---|
| `python3 -m unittest discover -s tests -p "test_*.py"` | **Ran 105 tests in 80.938s — OK** (includes `tests/test_fresh.py`: 20 tests and the independently authored `tests/test_fresh_qa.py`: 31 tests, which landed while this review was in progress; the `synthetic archive failure` traceback in output is the expected 500 path of `test_partial_archive_failure_rolls_back_and_keeps_active_db`) |
| `python3 -m unittest tests.test_fresh_qa` | **Ran 31 tests in 26.587s — OK** |
| Ad-hoc script (temp dirs): symlinked `staging` → external dir, reset | Archive contained the **symlink**, external target file untouched (`outside intact: True`, `archive staging is symlink: True`) |
| Ad-hoc script: pre-create `archive-20260102-030405` as a **file**, call `create_archive_dir` with same timestamp | Returned `archive-20260102-030405-2`; occupied name was not overwritten |
| Ad-hoc script: `fresh_data_dir(parent=tmp/p)` and existing data dir mode | Directory mode `0o770` under this sandbox's umask (`0o007`); with a typical POSIX umask `0o022` it would be `0o755` (see F3) |
| Ad-hoc script: patch `tscmod.fresh.Store` to raise on the new DB after the archive move | Reset raised; active `modmanager.db` **absent**; archive intact with old DB; next `Store(...)` silently created an empty DB with `fresh_start=0` (see F1) |
| `app.main(["--fresh", "--data", "<path to a regular file>", "--no-browser"])` | Printed `Could not create the Fresh Start data directory: ... File exists`, returned **exit code 1**; no server started |
| Code inspection (no destructive calls in the reset path) | `grep -n "rmtree\|unlink(\|os.remove\|os.rmdir" tscmod/*.py`: no hits in `fresh.py`/`server.py`; hits only in `installer.py`/`native_scanner.py`/`updates.py` (pre-existing, unrelated) |

`tests/gui-smoke.cjs` was not re-run by this gate (UI/UX gate owns it); the reset payload/response contract was inspected in `web/app.js` only.

---

## Findings (ranked)

### F1 — [Medium] Post-archive swap is not failure-safe: a failed fresh-DB creation leaves no active database
**Where:** `tscmod/fresh.py:129-156` (`reset`), `tscmod/server.py:313-324` (`_run_with_store`).

**Failure scenario (reproduced):** archive directory is created and `_move_into_archive` succeeds (old DB, `-wal`, `-shm`, `staging`, `backups`, `trash` now in `archive-*`). Then `new_store = Store(db_path)` or one of the carry-over `set_setting`/`add_key` calls raises (disk full, permissions, antivirus lock on Windows, malformed setting). Because the move loop already returned, there is no rollback: the active `modmanager.db` does not exist, the HTTP response is a 500 with a raw OSError text, and the next `Store(db_path)` silently recreates an **empty** DB with `fresh_start=0` and no settings/keys (verified: `active db exists: False`, `fresh_start after silent reopen: 0`, old DB present only in the archive).

No data is lost (archive holds the old DB) and no key material leaks, but the app is left in exactly the "half-migrated active database" state S4-02 says to avoid, and the user sees only a generic error rather than "your data is in `archive-…`".

**Concrete fix:** build the replacement DB before moving anything, then swap atomically:
1. Create the new database at `data_dir / "modmanager.db.new"` (temp path in the same directory), apply `keep_settings`/`keep_keys`/`fresh_start=1`, close it, and verify it opens cleanly.
2. Archive the old files (`_move_into_archive`).
3. `os.replace(tmp_db, db_path)` (same filesystem; atomic; works on Windows when not open).
4. On any failure before step 3, delete the temp DB and keep/roll back the original active files. On failure at step 3, the old DB is already archived, so report the archive path in the error and leave `modmanager.db.new` in place for recovery.
Add a regression test that injects a failure in settings/key carry-over and asserts either (a) the original active DB is still present, or (b) the error response names the archive and `fresh_start` does not silently become `0`.

### F2 — [Low] No guard prevents the data directory (and therefore the archive) from overlapping the RailWorks tree
**Where:** `tscmod/fresh.py:124-130`; `app.py:33-45`; `tscmod/config.py:62-79`.

**Failure scenario:** the S4-02 AC "Reset never writes to or deletes anything under the RailWorks/game tree" holds for the normal data directory, but `--data`/`TSCMM_DATA` is free-form and `railworks_root` is user-configurable. If a user points the data directory at (or inside) the game folder, `create_archive_dir` writes `archive-*` into the game tree and `_archive_sources` would move `staging`/`backups`/`trash` folders found there. No attacker control is needed, only misconfiguration; sentinel tests only use disjoint temp trees.

**Concrete fix:** in `fresh.reset`, resolve `data_dir` and the stored `railworks_root` with `Path.resolve()`; refuse (400/409 with a clear message, before any move) when one is equal to, inside, or an ancestor of the other. Optionally apply the same check to `app.py --fresh`/`--data` against the detected/configured RailWorks root so the misconfiguration is caught at launch. Add a regression test with `data_dir` nested under a synthetic game tree asserting 409 and an untouched tree.

### F3 — [Low] New fresh data directories and archive directories rely on the process umask; archived DBs contain plaintext license keys
**Where:** `tscmod/config.py:71,77` (`fresh_data_dir` → `mkdir()`), `tscmod/fresh.py:70,73` (`create_archive_dir` → `mkdir()`), `tscmod/store.py` (SQLite file creation).

**Failure scenario:** with the common POSIX umask `0o022`, a `--fresh` data directory and every `archive-*` directory are created `0o755` (world-readable), and the SQLite DB / archived `modmanager.db` is `0o644`. The DB and every archive contain plaintext license key values (`keys.value`), and archives are retained indefinitely by design. On Windows the ACL is inherited from `%LOCALAPPDATA%` (per-user), so this is POSIX-only. Verified mode here was `0o770` only because the sandbox umask is `0o007`.

**Concrete fix:** create `fresh_data_dir` and `create_archive_dir` with mode `0o700` (`os.makedirs(..., mode=0o700)` plus `os.chmod` to defeat umask on older code paths) and `chmod 0o600` the DB and archived DB files where the platform supports it; do the same for `config.data_dir()` on first creation. README should state that `archive-*` contains a copy of the old DB and its license keys until the user removes it. (Archive deletion remains out of scope, per S4.)

### F4 — [Low] Archive does not include a SQLite rollback journal (`modmanager.db-journal`)
**Where:** `tscmod/fresh.py:83-88` (`_archive_sources` includes `-wal` and `-shm` but not `-journal`).

**Failure scenario:** the app runs in SQLite's default rollback-journal mode, so these DBs normally have a `-journal` rather than `-wal`/`-shm`. A hot/stale `modmanager.db-journal` is not moved with the DB; it is left beside the newly created `modmanager.db`. In the ordinary flow `store.close()` clears it (and opening the store would run recovery first), so this is unlikely, but in the failure case SQLite could replay old page images into the fresh DB (corruption/old-data residue) or at minimum leave an orphan journal in the active data dir. `server.py` also includes no `-journal` deletion.

**Concrete fix:** append `db_path.parent / (db_path.name + "-journal")` before the DB entry in `_archive_sources` (so it is archived and rolled back with the rest), and extend `test_archive_sources_include_wal_and_shm` accordingly.

### F5 — [Low, Windows-specific] Scan-job worker marks the job `done`/`error` before closing its SQLite connection
**Where:** `tscmod/server.py:211-228` (`worker`: `set_job(state="done", ...)` at 218 and `set_job(state="error", ...)` at 225, then `store.close()` at 228).

**Failure scenario:** the reset guard at `server.py:564-566` allows reset once no job has `state == "running"`. After a scan finishes, the job flips to `done` while the worker thread still holds its `Store` connection for a few instructions. A reset arriving in that window (or immediately after, while Windows has not released the handle) passes the guard, and the DB move can fail with a sharing violation — handled visibly with rollback, so no data loss, but a spurious 500 on Windows. This is the same open-file class already flagged as unverified in `agile/GATE-04.md` I7. On Linux the rename succeeds regardless, which is why the Linux tests cannot expose it.

**Concrete fix:** in `worker`, close the store in a `finally` **before** calling `set_job(state="done"/"error")`, or hold a per-job `threading.Event` that reset waits on after the guard; alternatively retry the DB move briefly on `PermissionError` (Windows) within `_move_into_archive`. Record a Windows check.

### F6 — [Low] `reset` derives `staging`/`backups`/`trash` from `config.data_dir()` but the DB from `store.path`
**Where:** `tscmod/fresh.py:123-130`.

**Failure scenario:** `serve(db_path=...)` accepts an explicit DB path; `reset` archives `db_path` (and its `-wal`/`-shm`) but reads `staging`/`backups`/`trash` and creates the archive under `config.data_dir()`. If those differ (custom `serve` usage, a future relocation, or an env change between launch and request), reset archives the wrong tree and can leave the active DB's sibling folders in place while reporting success. In the shipped launcher both resolve through the same `TSCMM_DATA`, so this is latent, not reachable through the documented app. Tests happen to set `TSCMM_DATA` to the same directory.

**Concrete fix:** derive `data_dir = db_path.parent` inside `reset` (and, for safety, require it to equal `config.data_dir()` or log a warning), so the archive, the DB, and the staging/backups/trash all come from one authoritative path.

### F7 — [Info] Archive growth and plaintext key retention are unbounded by design
`archive-*` accumulates full copies of the old DB (including `keys.value`). This is required by S4 ("archives are kept until the user removes them") and is stated in README lines 61-66; no automatic deletion exists. Combined with F3 this is the main residual privacy exposure. Recommend README/help explicitly say the archive contains the old database including its license keys, and that no automatic cleanup exists.

---

## Verified sound

- **Archive naming / traversal:** `create_archive_dir` (`fresh.py:67-79`) uses only the fixed prefix `archive-` plus a UTC `%Y%m%d-%H%M%S` stamp and a numeric suffix; no user-controlled component enters the name, so no traversal. Creation is `mkdir()` per candidate, which is atomic — a same-second collision, including an existing **file** named `archive-…`, gets the `-2` suffix (verified) and is never overwritten. `fresh_data_dir` (`config.py:62-79`) has the same construction for `TscModManager-Fresh-…`; 1000 attempts, then a clear `OSError`.
- **`--fresh` / `--data` handling:** `--data` is used only as the **parent** (`app.py:38-44`); the target is the generated child; `os.path.abspath` is applied; `--data` alone is unchanged when `--fresh` is absent. Parent-is-a-file returns exit 1 with a clear stderr message and no server start (verified). No reuse or overwrite of an existing directory. Extension of `.bat` `%*` forwarding is plain argument pass-through (local user input only).
- **Move-not-delete:** the reset path calls only `create_archive_dir` + `_move_into_archive` (`shutil.move`); there is no `unlink`/`rmtree`/`os.remove` in `fresh.py` or in the `server.py` reset handler. Pre-existing `archive-*` directories are not touched (`test_reset_archives_everything_creates_fresh_db_and_never_touches_game` asserts `archive-19991231-235959/keep.txt` survives). Absent `staging`/`backups`/`trash` are skipped. On a mid-move failure the moved items are moved back in reverse order and the original active DB stays in place (`test_partial_archive_failure_rolls_back_and_keeps_active_db`; only an empty `archive-*` dir remains).
- **Symlink safety:** `_move_into_archive` moves a `staging` symlink as the link itself; the external target is not traversed, copied, or deleted (verified in an ad-hoc run with a symlinked `staging` pointing at an outside directory). `_archive_sources` checks `exists() or is_symlink()` so a dangling link is moved, not skipped.
- **Sentinel game tree:** all reset tests snapshot the synthetic RailWorks tree before/after (`snapshot_tree`, including file bytes and mtime) and assert equality across: full reset with archive/keep combinations, validation failures, 409 scan-job blocks, partial archive failure, absent-folder reset. No `fresh.py` code path writes under `railworks_root` for disjoint data/game roots.
- **API boundary for reset:** `/api/fresh/reset` goes through `_with_store` (`server.py:300-308`), which requires exact `Host`, `X-TSC-Local: 1`, `Origin` absent or `http://127.0.0.1:<port>`, and rejects `Sec-Fetch-Site: cross-site`; `_read_json` requires `application/json` (415 otherwise). Together that blocks cross-site simple-request CSRF (custom header + JSON force a preflight that the origin check refuses) and DNS-rebinding (Host check). Same rules as every other API endpoint; no weaker special case for reset. The usual local-process trust model (any local program can send the header) is pre-existing. Independently confirmed by QA (`test_reset_requires_local_request_headers`: missing header, foreign origin, cross-site fetch metadata → 403 and unchanged state; `test_wrong_content_type_is_rejected_before_changes` → 415).
- **Body validation:** `confirm` must be `str` and exactly `"FRESH"`; `keep_settings`/`keep_keys` are checked with `type(x) is bool` so `0/1/"true"` are rejected; validation runs before any state change; 400 leaves archive dirs, staging, DB and keys untouched (`test_validation_rejects_bad_confirm_and_non_bool_flags`, 11 sub-cases).
- **Scan-job guard:** reset checks `state == "running"` under `jobs_lock`; `/api/scanner/run` and `/api/fresh/reset` both execute inside the server-wide `operation_lock` held by `_with_store`, so a job cannot be registered between the guard check and the move. Finished jobs do not block (`test_running_scan_job_blocks_with_409_and_finished_job_allows`). Only the small worker-ordering window in F5 remains.
- **Close-before-move:** the handler's `Store` is closed inside `reset` before any move (`fresh.py:127`); `_run_with_store`'s `finally: store.close()` is a harmless double close on sqlite3. No long-lived server connection to the DB exists.
- **`keep_keys` confidentiality:** `prior_keys` is read only when `keep_keys=True`, kept in memory, and written with parameterized `store.add_key`. The API response contains only `archive_path`, `database_path`, `kept_settings`, `kept_keys` (test asserts `DUMMY_KEY` and per-combination dummy values are absent from the JSON payload). The activity log line records `kept_keys=True (N key entries)` — a count, never a value or label. No `print`/`log_message` of request bodies in the reset path; `traceback.print_exc()` prints the exception chain only, not locals. SQLite constraint errors name columns, not values. `_settings_public` reports `key_count`, not values. Frontend `submitFreshReset` sends only the two booleans and renders booleans; the reset result renderer uses `esc()` on `archive_path`/`database_path`.
- **Checklist exposure:** `fresh.checklist` returns exactly `{id, label, done, target}` for the five fixed ids; no paths, settings, key counts or key values. `/api/state` adds `fresh_start` as a bool. Computed live each call; no caching. `no_legacy_adopted_mods` maps to `source_type == "folder-manual"` (the value written by `library.py:155`); `first_package_installed` excludes `folder-manual` and requires `installed`/`partial`.
- **Error text:** reset errors are fixed strings or the OSError message from `shutil.move`/`mkdir` (path/SQLite text); none include key material. `fresh.reset` logs the archive path intentionally (response already returns it).

---

## Open risks / unverified checks

- **Windows live behaviour unverified** (matches `GATE-04.md` I7/I9): file-lock timing for the DB move (F5), `%LOCALAPPDATA%` ACL inheritance, `.bat` `--fresh` launch, and the real RailWorks tree. My F5 mitigation is inferred from Python/sqlite handle lifetime, not observed on Windows.
- **F1/F2/F3/F4/F6 are not covered by existing tests**; the current suite is green (105 OK) without exercising them. F1 was reproduced only with a patched `tscmod.fresh.Store`; F2 was reasoned from code, not executed as a reset (no test exists for overlapping paths).
- **QA file arrived mid-review:** `tests/test_fresh_qa.py` (31 tests) appeared during this review and passes; GATE-04 still listed the QA gate as PENDING at the time I read it, so the QA gate's own report remains the owner of that verdict. QA tests do not cover any of F1–F6 (no symlink/journal/overlap/post-archive-failure case; `tests/test_fresh.py` and `test_fresh_qa.py` both only use disjoint trees).
- **Archive retention:** archives keep a full copy of the old DB and plaintext keys indefinitely; the app never deletes them. README states archives are kept until removed, but does not say the archive contains license keys (F7/F3).
- **Two app instances on the same data dir:** `--port` auto-increment allows a second instance on another port. Nothing prevents one instance resetting while the other is mid-write; the other's writes go to the archive and its open handle would make the Windows move fail (visible rollback). Existing single-user assumption, low risk, no test.
- **Build identity:** findings apply to the working tree; a clean rebuild and the release gate's SHA-256 are still required before Client acceptance.
