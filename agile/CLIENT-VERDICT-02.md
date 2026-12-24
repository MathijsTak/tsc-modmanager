# Sprint 1 client re-review — disposable-folder pilot

**Verdict: satisfied.** The five findings `CV-01`…`CV-05` from `CLIENT-VERDICT-01.md` are addressed in the reviewed build. This acceptance applies only to a separate disposable-folder pilot with synthetic fixtures; it is not approval to hand the candidate to the live game, use real payware keys, or publish a release.

**Reviewed build:** `dist/TSC-ModManager-0.1.0.zip`
- Build id: `949e365fca9fb13a`
- Archive SHA-256: `383926644eb2f3f1d8a830891ebcc58a280f5b9fd9df24d4021b8f15552e96de` (recomputed and matched)
- Contents: 28 zip entries = 27 manifest-listed files plus `RELEASE.json`. Every declared file hash recomputed from the extracted archive matched the internal `RELEASE.json`.
- Working tree: all packaged code, tests, docs and web assets are byte-identical to the archive. The only package-level differences are expected post-packaging metadata: `agile/REVIEW-02.md` (rework evidence written after packaging) is not in the zip, and `dist/RELEASE.json` adds the archive checksum. No commit SHA was available; this verdict is tied to the build id and SHA-256 above.

## Findings disposition

| ID | Status | Independent evidence |
| --- | --- | --- |
| CV-01 — update target | **Verified fixed** | `test_manifest_name_wins_over_shared_product` and `test_manifest_product_without_name_is_ambiguous_not_guessed` pass. Independent repro with installed **Alpha** and **Zebra** sharing provider/product: a manifest entry explicitly naming **Alpha** offered only **Alpha**, never **Zebra**; a product-only entry was skipped with a `multiple installed mods match` warning. Update preview now reports the target name/version and the old files to withdraw (`plan["update"]["withdraw"]`); an independent zero-write test showed the old-only file listed for withdrawal before apply. |
| CV-02 — recovery after failure | **Verified fixed** | Mixed-success regression (`test_failed_update_keeps_version_and_stays_retryable`): one v2 file copied, one blocked; result `partial`, installed version stayed `1.0`, manifest still offered the update, then a retry reached `installed`/`2.0`. Independent zero-write repro with both v2 destinations blocked: `status=partial`, `copied=0`, two failures, version and `source_sha256` unchanged, old file untouched, update still offered; after removing the blocks, retry reached `installed`/`2.0` and withdrew the old file (`removed_old=1`). Version/source metadata is only advanced after all copies and withdrawals succeed. |
| CV-03 — exact route/scenario scope | **Verified fixed** | C#-shaped fixture (route scan with no refs, scenario scan with tracked asset + missing path, all-scenarios aggregate) yields one exact dependent `ROUTE1`/`SC1`, one missing reference (`ref_count=1`), one route missing item, and no aggregate row in route detail. Independent aggregate-only fixture yields `aggregate=true` with scope `All-scenarios aggregate (scenario not identified)` and the UI labels it `Scenario unknown` (`web/app.js:49`). Aggregate rows for a route are suppressed when detailed route/scenario scans exist. |
| CV-04 — EXE capture visibility | **Verified fixed** | Regression (`test_captured_changed_file_appears_in_verify`) with mocked process launch and one changed pre-existing file: install ends `installed` and Verify returns that file as `ok` with state `captured_changed`. Independent test confirms uninstall still keeps the changed pre-existing file, reports it in `skipped` with the vendor-tools reason, and marks the mod `partial`. No executable ran; only mocked launch and inert synthetic bytes were used. |
| CV-05 — unavailable library | **Verified fixed** | `test_unavailable_library_roots_are_reported` passes: all-offline discovery returns a clear `error` plus warnings, and `/api/library/provide` returns warnings with no providers. Independent partial-offline check with one available and one disconnected root: discovery still returned `found=1` and included an `unavailable` warning for the offline root. No SMB/NAS share or real library was used. |

## Regression and archive audit

- Update happy-path tests still confirm a kept mod id, backups, hash tracking and no duplicate mods; verify and uninstall tests pass; the two retry tests pass.
- Archive audit: no `inspect/` content, no `__pycache__`, no `dist/`, no `.db`/`.sqlite`/`.pem`/`.key`/`.exe`/`.dll` files, no `.cs` scanner upload, and no real game data or personal key values. `tests/` contains only synthetic fixtures. `TSC-ModManager.bat` is the expected launcher.
- The archive's internal `RELEASE.json` lists 27 files with matching hashes. `REVIEW-02.md` is not in the archive; it is the attached rework evidence rather than a packaged application file.

## Commands run from the extracted archive

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v` → **Ran 19 tests in 31.1s — OK**
- `python3 -m compileall -q app.py tscmod` → passed
- `node --check web/app.js` → passed
- `PYTHONDONTWRITEBYTECODE=1 NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` → passed (`DOM/API smoke`, not a real browser render)
- Additional independent edge scripts in disposable `/tmp` folders with synthetic packages and mocked process launch → passed; no production code was edited.

## Non-blocking observations for later

- `updates.check` intersects name and provider/product only when both sides have at least one installed match. If an entry's explicit name is not installed but its provider/product matches exactly one installed mod (or the inverse), that mod is still offered. The count is unambiguous and the preview shows the target and withdrawal list, but this is looser than the "intersects" description in `REVIEW-02.md`. It does not reproduce the reported shared-product CV-01 case; consider documenting the intended fallback (for renamed mods) or tightening it in Sprint 2.
- Missing-reference `ref_count` now takes the maximum across scans, which prevents aggregate/detailed double counting, but for the same asset referenced in two distinct detailed scenario scans it reports the largest single-scope count rather than their sum. It does not affect the reported defect or target selection; revisit if per-scope totals are wanted.

## Remaining Windows checks after this verdict

Run these on Windows before any wider use, on a fresh local data directory and a separate synthetic RailWorks tree:

1. `TSC-ModManager.bat` launch and a real browser click-through of all nine tabs.
2. Native Browse dialogs, clipboard copy of a dummy key, long paths, and genuine package dialects only if a non-sensitive sample exists.
3. Windows file-lock behavior during replacement updates and uninstall, including retry/backoff and trash/restore.
4. A synthetic mapped-drive/UNC library: payware/freeware discovery, offline-root warnings, SMB lock release during and after the retry window, and byte-for-byte trash/restore across the share.
5. EXE flow limited to **cancel only** unless an approved harmless test executable exists in an isolated Windows environment. A separate folder alone does not contain a vendor installer or prevent registry/external writes.
6. Keep the SQLite database local and out of shared/synced folders; it is plaintext as documented. Do not use real vendor keys in the pilot.

**Scope reminder:** This is a disposable-folder pilot acceptance. Do not point the candidate at the live RailWorks tree, real vendor installers, personal keys, or the production/NAS share.
