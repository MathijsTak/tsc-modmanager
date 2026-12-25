# Sprint 5 head developer recheck — launcher, encoding, registry, version 0.5.0

**Reviewer:** `head_developer` · **Date:** 2026-12-25
**Scope:** Sprint 5 candidate in the working tree (`tscmod/registry.py`, `tscmod/server.py`,
`tscmod/containers.py`, `tscmod/__init__.py`, `web/app.js`, `web/index.html`, `tools/make_release.py`,
`tests/test_encoding.py`, `tests/test_registry.py`, `tests/test_sprint5_qa.py`, `tests/gui-smoke.cjs`,
`tests/test_fresh_qa.py`, `README.md`, `TSC-ModManager.bat`).
**No production code edited by this recheck.** This file is the only repository write.

## Verification run (current working tree)

- `python3 -m compileall -q tscmod app.py` — passed
- `node --check web/app.js` — passed
- `node --check tests/gui-smoke.cjs` — passed
- `python3 agents/validate_team.py` — valid (13 roles)
- `python3 -m unittest discover -s tests -p 'test_*.py'` — **224 tests, OK** (217.8 s)
- `NODE_PATH=/home/node/.openclaw/workspace/apps/dashboard/node_modules node tests/gui-smoke.cjs` — passed
  (DOM/API smoke: Manager data card, unchanged reset flow, registry card/status/register/errors/escaping,
  focus return, post-reset refresh; not a browser render check)
- `git diff --check` — clean; no `.exe`, `.dll`, `.db` or `inspect/` in the diff
- `tools/make_release.py` import check: `VERSION == "0.5.0"`, `INCLUDE` has exactly
  `["TSC-ModManager.bat"]` as its `.bat` entries, every entry exists, `tscmod/registry.py` and
  `tests/test_sprint5_qa.py` are included

**Note on the allowlist test:** `SECURITY-06.md` recorded a failure in
`test_sprint5_qa.LauncherContractTests.test_release_allowlist_drops_the_fresh_bat` because
`make_release.INCLUDE` still listed the deleted Fresh launcher. That is fixed in the current tree
(`INCLUDE` no longer names it) and the test passes; `tests/test_fresh_qa.py::LauncherScriptQATests`
was also rewritten and passes. No race with a concurrent edit was observed: the suite was green at
09:3x UTC on the tree as read. If QA lands further test edits after this run, rerun the full suite.

## Recheck of the reported findings

| Ref | Finding | Fix to verify | Result |
|---|---|---|---|
| **H1** | Elevated helper launched with `-m` + inherited cwd/`PYTHONPATH` (shadow `tscmod` runs elevated) | Absolute helper script, `-I`, fixed `lpDirectory` | **PASS** |
| **H2** | Elevation result file trusted without binding (forged/stale `{ok:true}`, symlink, oversize) | Nonce + regular-file/size/symlink checks + both views + path binding | **PASS** |
| **M1** | Store held across the UAC wait; reset not guarded against an in-flight registration | Store closed before elevation; `registry_in_flight` 409 guard | **PASS** |
| **M2** | `status()` collapsed a Windows read failure into `supported:false`, no readable flag | `readable`/`status_error` fields and separate UI state | **PASS** |
| **M3** | Frontend focus-return regression (Fresh Start tab lost focus) | Opener element passed explicitly; focus restored | **PASS** |
| **M4** | Registry card stale after a Settings reset that does not keep settings | Reload registry after reset/save; smoke asserts cleared state | **PASS** |
| **M5** | Misleading registry labels (unset “Differs”, read failure “Not supported”, `exe_exists` source) | “Not set in registry”, “Status could not be read”, relabelled EXE row | **PASS** |
| — | Release allowlist still contained the deleted Fresh `.bat` | Removed; single-`.bat` allowlist | **PASS** |
| — | Version strings still 0.4.0 | `__init__`, `APP_VERSION`, `make_release.VERSION` all 0.5.0 | **PASS** |

### H1 — helper launch hardening — PASS

- `tscmod/registry.py:406-428`: `_helper_script()` returns `Path(__file__).resolve()`;
  `_app_root()` is its parent's parent; `_shell_execute()` passes `sys.executable` and
  `str(_app_root())` as `ShellExecuteW`'s `lpDirectory`; `_shell_params()` is
  `-I "<absolute script>" --request "<temp>/request.json" --result "<temp>/result.json"`.
  No `-m`, no shell, no user path in the command line (root travels only in the request JSON).
- `-I` also implies `-E`/`-s` (no `PYTHONPATH`, no cwd/script dir on `sys.path`), and the helper
  imports stdlib only, so it runs standalone. The script directory is a Windows installation path
  and cannot contain `"`, so the quoted argument cannot be broken by path characters.
- Tests: `tests/test_registry.py::HelperLaunchTests` asserts the absolute script path, `-I`, no
  `-m`, and runs a real `python -I <script> --help` from a cwd containing a shadow `tscmod` and
  `PYTHONPATH` pointing at it, asserting the shadow is not imported; `test_shell_execute_uses_fixed_app_root_directory`
  asserts the exact `ShellExecuteW` argument tuple. `tests/test_sprint5_qa.py` repeats the param/
  nonce assertions.
