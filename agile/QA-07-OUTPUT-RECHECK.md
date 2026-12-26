# Sprint 7 QA — S7-01 7-Zip output recheck

## Verdict

**QA PASS for SECURITY-10 finding 1 on Linux; full regression suite and both DOM smokes passed.** This recheck covers live 7-Zip output limits during RAR preview. It is not independent Security sign-off, Client acceptance, or permission to release.

## Focused independent checks

- The RAR runner puts each captured stream on a separate pipe, writes no more than that stream's cap to its temporary file, and raises on the first excess byte. It kills and waits for the child before joining the readers; extraction stdout goes to `DEVNULL`. The RAR extraction layer returns a fixed error and removes unsuccessful staging (`tscmod/containers.py:283–343,463–545`).
- Ran an independent `timeout 60s python3 -u -` probe with a real Python child standing in for 7-Zip only at `Popen`. The child wrote a benign finite payload of 370 bytes and would have created a completion marker after six seconds. The capture wrapper flushed and measured actual on-disk bytes after each write and again at close. A native `waitpid(WNOHANG)` on each recorded PID confirmed it was no longer waitable before the preview returned. The timeout case wrote only nine bytes and used a 1.25 s timeout.

| Preview case | Fixed reason | Time | Peak and final capture sizes (bytes, creation order) |
| --- | --- | ---: | --- |
| Listing stdout over limit | `archive_limit` | 0.042 s | 145 / 0 |
| Listing stderr over limit | `archive_limit` | 0.038 s | 0 / 17 |
| Extraction stderr over limit | `archive_limit` | 0.062 s | 144 / 0 / 17 |
| Extraction timeout, under limit | `archive_timeout` | 1.280 s | 144 / 0 / 9 |

- In all four cases the affected child began but did not reach its completion marker; the preview returned only the canonical reason and fixed message, without tool text, command marker, synthetic password, filename, or work path. Staging (including deliberately created partial extraction files), game content, and active mod records were empty afterward. This checks the preview error boundary, not a separate over-limit HTTP diagnostics export.
- The same stdin probe passed at exactly 31 stdout and 17 stderr bytes without rejecting; a focused suite test passed at larger independent exact caps (96 KiB and 128 KiB). The probe also confirmed real `/tmp/tsc-s7-7zip.WZxpTeds/7zz` **26.00** previews of original synthetic RAR4 and RAR5 with exact payload bytes, staging-only writes, and successful discard.
- **6/6 passed in 3.879 s**: `timeout 60s python3 -m unittest -v` with `PYTHONPATH=tests` and the following methods of `test_rar_s7.RarTests`: `test_real_full_tool_previews_synthetic_rar_in_staging_only`, `test_real_full_tool_previews_rar_nested_in_zip`, `test_real_full_tool_reports_corrupt_synthetic_rar`, `test_live_output_limit_kills_tool_and_caps_each_staging_file`, `test_tool_drains_both_pipes_to_independent_exact_limits`, and `test_timeout_cleans_staging_without_leaking_command`. The first independent probe used the wrong expected string (`limit` rather than `archive_limit`); the corrected independent run passed without any project change.

## Full suite and DOM smokes

All dynamic runs used disposable `/tmp` directories as `TMPDIR`, `PYTHONDONTWRITEBYTECODE=1`, and `PATH=/tmp/tsc-s7-7zip.WZxpTeds:$PATH`.

| Command | Result |
| --- | --- |
| `timeout 540s python3 -m unittest discover -s tests -v` | **PASS** — 473 collected, 472 passed, 1 skipped (native Windows junction), 0 failures/errors, 207.900 s, exit 0. All 16 `test_rar_s7` tests passed. |
| `NODE_PATH=/app/node_modules timeout 120s node tests/gui-smoke.cjs` | **PASS** — 11 Manager tabs and the existing preview, expiry, diagnostics, and publish flows. |
| `NODE_PATH=/app/node_modules timeout 120s node tests/gui-smoke-hub.cjs` | **PASS** — 16 UI requests, seven seeded mods, read-only UI. |

The smokes exercised linkedom against disposable loopback services and synthetic fixtures; neither is a native browser-rendering or accessibility check.

## Version, allowlist, syntax and diff

| Command/check | Result |
| --- | --- |
| `python3 tools/make_release.py --check --expected-version 0.7.0` | **PASS** — 113/113 required, 115 includes, no missing required or optional entries. This is a working-tree allowlist check, not a build receipt. |
| `python3 -` (read-only AST and Compose pin check; in-memory `compile`) | **PASS** — Manager, Hub and pinned Compose agree at `0.7.0`; 23/23 changed or new Python files compile. The version probe was corrected once to handle the Hub's actual version binding. |
| `node --check` for `web/app.js`, `hub/static/app.js`, `tests/gui-smoke.cjs`, `tests/gui-smoke-hub.cjs` | **PASS** — 4/4. |
| `git diff --check HEAD`; per-file `git diff --check --no-index /dev/null <path>` for untracked sprint files | **PASS** — tracked diff clean; 16/16 newly added sprint files report no whitespace issues. |

## Files changed and unverified environments

Only `agile/QA-07-OUTPUT-RECHECK.md` was written in the checkout. No production or test changes, commits, publication, web access, live systems, real credentials, or real archives were used.

- **Native Windows:** Windows 7-Zip subprocess pipe behavior, native picker, and native lock/reparse/junction behavior were not verified on Linux.
- **Docker:** No local Docker or Podman executable was available; the candidate image, Compose runtime, permissions, and restart remain unverified here.
- **NAS:** No managed NAS deployment or live dataset was tested. TrueNAS/HexOS ACLs, reboot persistence, and real dataset locking remain unverified.
