# Sprint 5 — Security review — RailWorks registry registration and elevation

**Role:** `security_reviewer`
**Sprint/build:** Sprint 5 (v0.5.0), uncommitted working tree — no build id or SHA-256 yet.
**Date:** 2026-12-25
**Scope reviewed:** `agile/SPRINT-05.md`, `tscmod/registry.py`, `tscmod/server.py`
(`/api/registry/status`, `/api/registry/register`, `_with_store`), `web/app.js` and
`web/index.html` (Settings **RailWorks registry** card), `tscmod/containers.py`
(`decode_console`, `_extract_7z`), `tests/test_registry.py`, `tests/test_encoding.py`,
`tests/test_sprint5_qa.py`, `tests/gui-smoke.cjs`, `tools/make_release.py`, `README.md`.
**Write scope:** `agile/SECURITY-06.md` only. No production code edited.

**Verdict:** **PASS on the security scope — no Critical or High findings.** The registry write is confined to the two
vendor values under the fixed subkey in both 32-bit and 64-bit views; validation runs before any
elevation and is repeated in the elevated child; the helper is started with a fixed module target
and no shell; the result-file, timeout, cancel and 409 paths behave as specified; the activity log
records the path only; no vendor executable is present or run; and no key material is logged or
returned. One **Medium** hardening finding (M1: the elevated helper resolves `tscmod` from the
inherited cwd/`PYTHONPATH`), four Low findings and three Info observations remain. M1 should be
fixed before the v0.5.0 build; under the stated gate rule ("no open Critical/High") it does not
change the security verdict. If the project treats a local privilege-escalation chain as High,
close M1 first.

**Gate evidence caveat:** the full suite is **not green** at the reviewed revision: `212 tests`,
`1 failure` in `test_sprint5_qa.LauncherContractTests.test_release_allowlist_drops_the_fresh_bat`
(`tools/make_release.py` still lists the deleted `TSC-ModManager-Fresh.bat`). The independent
`registry` and `encoding` suites pass. The release-allowlist failure is a release-owner blocker,
not a security finding, but the sprint should not be called release-ready until it is fixed and
the GUI smoke test is run.

**Gate recommendation:** security approval **PASS**; release gate **BLOCK** until
`tools/make_release.py` drops the deleted Fresh launcher, the full suite is green and
`tests/gui-smoke.cjs` runs with its dependency. Neither blocker is a security defect.

**Threat-model note:** the app is a user-writable Python tree distributed as a zip. A process
running as the same user can modify `tscmod/registry.py` or `app.py` itself and obtain elevation
when the user approves UAC. The helper hardening is therefore not a boundary against same-user
malware; it prevents accidental/misdirected writes and cross-site requests. For a real elevation
boundary the app needs an admin-only install directory and code signing/verification (out of scope
for this sprint).

---

## Commands run

| Command | Result |
|---|---|
| `python3 -m unittest tests.test_registry -v` | **Ran 40 tests in 7.556s — OK** |
| `python3 -m unittest tests.test_encoding -v` | **Ran 14 tests in 0.164s — OK** |
| `python3 -m unittest discover -s tests -p 'test_*.py'` | **Ran 212 tests in 199.734s — FAILED (1 failure)**: `test_sprint5_qa.LauncherContractTests.test_release_allowlist_drops_the_fresh_bat` — `tools/make_release.py` still lists `TSC-ModManager-Fresh.bat`; expected only `TSC-ModManager.bat`. Not a security test. |
| `node --check web/app.js && node --check tests/gui-smoke.cjs` | **OK** |
| `python3 -m compileall -q tscmod app.py` | **OK** |
| `node tests/gui-smoke.cjs` | **Not run — environment lacks the `linkedom` module** (`Cannot find module 'linkedom'`); no product failure established. Frontend/release owners must run this with the dependency installed. |
| Ad-hoc module-resolution probe (temp cwd containing `tscmod/registry.py`) | `python3 -m tscmod.registry --help` ran the cwd module (`HIJACKED [...]`); `-I` could not find `tscmod` — see M1. |
| Ad-hoc symlink probe | `validate_root` accepted a symlink-to-directory (`Link -> Real`) and returned its path — see L1. |
| Ad-hoc encoding probes | `cp437`, `cp866` and `cp1251` Russian/Western samples decoded as CJK mojibake under the GBK step; ASCII tokens were preserved — see I2. |
| Static checks: `grep -rn "DeleteKey\\|DeleteValue\\|SetValueEx\\|CreateKeyEx\\|SUBKEY" tscmod` | Only `registry.py` calls `CreateKeyEx`/`SetValueEx` for `SUBKEY`; no `DeleteKey`/`DeleteValue`; tests assert foreign values remain. |
| Static checks: `grep -rn "RegDetectandFix\\|RW3RegFix"` and `find -iname` | No vendor `.exe` in the tree or release allowlist; only docstring/README references. |
| Archive audit of `dist/*.zip` (Python `zipfile`) | No `.exe`/`.dll` in any dist archive; 0.4.0 contains the old `TSC-ModManager-Fresh.bat` (historical); no vendor executable. |

