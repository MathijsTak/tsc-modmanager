# Sprint 5 — Security recheck — registry elevation fixes

**Role:** `security_reviewer`
**Sprint/build:** Sprint 5 (v0.5.0), uncommitted working tree — no build id or release zip yet.
**Date:** 2026-12-25
**Scope reviewed (recheck of `agile/SECURITY-06.md`):** `tscmod/registry.py`,
`tscmod/server.py` (`/api/registry/status`, `/api/registry/register`,
`_handle_registry_register`, `/api/fresh/reset`), `web/app.js`,
`web/index.html`, `tests/test_registry.py`, `tests/test_sprint5_qa.py`,
`tests/test_encoding.py`, `tools/make_release.py`, `README.md`.
**Write scope:** `agile/SECURITY-07.md` only. `SECURITY-06.md` and all production
code/tests left unmodified.

**Verdict:** **PASS on the security scope — no Critical or High finding.** All five
requested fixes are present and verifiable in code and tests: the elevated helper is
an absolute script launched with `-I` and a fixed `lpDirectory` (no `-m`); the result
file is bound by a per-request nonce, both-views confirmation and path matching; no
`Store` is held across the UAC wait and reset answers `409` while a registration is
in flight; symlink/junction roots and linked `RailWorks.exe` are rejected; and a
failed registry status read is reported instead of raising. The full Python suite is
now green (224 tests). **Five Low findings and four Info observations remain** (one
Low is a newly observed reset/register ordering window); none is a gate blocker under
the "no open Critical/High" rule. Release gate: **security PASS**; the remaining
release conditions are non-security (run the GUI smoke test with `linkedom`, and the
manual Windows checklist).

**Reviewed revision:** uncommitted working tree at 2026-12-25 09:36 UTC. Because
`tscmod/registry.py` and the Sprint 5 tests are still untracked, record these hashes
with the sprint evidence:

| File | SHA-256 (first 16) |
|---|---|
| `tscmod/registry.py` | `64c2dce18a978d80` |
| `tscmod/server.py` | `5ed0344fe8fd930e` |
| `tscmod/containers.py` | `252c20d11c6edea7` |
| `web/app.js` | `738ab6b2dfc91cbd` |
| `tests/test_registry.py` | `d06e1537b2bc4865` |
| `tests/test_sprint5_qa.py` | `5869c7d580f764fa` |
| `tools/make_release.py` | `35f0e2dd1eb753ff` |

**Threat-model note (unchanged from SECURITY-06):** the app is a user-writable
Python tree distributed as a zip. A process running as the same user can modify
`tscmod/registry.py` or `app.py` and obtain elevation when the user approves UAC.
The helper hardening below closes the *shadow-module/working-directory* path; it is
not a boundary against same-user malware that can rewrite the app or read `%TEMP%`.
A real elevation boundary needs an admin-only install directory plus code
signing/verification (out of scope for Sprint 5).

---

## Commands run