- This also closes the security reviewer's Medium M1; the security gate's "release BLOCK" items
  (allowlist, green suite, gui-smoke run) are all satisfied by the current tree.

### H2 — result-file trust — PASS

- `tscmod/registry.py:529-566` generates `nonce = uuid.uuid4().hex`, writes it in the request, and
  passes `expected_install`, `expected_exe`, `nonce` to `_wait_for_result`/`_read_result_file`.
- `_read_result_file` (442-490): `lstat` rejects symlink/non-regular and caps at 8 KiB; the open
  read is also capped; JSON must be an object; `ok` must be literally `True`; both views must be
  present with `ok is True`; both returned paths must `_same_path` the requested normalized paths;
  the nonce must match. Any failure returns `ok:false` with a specific message and never a
  success claim.
- The child echoes the request nonce (`_run_child`, 652-672) and writes the result atomically
  (`mkstemp` + `os.replace`), so a partially-written file cannot be read.
- Tests: forged `{ok:true}` (missing views / one view / one view failed / non-dict views), missing
  nonce, wrong folder, malformed, oversized, symlinked result — all rejected with the expected
  message (`tests/test_registry.py::ElevationTests`).

### M1 — no Store across UAC; reset guard — PASS

- `tscmod/server.py:344-408` `_handle_registry_register` validates the request body, takes the
  non-blocking `registry_lock` (409 if taken), sets `registry_in_flight`, calls
  `registry.register(...)` **without opening any `Store`**, and only after it returns opens a
  short-lived `Store(self.server.db_path)` to log `registry.register` (path only) and closes it.
  The flag is cleared and the lock released in `finally` on every path (success, 400, 501, 500).
- `tscmod/server.py:657-659`: the reset handler rejects with 409
  "A registry update is waiting for Windows…" while `registry_in_flight` is true, inside the
  serialized reset handler; a normal reset succeeds afterwards.
- Tests: `test_register_does_not_hold_a_store_open_during_the_uac_wait` patches `Store` with a
  tracker and asserts the active count is 0 inside the register call and after the request;
  `test_reset_is_409_while_registration_is_in_flight` performs a real reset POST from inside the
  patched register and asserts 409 + release; `test_failed_register_returns_error_without_key_values`
  asserts the flag is cleared on failure; `test_concurrent_register_is_409`.
- The register endpoint also bypasses `_with_store`, so the global `operation_lock` is not held
  during the UAC wait and other views stay responsive. (See residual L1 for the reverse-order
  race.)

### M2 — status `supported` / `readable` — PASS

- `tscmod/registry.py:283-340` `status()` always returns `supported`, `platform`, `readable`,
  `status_error`, `error` (plus the spec fields) and never raises. Non-Windows:
  `supported:false` + reason. Windows read failure: `supported:true, readable:false,
  status_error==error`, empty views, `needs_elevation:true`. Success: `readable:true`.
- `registry.register` does not depend on `status`/`read_values`: a failed read is treated as
  "no matching values" and the register path (validate → elevation) still runs.
- `GET /api/registry/status` returns `{ok:true, **status}` with HTTP 200 on both platforms; unknown
  query roots are read-only and cannot raise.
- Tests: `StatusTests.test_read_failure_keeps_support_and_registration_possible`,
  `test_status_reports_matching_view_and_elevation_need`; QA asserts the exact Linux payload keys
  and that no key material appears. Frontend `registryReadState` maps `supported/readable` to
  `ok` / `unreadable` / `unsupported`, and the smoke test covers both the new shape and the legacy
  `supported:false + platform:win32` shape.

### M3 — frontend focus — PASS

- `web/app.js:501` now calls `openFreshReset($('fresh-reset-btn'))` (element, not the click event);
  `web/app.js:521` passes the Settings button; `openFreshReset` (117-120) falls back to the Fresh
  button unless the argument has a `focus` function; `closeModal` restores `modalReturnFocus`.
- Smoke asserts focus returns to the Fresh Start button after Escape and after submit, and to the
  Settings button after Escape and after a successful Settings reset.

### M4 — refresh after reset/save — PASS

- `web/app.js:164`: after a successful reset, on the Settings tab it calls `settings()` and
  `await loadRegistry()`; `save()` also reloads registry status (line 327). `tab('settings')`
  loads registry status on open (line 72).
- Smoke asserts that after a reset with Keep settings off the card moves to "No saved RailWorks
  folder", Matches "No saved RailWorks folder", button disabled, and the reason banner shows —
  no stale "Matches saved root"; it also asserts `/api/state` is not refetched merely by opening
  Settings.

### M5 — labels / state mapping — PASS

- `web/app.js:399-404`: `Not supported here` only for `unsupported`; `Status could not be read`
  for `unreadable` (button stays enabled with a valid saved root); `Not set in registry` when no
  `Install_Path`; `No saved RailWorks folder` when no saved root.