**Working-tree note:** other Sprint 5 roles were editing tests during the review. The first full-suite
run showed a stale `tests/test_fresh.py` assertion (`0.4.0` vs product `0.5.0`); `tests/test_fresh.py`
was corrected while the review ran, and the rerun result is recorded above. Full-suite results should
be re-read on the final integration tree.

---

## Requirement-by-requirement verification

### Registry key/value scope — PASS
- `SUBKEY = SOFTWARE\Railsimulator.com\RailWorks`; `INSTALL_VALUE = Install_Path`;
  `EXE_VALUE = EXE_Path`; both written as `REG_SZ` (`tscmod/registry.py:29-38, 216-260`).
- `read_values` opens both views with `KEY_READ`, tolerates a missing key and `PermissionError`
  per view, requires `REG_SZ` string values, and selects a view whose `RailWorks.exe` exists;
  `status` never raises and returns `supported:false` with a reason on Linux
  (`registry.py:153-211, 294-343`). Tests cover missing key, access denied and non-string values.
- `normalize_install_path` produces an absolute path with exactly one trailing `\`; forward
  slashes, `.` and `..` are collapsed; `expected_exe_path` appends `RailWorks.exe`
  (`registry.py:74-99`; `PathTests`).
- `write_values` calls `CreateKeyEx(HKEY_LOCAL_MACHINE, SUBKEY, 0, KEY_SET_VALUE | view_flag)` and
  `SetValueEx` for exactly those two names in views `32` (`KEY_WOW64_32KEY`) and `64`
  (`KEY_WOW64_64KEY`) (`registry.py:223-247`). No `DeleteKey`, `DeleteValue`, Steam key or other
  subkey is touched. Tests `test_writes_both_views_to_the_fixed_subkey`,
  `test_never_deletes_other_values` and QA `RegistryReadWriteTests` confirm the exact subkey and
  preservation of an unrelated value.
- A view failure is isolated and reported as `partial` (never `ok`) (`registry.py:250-260`); no
  rollback is attempted, which is inherent to a two-value write and is reflected in the API/UI.

### Validation before elevation — PASS, with L1 caveat
- `register()` calls `validate_root(root)` before platform handling, `read_values()` or any
  `ShellExecuteW` (`registry.py:504-511`); `register_with_elevation()` validates again before
  creating the request (`registry.py:441`). Tests assert no launcher call and no write on invalid
  roots (`test_validation_rejections`, `test_validation_accepts_the_game_folder`).
- `validate_root` checks non-empty, exists, directory, and `RailWorks.exe` present
  (`registry.py:121-136`); `_exe_present` checks the file. The elevated child repeats validation
  after reading the request (`registry.py:580-583`), which narrows the pre-elevation TOCTOU.
- `register()` short-circuits with `already_correct:true` when both registry views already match,
  so no UAC prompt is shown; `test_register_short_circuits_when_both_views_match` asserts the
  launcher is not called and no write occurs.
- Residual L1: symlink-to-directory/junction paths are accepted; UNC/device paths are not rejected.

### ShellExecuteW target, temp dir, result file, timeout — PASS, with M1/L2/L3/L4 caveats
- `_shell_execute` calls `ShellExecuteW(None, "runas", sys.executable, params, None, 1)`; `params`
  is exactly `-m tscmod.registry --request "<request>" --result "<result>"`; no `shell=True`, no
  user path in the command line (`registry.py:366-376`). Shell error values ≤ 32 map to explicit
  messages; `5` maps to "Elevation was cancelled or denied by Windows." (`registry.py:346-364`,
  `test_cancel_code_maps_to_clear_message`, `test_other_shell_errors_are_reported`).
- `register_with_elevation` creates `tempfile.mkdtemp(prefix="tscmm-reg-")` and calls
  `os.chmod(temp_dir, 0o700)`; writes `request.json`; removes the dir in `finally`
  (`registry.py:445-487`). Test `test_success_writes_private_request_and_reads_result` asserts
  mode `0700` on this POSIX host and cleanup (Windows caveat L2).
- Result parsing (`registry.py:379-412`) rejects a symlink, a non-regular file and files larger
  than 8192 bytes, reads at most `MAX_RESULT_BYTES + 1`, parses UTF-8 JSON, requires `ok is True`,
  and normalizes `views` to a dict; never treats malformed/unreadable/oversized results as success.
  Tests cover malformed, oversized, symlinked and timeout results.
- `_wait_for_result` polls at 0.2 s until the timeout; timeout returns an explicit failure
  ("No registry change was confirmed.") (`registry.py:415-429`, `test_timeout_is_an_explicit_failure`).
  `_run_child` exits `0` on both-view success, `1` on errors and `2` on unsupported platforms
  (`registry.py:563-625`, `ChildTests`).
- Residual M1/L2/L3/L4: module resolution from cwd/`PYTHONPATH`; Windows `0700` not an ACL;
  result file not bound to the requested root and `lstat`→`open` TOCTOU; timeout does not cover a
  blocking UAC consent call.

### Single-flight — PASS
- `ModManagerServer.registry_lock = threading.Lock()` (`server.py:652`); the register handler
  uses `acquire(blocking=False)` and raises HTTP `409` if held, releasing in `finally`
  (`server.py:596-606`). `test_concurrent_register_is_409` pre-holds the lock and receives `409`.
- The endpoint deliberately bypasses the global `operation_lock` so a UAC wait does not freeze
  other views (`server.py:315-326, 626`); the registry lock serializes the elevated operation.
- Residual L4: if `ShellExecuteW` blocks while the consent UI is open, the lock is held until the
  prompt is answered; the timeout only starts once `_shell_execute` returns. This is a
  denial-of-service/slot-holding risk, not a write-scope bypass.

### Secrets, keys, paths and logging — PASS
- The registry module never reads the key store and never logs values. The handler logs
  `store.log("registry.register", root)` on success and warning on failure — path only, no key
  values (`server.py:608-610`). `test_success_payload_and_activity` asserts the activity action;
  `test_failed_register_returns_error_without_key_values` asserts `Install_Path` is not in the
  response. The elevated child writes only the result JSON and prints no registry values.
- API responses contain registry paths and per-view `ok`/`error` only; `status` read failures are
  generic (`read_values`, `write_values`, `_read_result_file`). No key material is echoed.
- UI: `registry-install-path`, `registry-exe-path`, pill/source values use `textContent`; view
  errors, result banners and activity rows go through `esc()` (`web/app.js:3, 49, 333-362`).
  No registry value is injected as raw HTML.
- Residual I1: attempts rejected before the helper (invalid root 400, unsupported 501, lock 409)
  are not written to the activity log; only post-validation success/failure is logged.

### 400 / 409 / 501 and local-origin boundary — PASS, with I3 wording caveat
- Missing/empty root and non-bool `elevate` → 400 (`server.py:590-595`); invalid root →
  `ValueError` → 400; concurrent register → 409; `RegistryUnsupported` → 501
  (`server.py:600-604`). Tests: `test_bad_arguments_are_400`,
  `test_invalid_root_is_400_before_platform_check`, `test_register_is_501_on_unsupported_platform`,
  `test_concurrent_register_is_409`.
- `_with_store` enforces exact `Host`, `X-TSC-Local: 1`, `Origin` exact or absent, and rejects
  `Sec-Fetch-Site: cross-site` (`server.py:307-326`); the register endpoint uses the same boundary.
  A cross-site browser form/fetch cannot supply the custom header without preflight, and the
  server offers no CORS/preflight; DNS rebinding fails the `Host` check.
- `/api/state` is unchanged (no registry read on every refresh); the Settings tab fetches
  `/api/registry/status` when opened (`web/app.js:72`), as specified.
- I3: on non-Windows, `validate_root` runs before the platform check, so an invalid root returns
  400 rather than 501 (the test explicitly codifies this). The AC says "non-Windows → 501";
  clarify the intended ordering or move the platform check first if 501 must win.

### No vendor executable shipped or run — PASS
- `registry.py` never spawns `RegDetectandFix.exe`/`RW3RegFix.exe`; the only elevated launch is
  `sys.executable -m tscmod.registry` (`registry.py:366-376`). No `subprocess` call in
  `registry.py`; no vendor binary in the tree (`find`/`grep`). The only `.exe` files present are
  the self-built `inspect/scanner` apphost/scanner binaries, which are outside the release
  allowlist.
- `tools/make_release.py` allowlist contains no `.exe`/`.dll` and excludes `inspect/`; archive
  audit of existing dist zips found no `.exe`/`.dll`. 0.4.0 (historical) contains the old Fresh
  launcher; 0.5.0 allowlist still lists that deleted file, which makes the release build fail
  until the owner updates it — a release integration issue, not a security issue.

### Console decoding — PASS (security), I2 readability caveat
- `decode_console` never raises for bytes; `test_encoding` covers UTF-8, cp1251/`0xb8`, GBK,
  high-byte garbage, empty, invalid sequences, NUL and a stubbed 7-Zip cp866 error. `_extract_7z`
  captures bytes (no `text=True`), decodes only for display, keeps the password/command line out
  of errors (`test_extract_7z_does_not_leak_the_password_or_command`).
- I2: the chain order is `utf-8-sig`, `utf-8`, `gbk`, `cp866`, `cp1251`, `cp437`, `latin-1`
  (`containers.py:253-260`). GBK is tried before Cyrillic/OEM single-byte code pages, so many
  cp866/cp1251 Russian lines decode as CJK mojibake; cp437 is effectively unreachable because
  cp1251 decodes nearly every byte. ASCII tokens (exit codes, `7-Zip`, `ERROR`) survive and the
  documented contract claims only ASCII preservation, so this is not a security defect. For
  readable non-Latin errors, use the Windows OEM code page (`GetOEMCP`) or the process locale,
  or reorder/choose the fallback by locale.

---

## Findings

### M1 — [Medium] Elevated helper can import a shadow `tscmod` from the inherited cwd / PYTHONPATH
**Where:** `tscmod/registry.py:366-376` (`_shell_execute` passes `None` as `lpDirectory`;
`_shell_params` uses `-m tscmod.registry`).
**Why:** with `-m`, Python prepends the current working directory to `sys.path` and honors
`PYTHONPATH`. A directory the user can write (for example a downloads folder used as the
launch cwd, or a shortcut with a different "Start in") can contain `tscmod/registry.py`; after the
user approves the manager's UAC prompt, the elevated child imports and runs it as administrator.
Ad-hoc probe from a temp cwd ran the shadow module (`HIJACKED [...]`).
**Reachability:** the documented `TSC-ModManager.bat` does `cd /d "%~dp0"`, and the README's
`py -3 app.py` instruction is "from this folder", so the normal paths are safe. The app's own
directory is user-writable in a default zip install, so same-user malware can modify the real
module anyway; this finding is the additional path when the app is placed in an admin-only
folder or launched with an unexpected cwd.
**Fix:** pass the application root as `ShellExecuteW`'s `lpDirectory` and add `-E` (ignore
`PYTHON*` environment variables) to the fixed parameters, or launch an absolute helper script
with `-I` and an explicit trusted `sys.path`; add a test that a shadow `tscmod` in cwd is not
imported. Keep all user text in the request JSON, never in the command line.

### L1 — [Low] Directory symlinks/junctions and UNC/device paths pass validation
**Where:** `tscmod/registry.py:121-136` (`candidate.is_symlink() and not candidate.is_dir()`
only rejects links that are not directories; `Path.exists`/`is_file` follow links).
**Impact:** a symlink-to-directory or Windows junction is accepted and its path is written to
the registry; a UNC/device path can cause SMB authentication or a slow/hanging validation.
Only reads occur, the elevated child revalidates, and no file is written, so impact is limited to
a misleading registry value or a network path stall. Ad-hoc probe accepted `Link -> Real`.
**Fix:** reject reparse points/junctions (`Path.is_junction()` on 3.12+ or `GetFileAttributes`
`FILE_ATTRIBUTE_REPARSE_POINT`), optionally resolve and require a local fixed-drive path, and
require `RailWorks.exe` to be a regular non-link file.

### L2 — [Low] Windows "0700" temp dir is not an ACL; request/result are same-user tamperable
**Where:** `tscmod/registry.py:445-452` (`os.chmod(temp_dir, 0o700)`; `%TEMP%` inherited DACL).
**Impact:** on Windows, `os.chmod` does not set a DACL; same-user processes can read/replace
`request.json`/`result.json` while the elevated child works. The request contains only a root
path and the child revalidates it, so the write primitive is limited to the two registry values;
default per-user `%TEMP%` ACLs normally block other users. A same-user process could also pre-create a
forged `{ok:true}` result and make the parent report success without a write.
**Fix (hardening):** create the working directory under `%LOCALAPPDATA%` with an explicit
user-only DACL, or pass the request/result over a restricted pipe/handle instead of files; at
minimum document that the app-directory integrity, not the temp mode, is the real boundary.

### L3 — [Low] Result file is not bound to the requested root; `lstat`→`open` race
**Where:** `tscmod/registry.py:379-412` and `432-483`.
**Impact:** `register_with_elevation` accepts any result with `ok:true` and fills missing paths
from the request (`registry.py:477-482`); it does not verify returned `install_path`/`exe_path`
match the validated root, nor that a `views` entry corresponds to a real successful write. A
same-user attacker who can write the temp dir could substitute a `{ok:true}` file, producing a
false success message (no registry change). `lstat` then `open` also leaves a symlink-swap window.
**Fix:** after reading, verify `install_path`/`exe_path` equal `normalize_install_path(root)` /
`expected_exe_path(root)`; use `fstat` on the opened descriptor to confirm regular file and size,
or open with no-follow/reparse-point protection; optionally re-read both views before reporting
success.

### L4 — [Low] Timeout does not cover a blocking UAC prompt; the single-flight slot can be held
**Where:** `tscmod/registry.py:463-476` (`_shell_execute` is synchronous; timeout starts in
`_wait_for_result`); `server.py:596-606`.
**Impact:** if `ShellExecuteW("runas", ...)` blocks while the consent UI is unanswered, the
`120 s` timeout is not running, the HTTP request thread and `registry_lock` remain occupied, and
other register requests receive 409 until the prompt is dismissed. No write occurs without
approval; this is availability/slot-holding, not a scope bypass. (Windows may apply its own
consent timeout; that is not guaranteed by this code.)
**Fix:** run `_shell_execute` in a bounded worker with an explicit wait and report a timeout while
releasing the lock, or document the dependency on Windows' consent timeout; ensure the temp
directory is not removed while the child may still write.

### I1 — [Info] Rejected registration attempts are not logged
**Where:** `server.py:589-610`; `store.log` only runs after `registry.register` returns.
**Impact:** invalid-root 400, unsupported-platform 501 and 409 lock rejections leave no
`registry.register` activity row; only validated success/failure is recorded. No secrets are
involved. If the activity log is used as an audit trail, log the attempt/outcome (path only) on
those branches, or document that audit coverage starts after validation.

### I2 — [Info] Console fallback ordering produces CJK mojibake for Cyrillic/OEM output
Already described under console decoding. Not a security issue; fix only if readable non-Latin
errors are required.

### I3 — [Info] Non-Windows invalid root returns 400 before the platform 501
Already described under API error mapping. Clarify the AC or order the platform check first.

---

## Residual test / integration notes

- `tests/gui-smoke.cjs` could not run in this environment because `linkedom` is absent. The
  Settings card was reviewed statically (`esc`, `textContent`, disabled state, 409/501/400
  prefixes); runtime DOM/smoke evidence still belongs to the frontend/QA owners.
- Full-suite evidence: **212 tests, 1 failure** at this revision — the release allowlist still
  contains the deleted `TSC-ModManager-Fresh.bat` (`tools/make_release.py`, S5-02/Release owner).
  This is not a security finding, but it means the Sprint 5 gate is not green. An earlier run
  also caught the `tests/test_fresh.py` 0.4.0 version assertion, which another sprint role fixed
  during this review; the working tree was being modified concurrently, so re-run on the final
  integration tree.
- No real Windows registry write, UAC prompt, or Windows ACL behavior was verified in this
  Linux environment; those remain in the Sprint 5 manual Windows checklist. The code paths,
  mocked `winreg` tests, error mapping, and result-file checks are covered.