| Command | Result |
|---|---|
| `python3 -m unittest tests.test_registry -v` | **Ran 52 tests in 14.710s — OK** (was 40; 12 new tests cover every fix) |
| `python3 -m unittest tests.test_sprint5_qa -v` | **Ran 38 tests in 6.096s — OK** |
| `python3 -m unittest tests.test_encoding -v` | **Ran 14 tests in 0.120s — OK** |
| `python3 -m unittest discover -s tests -p 'test_*.py'` | **Ran 224 tests in 205.680s — OK** (release allowlist failure from SECURITY-06 is fixed; the printed tracebacks are expected synthetic-error tests) |
| `python3 -m compileall -q tscmod app.py` | **OK** |
| `node --check web/app.js` | **OK** |
| `node tests/gui-smoke.cjs` | **Not run — `linkedom` is not installed here** (`Cannot find module 'linkedom'`). Same environment limitation as SECURITY-06; no product failure established. |
| Ad-hoc hijack probe from a temp cwd containing `tscmod/registry.py`, with `PYTHONPATH` pointing at it | `python3 -I <abs>/tscmod/registry.py --help` → exit 0, correct CLI help, shadow module **not** imported; the old `python3 -m tscmod.registry --help` form **did** import the shadow module (`HIJACKED`). The probe is sensitive and the fix is effective. |
| Ad-hoc `_exe_present` probes (NUL, 5000-char path, `\\?\` device path) | Returned `False`; no exception escaped. |

**Static checks:** only `tscmod/registry.py` calls `CreateKeyEx`/`SetValueEx`, and only
for `SUBKEY`/`INSTALL_VALUE`/`EXE_VALUE`; no `DeleteKey`/`DeleteValue`; no
`subprocess`, `shell=True`, `os.system`, `eval` or `exec` in `registry.py`; no vendor
`.exe`/`.dll` in the tree or in `tools/make_release.py`'s allowlist (`INCLUDE` now
lists `app.py`, `TSC-ModManager.bat`, `README.md`, `TEAM.md`, `agents/*`,
`tscmod/*.py`, `web/*`); no `.exe` in any `dist/*.zip`; `dist/` has no 0.5.0 archive
yet, so the eventual 0.5.0 zip still needs the release owner's archive audit.

**Working-tree note:** the tree was being edited concurrently by other Sprint 5
roles; the hashes above are the exact files exercised by the commands in this
report. Re-run the suite on the final integration tree before tagging.

---

## Fix-by-fix verification

### F1 — Absolute helper script with `-I` and fixed `lpDirectory` — PASS (closes M1)
- `_helper_script()` returns `Path(__file__).resolve()`; `_app_root()` is its
  parent-parent (the application root) (`registry.py:406-413`).
- `_shell_params()` is exactly `-I "<absolute script>" --request "<req>" --result
  "<res>"` — no `-m`, no module name, no user text beyond the two temp-file paths
  (`registry.py:425-428`).
- `_shell_execute()` calls `ShellExecuteW(None, "runas", sys.executable, params,
  str(_app_root()), 1)`; `lpDirectory` is fixed to the app root, not inherited cwd
  (`registry.py:416-422`).
- `-I` (isolated mode, Python 3.11+ per README) ignores `PYTHON*` and does not put
  the cwd or script directory on `sys.path`; the helper imports only the standard
  library, so it runs standalone. The probe above confirms both directions.
- Tests: `HelperLaunchTests.test_params_use_isolated_absolute_script_and_never_dash_m`,
  `test_shadow_tscmod_in_cwd_is_not_imported`,
  `test_shell_execute_uses_fixed_app_root_directory`, and QA
  `test_success_uses_a_private_temp_dir_and_a_fixed_module` (asserts `-I`, absolute
  script, no `-m`, fixed params).

### F2 — Result nonce + views/path validation — PASS (narrows L3)
- `register_with_elevation` generates `nonce = uuid4().hex`, writes
  `{"root": install_path, "nonce": nonce}` into the private temp dir
  (`registry.py:529-540`); the child echoes the nonce in its result payload, even on
  failure (`registry.py:652-672, 697-698`).
- `_read_result_file` rejects a symlink, a non-regular file, an oversized file and
  malformed JSON; then requires `ok is True`, both views present with
  `ok is True` (`_views_confirmed`), `install_path`/`exe_path` equal to the
  requested values (case/trailing-separator insensitive), and the exact request
  nonce (`registry.py:431-491`).
- On any mismatch the parent reports failure and never claims success. Tests:
  `test_forged_ok_true_is_rejected` (four forged shapes),
  `test_result_without_the_request_nonce_is_rejected`,
  `test_result_for_another_folder_is_rejected`,
  `test_malformed_result_is_rejected`, `test_oversized_result_is_rejected`,
  `test_symlinked_result_is_rejected`, plus QA nonce assertions.
- Residual: the nonce is stored in `request.json` inside the same temp dir, so a
  same-user process that can read `%TEMP%` can echo it; the nonce is a
  correctness/staleness binding, not a same-user authenticity boundary (see L-2/L-3).

### F3 — No `Store` across the UAC wait; reset `409` — PASS with L-5 caveat
- `POST /api/registry/register` is routed to `_handle_registry_register` before the
  generic `_with_store` path; it never opens the request-scoped store before
  `registry.register` (`server.py:344-409, 510-512`). A fresh `Store` is opened only
  to write the activity row after the result, and logging failure does not change the
  reported outcome (`server.py:385-394`).
- The handler uses its own `registry_lock.acquire(blocking=False)`, answers `409`
  when held, sets `registry_in_flight` for the duration, and releases both in
  `finally` (`server.py:364-372, 407-408, 698-699`). It deliberately bypasses
  `operation_lock` so a UAC wait cannot freeze other views (`server.py:315-326`).
- `/api/fresh/reset` returns `409` when `registry_in_flight` is true, before any
  archive/DB work (`server.py:657-660`).
- Tests: `test_register_does_not_hold_a_store_open_during_the_uac_wait` (tracks open
  `Store` instances during the call: zero), `test_reset_is_409_while_registration_is_in_flight`
  (in-flight reset gets 409, flag/lock released, a later reset succeeds).
- Residual L-5: the reset check is a one-time snapshot and registration bypasses
  `operation_lock`, so a registration started *during* an already-running reset is
  not excluded (see L-5).

### F4 — Symlink / reparse-point validation — PASS for the reported case (L-1 residual)
- `_is_link()` checks `lstat` for `S_ISLNK`, `st_file_attributes &
  FILE_ATTRIBUTE_REPARSE_POINT` (junction) and, on 3.12+, `Path.is_junction()`
  (`registry.py:110-127`).
- `validate_root()` rejects a link/reparse-point root and a linked
  `RailWorks.exe` before existence/directory/file checks (`registry.py:139-168`).
- Tests: `test_symlinked_root_is_rejected` (also asserts no launcher call and no
  write), `test_linked_exe_is_rejected`. Windows junction behaviour is covered by the
  code path and the manual checklist, not executed here.
- Residual L-1: only the final path component is inspected; ancestor junctions and
  UNC/device paths are still accepted.

### F5 — Status read failure — PASS
- `status()` wraps `read_values()` in `try/except Exception`; on failure it returns
  `supported:true, readable:false, status_error, error, needs_elevation:true` and
  empty `views`/paths, so the Settings card can say "status could not be read" and
  still allow registration for a valid saved root (`registry.py:322-377`).
- Test `StatusTests.test_read_failure_keeps_support_and_registration_possible` asserts
  the shape, `status_error == error`, `views == {}`, `needs_elevation`, and that
  `register(..., elevate=False)` still works.
- UI: `registryReadState()` maps `supported:true, readable:false` (or a Windows
  `supported:false` legacy error) to "unreadable"; the card shows a warning banner,
  keeps "Register" enabled for a valid saved root, and the elevation line reads
  "Unknown — registry status could not be read" (`web/app.js:374-384, 431-443`).
  All injected text goes through `esc()`/`banner()`/`textContent`.

### Regression checks on the unchanged guarantees
- Write scope is still exactly `HKLM\SOFTWARE\Railsimulator.com\RailWorks` in both
  views, two `REG_SZ` values; no delete, no Steam key, partial results reported as
  `partial`/`failed`, never `ok` (`registry.py:244-294`; tests unchanged and green).
- Validation still precedes elevation; the elevated child re-validates after reading
  the request (`registry.py:525, 676-678`).
- Local-origin boundary (`Host`, `X-TSC-Local: 1`, exact/absent `Origin`,
  `Sec-Fetch-Site`) still guards both registry endpoints; 400/409/501 mapping and
  path-only activity logging are unchanged; no key material is read or returned.
- No vendor executable is shipped or run; the only elevated launch remains
  `sys.executable` with the helper script.

---

## Remaining findings

### L-1 — [Low] Ancestor junction and UNC/device paths still pass validation
**Where:** `tscmod/registry.py:110-168`.
**Why:** `_is_link` examines only the selected path and `RailWorks.exe`. A path that
reaches the game folder through a junction/symlink in an ancestor component, or a
UNC/`\\?\` path, is accepted. A UNC validation stat can also block the serialized
registry request (no timeout covers `validate_root`).
**Impact:** a misleading registry value, or a stalled request/thread on a slow SMB
path; no file is written by validation and the child revalidates.
**Fix:** reject any reparse point in the resolved component chain (walk ancestors),
optionally require an absolute local fixed-drive path (reject `\\`/`\\?\`), and keep
`RailWorks.exe` a regular non-link file (already done).

### L-2 — [Low] Windows temp dir "0700" is not a DACL; nonce lives beside the request
**Where:** `tscmod/registry.py:529-540` (`os.chmod(temp_dir, 0o700)`; `%TEMP%`
inherited DACL).
**Why:** on Windows `os.chmod` does not set an ACL. A same-user process can read
`request.json` (including the nonce) and result paths, or pre-create `result.json`.
**Impact:** a forged `{ok:true}` result with the correct nonce/paths yields a false
"updated" message while no registry write occurred; default per-user `%TEMP%` ACLs
normally block *other* users. Same-user code can modify the app anyway, so this is a
reporting-integrity issue, not a privilege boundary.
**Fix (hardening):** create the working directory with an explicit user-only DACL
(or pass request/result over a restricted handle/pipe), and document that the temp
mode is not the real boundary on Windows.

### L-3 — [Low] `lstat`→`open` result-file race remains
**Where:** `tscmod/registry.py:441-491`.
**Why:** the file is inspected with `lstat` and then opened by path; a swap between
the two calls is not detected. Content checks (nonce, both views, path match) still
apply to whatever is read.
**Impact:** same-user substitution with a matching nonce can produce a false success
message (no write); no privilege or write-scope change.
**Fix:** open once with no-follow semantics (`O_NOFOLLOW`; on Windows
`FILE_FLAG_OPEN_REPARSE_POINT`), `fstat` the descriptor for regular-file/size, and
read from that descriptor.

### L-4 — [Low] Timeout does not bound the UAC consent call; temp dir is removed while a late child may run
**Where:** `tscmod/registry.py:416-422, 493-513, 572-575`.
**Why:** `ShellExecuteW("runas", ...)` runs synchronously; the 120 s timeout starts
only in `_wait_for_result`. If the prompt is left open, the request thread and
`registry_lock` are held and other registrations get `409`. On timeout the parent
removes the temp dir, but a child that starts/finishes later may still write the
registry values after the parent says "No registry change was confirmed."
**Impact:** availability/slot-holding and a possible false-negative report; no write
without approval.
**Fix:** run `_shell_execute` in a bounded worker and report a timeout while
releasing the lock; keep the temp dir until the child exits or document the
Windows consent-timeout dependency and the late-write caveat.

### L-5 — [Low] Reset vs register ordering window (new)
**Where:** `tscmod/server.py:364-372, 649-666`.
**Why:** `/api/fresh/reset` checks `registry_in_flight` once, then performs an
extended archive/DB swap while holding only `operation_lock`; registration bypasses
`operation_lock`, so a registration that starts after the check can run concurrently
with the reset. Its post-result activity log can then land in the fresh DB (or race
the Windows `os.replace`, making the reset fail after archiving).
**Impact:** audit/log inconsistency or a reset failure in a two-tab race; both
actions are user-initiated and the registry write itself remains the intended one.
**Fix:** have the reset handler acquire `registry_lock` non-blocking (return `409`
if held) and hold it across the `registry_in_flight` check and `fresh.reset`, or set a
reset-in-progress flag that the register handler checks under `registry_lock`.

### I-1 — [Info] Rejected registration attempts are still not logged
`400`/`409`/`501` return before any `store.log`; only post-validation success/failure
is recorded (`server.py:344-409`). If the activity view is an audit trail, log the
attempt and outcome (path only) on those branches.

### I-2 — [Info] Console fallback ordering still produces CJK mojibake for Cyrillic/OEM output
`containers.py` is unchanged from SECURITY-06; `gbk` precedes `cp866`/`cp1251`, so
some Russian lines render as CJK and `cp437` is effectively unreachable. ASCII tokens
survive; not a security issue.

### I-3 — [Info] Non-Windows invalid root still returns 400 before the platform 501
`validate_root` runs before `_is_windows`; the README now documents this ordering
explicitly. Keep the AC wording aligned if `501` must win.

### I-4 — [Info] Wording: "private temp directory" and nonce scope
The module docstring and `register_with_elevation` docstring call the temp dir
private and say a shadow `tscmod` cannot hijack the elevated process — both accurate
for the cwd/`PYTHONPATH` path and POSIX modes, but on Windows the directory is not
ACL-private (L-2) and the nonce is not secret from same-user readers. Consider a
one-line clarification so the code does not read as a stronger boundary than it is.

---

## Gate recommendation

- **Security scope: PASS.** No Critical/High finding. All five requested fixes are
  implemented and covered by tests; the previously reported Medium (M1) is closed.
- **Release gate: PASS on security; remaining conditions are non-security.**
  - Full Python suite green at the reviewed hashes: **224 tests, OK**.
  - `tools/make_release.py` no longer lists the deleted Fresh launcher; the
    allowlist contains no `.exe`/`.dll`. The 0.5.0 zip has not been built yet, so the
    release owner still owes the archive audit and SHA-256 manifest.
  - `tests/gui-smoke.cjs` still could not run here (`linkedom` missing); the
    frontend/QA owners must run it with the dependency installed before tagging.
  - Real Windows registry writes, UAC prompts, junction handling and DACL behaviour
    remain in the Sprint 5 manual Windows checklist; this review is code- and
    test-based on Linux.
- **Optional before v0.5.0:** close L-5 (small, lock-based) and L-1's UNC/ancestor
  handling; L-2/L-3/L-4 can be documented as accepted residual risk for a
  user-writable zip distribution.

**No production code, tests, or earlier review files were modified by this review.**
