# Sprint 7 Security/Safety Gate — SECURITY-10

## Verdict

**CHANGES REQUESTED — one Major in S7-01.** The RAR subprocess can write its listing and error output to disk before the application enforces any byte limit on that output. The scoped diagnostics export, tracked-publish consent and manifest validation, unchanged local API access rules, and Hub interrupted `.part` recovery pass this review. This is not Client acceptance or approval to publish.

## Scope and safeguards

Reviewed [SPRINT-07](SPRINT-07.md), [QA-07-FINAL](QA-07-FINAL.md) and [REVIEW-10](REVIEW-10.md), then the diagnostics producers and UI projection, RAR discovery/extraction and installer staging calls, local install commit and tracked publication, and Hub storage/upload cleanup. Executed only existing tests with disposable synthetic packages, dummy credentials, stubbed outcomes, and loopback-only services. No external calls, NAS access, real archives/installers/keys, new attack tests, source changes, or publication.

## Findings and evidence

1. **Major — RAR tool output is not bounded while it is written** (`tscmod/containers.py:278–287,446–464,470–478`; `tscmod/server.py:985–991,1070`). Both listing and error streams are ordinary temporary files written directly by 7-Zip. The 96 MiB listing limit is checked only after the listing process exits; reading at most 64 KiB for classification does not cap either error file as it is written. The member count, declared extracted-byte limit, and subprocess wall time are useful but do not enforce this disk budget. The private staging volume can run out of space during a preview, affecting other local operations. This is static evidence; no disk-exhaustion probe was run. **Required:** enforce a live limit on both output streams (or use an equivalently hard staging quota), abort and reap the child on overflow, then clean staging and return only a fixed allowlisted limit reason. Add a benign synthetic tool-output test with a tiny configured budget that verifies early termination, bounded temp bytes, cleanup, and no raw text in diagnostics; rerun QA and independent review.
2. **Low — opt-in verbose HTTP access logs retain raw request targets** (`tscmod/server.py:914–916,924–933,1020–1027,1356–1367`). The manager inherits raw request-line logging when `TSCMM_VERBOSE` is set. An incidental query value can reach that debug log, including on the new diagnostics route; the normal UI sends no query, logging is off by default, and the diagnostic view/download never reads the debug log. **Recommended:** log only a fixed method/route/status, not the query or request line; add a synthetic marker assertion for verbose mode. Separately, the legacy local Activity/install logs are not a privacy-safe export (`tscmod/installer.py:546–562,675–708,891–897`); keep those logs outside diagnostics and do not describe them as safe to share.

**Defensive checks that passed**

- **Diagnostics and local API:** `tscmod/diagnostics.py:50–84` accepts only enum instances, generates timestamps locally, takes its version from the app constant at the sole HTTP call site and evicts oldest events under the 200-event/64 KiB limits. Reviewed all producers (`tscmod/server.py:568–603,1020–1153`): queue actions map two names to fixed enum values, preview normalizes errors, and commit/discard choose fixed dispositions instead of copying request, exception, tool or result text. HTTP is `no-store`; the Activity diagnostics panel projects the same fields and generates a generic local Blob only on click (`web/app.js:58–91`). No path, credential, token/ID, header, URL, or tool output was present in the tested snapshot or Blob. Loopback-only serving plus the existing Host/Origin/`X-TSC-Local`/fetch-site checks are unchanged (`tscmod/server.py:977–991,1734–1739`); this is a browser-local boundary, not separate authentication against other local processes. Install commit consumes the preview once, binds the update target, and keeps pre-dispatch unavailability distinct from failures after dispatch (`:1044–1141`); no automatic replay was observed.
- **RAR paths and tools:** Capability-based RAR/RAR5 discovery rejects the standalone fallback for RAR (`tscmod/config.py:248–304`). The content-hashed app-owned snapshot is used for both listing and extraction (`tscmod/containers.py:408–449`). Listing rejects ambiguous/unsafe paths, links and unsupported split volumes before extraction; selection is restricted to validated file names, and the output walk refuses links, reparse points, hardlinks, unexpected entries and size mismatches (`:303–405,465–489`). No archive member is executed by this path. Failures use fixed reasons and attempt staging cleanup without following links (`:238–287,482–489`). This is inspection plus staging, not an OS sandbox around 7-Zip. Only use a trusted, maintained CLI; its password argument is not logged/exported by the RAR path but is still passed to the local subprocess (`:446–448`).
- **Tracked consent, destination and bytes:** Review constructs a client without contacting the Hub. It binds the exact configured base URL and a local-only token digest, selected mod, review fingerprint and metadata; only the display host/port goes to the review UI. Confirmation requires literal `true`, consumes a short-lived review once under the operation lock, checks the configured target before and after staging, and sends no reservation until a finalized ZIP exists (`tscmod/server.py:614–621,985–991,1155–1228,1490–1499,1626–1657`; `tscmod/hub.py:53–87,110–130`). The UI separates affirmative redistribution rights from the actual upload action (`web/app.js:386–469`). Only active tracked records contribute files; no directory scan or original archive is used. Record/path checks and pinned no-follow handles reject unsupported names, links, reparse points and identity changes; the streamed bytes actually written to the ZIP are checked against recorded size/SHA-256. Stage permissions and bounded ZIP writes precede the yield, and context cleanup runs across success and transfer failure (`tscmod/tracked_package.py:89–169,186–215,264–362,379–446,496–562`). The tracked success log includes only the generated ZIP basename, size and Hub record ID (`tscmod/server.py:440`), not the local stage path or credentials. Existing raw-package publishing retains its separate workflow.
- **Hub interruption and ready bytes:** Startup holds the exclusive dataset lock before SQLite, expiration and reconciliation. The scan is nonrecursive and limited to `.tmp` full-name matches that are unreferenced regular single-link files; linked/reparse entries and redirected staging directories are refused or preserved. Pinning fences startup reconciliation until the active stream finishes unwinding, and the HTTP receive path requires exact length and digest before finalizing (`hub/store.py:202–294,314–330,634–712`; `hub/server.py:172–178,483–558`). Existing tests preserved ready bytes, ready metadata and unrelated files across interrupted upload/restart; warning text did not expose paths. This depends on a private dedicated dataset and one cooperating instance, not on resistance to out-of-band mutation by another local writer. **Known nonblocking capacity follow-up, no escalation:** before the SQLite ready commit but after final rename, a crash can leave a complete unreferenced digest-named ZIP outside `.tmp` (`hub/store.py:675–694`). It does not become downloadable (`:698–712`). No new evidence changes the QA/Head verdict on that narrow window; track final-file reconciliation separately, preserving every referenced package.