- `web/app.js:417` + `web/index.html:312`: the EXE-exists row is labelled
  "RailWorks.exe at registry Install_Path" (the source of the value is unchanged).
- View pills map missing key → "not present", access denied → "access denied", other read errors
  → "unreadable", success → "readable" (`registryViewsHtml`, 335-351).
- Elevation copy no longer says "No elevation required to read": `Values already correct — no UAC
  prompt needed` / `Registering will ask for a UAC prompt` / `Save a RailWorks folder first`.
- The settings cards use `aria-labelledby`, the register button `aria-describedby`, results are
  `role=status` / `role=alert`, and all server strings go through `textContent`/`esc()`.
- Smoke asserts each of these states, the escaped `<img>`/`<b>` payloads, and that the card's
  view/status labels match the server outcome.

### Release allowlist and version — PASS

- `tools/make_release.py:8-9`: `VERSION = "0.5.0"`; `INCLUDE` drops
  `TSC-ModManager-Fresh.bat` and keeps `TSC-ModManager.bat`; no allowlist entry is missing on disk.
- `tscmod/__init__.py` and `tscmod/server.py:19` both `0.5.0`; `/api/health` and
  `config.resolved.app_version` are asserted as `0.5.0` (Python and QA tests). No stale `0.4.0`
  references remain outside historical `agile/` files.
- `TSC-ModManager-Fresh.bat` is deleted (staged); no live reference remains in README, web,
  tools or the `.bat` (the only grep hits are test assertions that it is absent, plus historical
  `agile/` records). README documents `TSC-ModManager.bat --fresh`, the Settings reset, the
  registry card, the encoding fix, and the exact test/smoke/syntax commands.

## Residual findings (none High or Medium)

### L1 — Register can start while a reset is already running (guard is one-directional)
**Where:** `tscmod/server.py:344` (register takes only `registry_lock`), `:657` (reset checks
`registry_in_flight`). If a reset has already entered `operation_lock` and passed the flag check,
a concurrent register request proceeds; when its post-write logging store opens, the reset may be
between archiving the DB and `os.replace`. Worst case on Windows is a sharing violation on the
DB replace (500, old data still in the archive, error names the archive path) or the log row
landing in the fresh DB. Narrow, both actions user-initiated, archive-first, no data loss.
**Fix (optional):** set a `reset_in_progress` flag while holding `operation_lock` and reject
register with 409, or acquire `operation_lock` non-blocking just for the claim/close phase.

### L2 — Blocking UAC wait is outside the timeout (carried from SECURITY-06 L4)
`_shell_execute` is synchronous; the 120 s timeout starts in `_wait_for_result`. If
`ShellExecuteW("runas", ...)` blocks on the consent UI, the HTTP thread and `registry_lock` stay
held (other requests get 409). After a timeout, an orphaned elevated child may still complete the
write later; the message correctly says "No registry change was confirmed", but a subsequent
click can stack another prompt. Low; documenting or bounding the call would close it.

### L3 — `lstat` → `open` TOCTOU on the result file (residual part of SECURITY-06 L3)
`_read_result_file` validates with `lstat` then opens by path. A same-user process able to write
the temp dir could still swap the file between calls. Same-user trust boundary; the nonce, both-
views, and path-binding checks already close the false-success case absent write access.

### L4 — Windows temp dir `0700` is not a DACL (SECURITY-06 L2)
`os.chmod(temp_dir, 0o700)` does not restrict other users via Windows ACLs; `%TEMP%` inherits the
per-user ACL, and a same-user process can read the request/result regardless. The threat model
note in `SECURITY-06.md` stands: the app tree itself is user-writable, so the elevation helper is
not a boundary against same-user malware.

### Info — small cleanups
- `tscmod/server.py:315-325`: `_with_store(serialize=False)` is now unused (register bypasses
  `_with_store`); harmless dead parameter.
- `_handle_registry_register` returns `Internal error: {exc}` on unexpected exceptions (local
  app only; no secrets in the tested paths).

## Unverified / outside this host

- Real Windows run: `TSC-ModManager.bat` and `--fresh`, both registry views after an approved
  UAC prompt (`reg query ... /reg:32` and `/reg:64`), cancel/failure behaviour, a real
  `RailWorks.exe` tree left byte-for-byte untouched, and a real non-English 7-Zip console error.
- Real browser rendering: narrow-width layout, native `:focus-visible` ring, screen-reader
  announcement of the status/alert regions.
- Release build (`tools/make_release.py` actual zip, build id, SHA-256) belongs to the release
  gate; the allowlist contents were checked by import only.

## Verdict

**Head Developer gate: PASS.** All High and Medium findings from the review are fixed and covered
by tests; the full Python suite (224) and the GUI smoke test are green, the allowlist drops the
removed launcher, and version strings are 0.5.0. Residual items are Low/Info or manual-Windows
checks already listed in the sprint plan.
