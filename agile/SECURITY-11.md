# SECURITY-11 — S7-01 independent output safeguard recheck

## Verdict

**PASS — close SECURITY-10 finding 1 (Major) for the reviewed RAR runner and supported Linux CLI path.** Both captured streams are capped while the subprocess runs. The independent Linux run passed all six selected tests, including real synthetic RAR4/RAR5. No new Major or Blocker in this scope. This is not Client acceptance, release approval, or native Windows sign-off.

## Scope and prior review

This is the same-role recheck of the Mathijs-approved S7-01 rework, limited to SECURITY-10 finding 1, QA-07-OUTPUT-RECHECK, the RAR runner, and the relevant existing tests. The rework satisfies finding 1 without replacing the listing, member-size, path/link, or post-extraction checks (`tscmod/containers.py:358–459,517–535`). The prior review remains the evidence for unchanged areas (diagnostics export, publish consent/manifest validation, local API access rules, and Hub interrupted `.part` recovery); this recheck did not independently re-audit those paths or assert their diffs. Only `agile/SECURITY-11.md` was written in the checkout. No source/test edits, web access, publication, exploit reproduction, or personal/live inputs.

## Implementation findings

- **Live independent caps:** The child writes to pipes, not to capture files. One reader per captured stream requests at most `min(64 KiB, remaining + 1)`, writes at most the remaining allowance, and signals overflow on the first excess byte. Exact limits are accepted if EOF follows. Listing stdout is capped at 96 MiB, listing stderr independently at 64 KiB; extraction stdout goes to `DEVNULL` and extraction stderr has its own 64 KiB cap. This caps console capture, not all staging writes (`tscmod/containers.py:231–235,283–315,505–530`).
- **Shutdown, timeout and cleanup:** A single monotonic deadline per invocation governs reader results and child wait (60 s listing, 3,600 s extraction). A limit signal or timeout takes the immediate kill-and-wait path when the child has not already been reaped. Readers are joined before capture files close, then private snapshot/capture storage is disposed and unsuccessful destination staging is removed, including partial extraction output in the regression (`tscmod/containers.py:317–342,463–545`; `tests/test_rar_s7.py:130–140,145–245`).
- **Fixed error boundary:** Over-limit and timeout yield only `archive_limit` / `archive_timeout` and their fixed messages. Other tool failures classify bounded console bytes into fixed reasons; raw data is not interpolated into the returned error. The regression checks the preview error has no console marker, password/argument, archive filename, or temporary path, and that no staging, game writes, or active mod-file records remain. This is direct preview-boundary evidence; no new HTTP diagnostics export test was run (`tscmod/containers.py:71–99,345–355,510–545`; `tests/test_rar_s7.py:130–140,171–245`).

## Verification commands and results

Ran the following from the project checkout, with fixture files confined to a disposable `/tmp` directory:

```sh
(
  set -eu
  export PATH=/tmp/tsc-s7-7zip.WZxpTeds:$PATH PYTHONPATH=tests PYTHONDONTWRITEBYTECODE=1
  TMPDIR=$(mktemp -d /tmp/tsc-security-11.XXXXXXXX)
  export TMPDIR
  trap 'rmdir "$TMPDIR"' EXIT
  command -v 7zz
  timeout 5s 7zz i | sed -n '1,5p'
  timeout 60s python3 -m unittest -v \
    test_rar_s7.RarTests.test_live_output_limit_kills_tool_and_caps_each_staging_file \
    test_rar_s7.RarTests.test_tool_drains_both_pipes_to_independent_exact_limits \
    test_rar_s7.RarTests.test_timeout_cleans_staging_without_leaking_command \
    test_rar_s7.RarTests.test_real_full_tool_previews_synthetic_rar_in_staging_only \
    test_rar_s7.RarTests.test_real_full_tool_previews_rar_nested_in_zip \
    test_rar_s7.RarTests.test_real_full_tool_reports_corrupt_synthetic_rar
)
```

**Exit 0; 6 passed in 4.008 s, none skipped.** The provided executable was `/tmp/tsc-s7-7zip.WZxpTeds/7zz`, Linux x64 26.00. The finite helper cases verified termination before the completion marker and exact capture-file caps for listing stdout, listing stderr, and extraction stderr. The exact-limit helper accepted independent 96 KiB stdout and 128 KiB stderr. The timeout test verified extraction stdout was discarded and partial staging removed. The real-tool tests verified original synthetic RAR4/RAR5 payload bytes and discard, ZIP-wrapped synthetic RAR, and a fixed error on a truncated synthetic RAR. The outer temporary directory was removed successfully.

QA-07-OUTPUT-RECHECK separately records `timeout 540s python3 -m unittest discover -s tests -v`: **472 passed, 1 skipped** (native Windows junction), 207.900 s. QA also confirmed native Linux child reaping and capture-file peaks with its independent bounded helper, and passed both Manager/Hub DOM smokes. Those results are inherited evidence, not reruns in this review.

## Remaining low items and unverified environments

- **Existing Low, unchanged:** Opt-in `TSCMM_VERBOSE` HTTP access logging can retain raw request targets (SECURITY-10; `tscmod/server.py:914–916,924–933,1020–1027,1356–1367`). Log fixed method/route/status instead and add a synthetic query-marker exclusion test. Keep legacy local Activity/install logs outside the diagnostic export; do not describe them as safe to share.
- **Low operational caveat:** Final reader joins are not separately time-bounded; shutdown assumes the configured, trusted native 7-Zip executable is a single process and that staging writes return. Do not treat a wrapper that leaves inherited pipe writers open as supported. Revisit bounded shutdown and process-tree ownership if wrapper executables are ever supported (`tscmod/containers.py:333–342`).
- **Not verified:** Native Windows anonymous-pipe I/O, `CREATE_NO_WINDOW`/kill/wait, file-handle cleanup, picker and lock/reparse/junction behavior. Reader threads avoid Windows' pipe-selector limitation by design but Linux tests cannot certify the native behavior. No Docker/Podman candidate image or Compose runtime, permissions or restart check; no managed NAS deployment, dataset ACL/locking, or reboot persistence check.