## Verification commands and results

Ran from the project checkout. The existing tool check `/tmp/tsc-s7-7zip.WZxpTeds/7zz i | head -9` identified Linux x64 **7-Zip 26.00**; the application’s capability check and real positive RAR4/RAR5 tests both ran (not skipped).

```sh
PATH=/tmp/tsc-s7-7zip.WZxpTeds:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests timeout 50s python3 -m unittest -v \
  test_rar_s7.RarTests.test_path_prefers_verified_full_cli_over_limited_or_no_codec \
  test_rar_s7.RarTests.test_missing_full_tool_returns_actionable_error \
  test_rar_s7.RarTests.test_timeout_cleans_staging_without_leaking_command \
  test_rar_s7.RarTests.test_password_required_before_extracting_encrypted_members \
  test_rar_s7.RarTests.test_rejected_password_and_ambiguous_errors_are_distinct \
  test_rar_s7.RarTests.test_real_full_tool_previews_synthetic_rar_in_staging_only \
  test_rar_s7.RarTests.test_real_full_tool_previews_rar_nested_in_zip \
  test_rar_s7.RarTests.test_real_full_tool_reports_corrupt_synthetic_rar \
  test_rar_s7.RarTests.test_rwp_and_zip_still_preview_with_no_external_tool \
  test_sprint7_qa.Sprint7QA

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests timeout 50s python3 -m unittest -v \
  test_support_s7 test_hub_reservations_s7 \
  test_tracked_package_s7.TrackedPackageTests.test_review_and_deterministic_zip_contain_only_active_manifest \
  test_tracked_package_s7.TrackedPackageTests.test_zip_cleanup_when_caller_fails \
  test_tracked_package_s7.TrackedPackageTests.test_missing_integrity_metadata_refused \
  test_tracked_package_s7.TrackedPackageTests.test_detects_missing_changed_size_and_same_size_wrong_hash \
  test_tracked_package_s7.TrackedPackageTests.test_raw_and_final_zip_size_limits_are_separate_and_bounded \
  test_tracked_package_s7.TrackedPackageTests.test_reparse_attribute_is_rejected_even_for_directory_or_regular_mode

PYTHONDONTWRITEBYTECODE=1 NODE_PATH=/app/node_modules timeout 60s node tests/gui-smoke.cjs
```

Results in order: **17/17 passed** (19.047 s); **37/37 passed** (25.113 s); **DOM/API smoke passed** (all 11 tabs, including allowlisted display/download, queue confirmation and credential isolation, and raw versus tracked publishing). These are not native or real-browser results. Unsafe archive-path/link refusals were reviewed statically here rather than rerunning the rejection fixtures; prior QA covers those fixtures. Full suite was not rerun in this gate; QA records 470 passed and one native-Windows skip. Existing tests do not measure subprocess output growth while the child runs. `git diff --no-index --check -- /dev/null agile/SECURITY-10.md` emitted no whitespace diagnostics; the report headings and test counts were checked with `grep`.

## Remaining checks and follow-up

- Close the S7-01 live output-limit finding with a regression and a fresh security gate.
- **Native Windows:** verify reparse points/junctions, lock behavior, native picker and 7-Zip, and effective private staging ACLs, including older supported Python and a user-configured data directory (`tscmod/config.py:32–49,96–99`; `tscmod/installer.py:92–98`). RAR staging under Windows currently relies on a private app-data parent; tracked ZIP staging explicitly sets a private DACL. Browser rendering, keyboard and assistive-technology behavior remain open.
- **TrueNAS/HexOS:** no live dataset touched; ACLs, unique lock ownership and reboot/persistence remain unverified. Do not run an older lockless Hub against the same dataset concurrently.
- **Docker/CI and release:** still need exact-revision image inventory, non-root `/data` permissions, Compose, health/auth and restart evidence. Client acceptance and Mathijs authorization must precede any publication; matching public ZIP/SHA-256 and GHCR digest receipts remain outstanding.

## Files changed

Only `agile/SECURITY-10.md`. No source edits, commits, or publication.
