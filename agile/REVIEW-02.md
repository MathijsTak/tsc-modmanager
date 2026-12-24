# Sprint 1 rework evidence — client findings CV-01…CV-05

**Build:** `TSC-ModManager-0.1.0.zip` · build id `949e365fca9fb13a` · 27 files
**Archive SHA-256:** `383926644eb2f3f1d8a830891ebcc58a280f5b9fd9df24d4021b8f15552e96de`
**Source:** current working tree, packaged by `tools/make_release.py` from an explicit allowlist.
**Excluded:** `inspect/` (original C# scanner upload), `__pycache__`, `dist/`, databases, keys, game files, installers.

## Fixes

| Finding | Change | Regression evidence |
| --- | --- | --- |
| CV-01 update target | Manifest matching now intersects name and provider/product; exactly one candidate required. Ambiguous entries are skipped with a warning. Preview shows the update target and the old files that will be withdrawn. | `test_manifest_name_wins_over_shared_product`, `test_manifest_product_without_name_is_ambiguous_not_guessed` |
| CV-02 failed update | Existing-mod identity/version/source is not advanced until all copies and old-file withdrawals succeed. Zero-write or mixed failures end `partial`, keep the old version and keep the manifest update available. | `test_failed_update_keeps_version_and_stays_retryable` |
| CV-03 dependency scope | Detailed route/scenario scans supersede the all-scenarios aggregate for the same route. Reference counts take the maximum instead of summing duplicate scopes. Aggregate-only dependents are labelled as unknown scenario attribution. | `test_scenario_scope_is_exact_and_aggregate_does_not_double_count` |
| CV-04 EXE capture | `captured_changed` files are active for ownership and included in Verify. Uninstall still keeps changed pre-existing files. | `test_captured_changed_file_appears_in_verify` |
| CV-05 library offline | Unavailable library roots produce warnings in discovery and provider lookup; all-roots-offline returns a clear error. | `test_unavailable_library_roots_are_reported` |

## Verification

- `python3 -m unittest discover -s tests -v` — **19 passed**
- `python3 -m compileall -q app.py tscmod` — passed
- `node --check web/app.js` — passed
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` — passed (DOM/API, not a browser render)

Windows browser rendering, native Browse, clipboard, genuine package dialects and SMB/NAS behaviour remain pending checks for Mathijs.
