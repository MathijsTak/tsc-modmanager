# Sprint 7 — QA recheck (rework 1)

**Verdict: PASS — no Major findings in the rework QA scope.** S7-02 is closed and the S7-05 development tag is corrected. This is not release acceptance or authorization to publish.

## S7-02 — PASS: expired previews recover without replay

- The real manager returns HTTP **404** with `ok: false` and the exact code `install_plan_unavailable` only when its preview token is absent before dispatch (`tscmod/server.py:997–1011,1097–1125`). A dispatched install that raises `FileNotFoundError` returns 404 without the code, with instructions to check Installed Mods; the generic `ApiError` serializer cannot add this code.
- The UI requires the exact status/code pair on a structured error (`web/app.js:16–27,1060–1067`). It consumes the old confirmation before sending it (`:1045–1050`), keeps the expired item active with Retry/Skip (`:1072–1080,1353–1355`), and stops the queue for uncertain/partial/failed outcomes (`:1072–1089`).
- **Independent loopback reproduction and result:** Import the DOM harness in memory with an extra synthetic ZIP sequence. Select three ZIPs, preview the first, stage **100** additional previews via the real API (unmodified production limit), confirm that the original staged plan is gone, then click its old confirmation twice. Exactly **one** commit request and **zero** new UI preview requests; the actual reply matched the exact preflight response. The complete synthetic game tree (including file hashes), raw SQLite DB-file SHA-256, and DB-backed inventory were unchanged. The active item retained Retry and Skip. Retry made exactly one fresh preview with a distinct token and made no file/DB changes; only a new, explicit confirmation wrote the expected bytes, added one inventory row, and advanced. A second genuine preview was discarded through the real API; its stale confirmation was identically recoverable, and Skip advanced with zero further previews/commits and no game/DB changes.
- **Conservative outcomes:** The independent probe also covered the correct code with the wrong HTTP status, invalid JSON in HTTP 404, a partial result, and a simulated generic HTTP 404 delivered after a real successful write. Each stopped the queue and disabled Retry/Skip, with one confirmation request and no replay. The shipped DOM smoke independently covers same-status/same-prose 404 without the code and a deliberately dropped response after the real backend wrote. The Python regression has the installer really write and then raise `FileNotFoundError`; the response has no code and the file and mod row persist. This distinguishes a real write from a definitive preflight rejection.
- **Regression review:** `tests/test_support_s7.py:221–247` checks real discard and bounded-cache eviction, no installer dispatch, unchanged mod/file/activity records and no new game entries; `:249–276` checks post-write and identical-prose generic 404 behavior; `:278–314` covers duplicate/partial handling and diagnostics. `tests/gui-smoke.cjs:688–755` checks both retry/skip routes against the real manager, request counts, target/DB state, single-package reanalysis and generic 404; `:757–780` checks duplicate tokens, lost response, actual committed bytes and same-page replay suppression. This closes the original S7-02 Major.

## S7-05 — PASS for static alignment; release still gated

`hub/Dockerfile:4` now uses the documented `tscmod-hub:local-test` development tag, not `0.6.0`. Manager, Hub, and packager all report `0.7.0`; Compose pins `ghcr.io/mathijstak/tscmod-hub:0.7.0`. The working-tree release allowlist passed (107/107 required; 109 includes; no missing mandatory or optional entries). This was not a release build. The workflow stages Actions artifacts and separately records a pushed image digest; the actual image/ZIP pair, GitHub Release attachment, anonymous availability, and matching commit/hash/digest are **unverified** (`.github/workflows/hub-image.yml:202–251`). Release engineering still needs to verify and attach the exact ZIP from the matched CI artifact before calling the release complete.

## Verification

Dynamic checks used disposable `TMPDIR` directories under `/tmp`, synthetic files/database, and loopback only. Exports: `PATH=/tmp/tsc-s7-7zip.WZxpTeds:$PATH`, `PYTHONDONTWRITEBYTECODE=1`; 7-Zip 26.00 was present. No source edits or publication.

| Exact command / check | Result |
| --- | --- |
| `timeout 540s python3 -m unittest discover -s tests -p 'test_*.py'` | **464 collected: 463 passed, 1 skipped, 0 failures/errors** in 207.343 s. The expected native Windows junction test was skipped; printed Fresh Start rollback/scan tracebacks were injected test cases. |
| `PYTHONPATH=tests python3 -m unittest -v test_support_s7.SupportHTTPTests.test_discarded_and_evicted_previews_signal_no_commit_dispatch test_support_s7.SupportHTTPTests.test_404_after_commit_dispatch_does_not_signal_no_write test_support_s7.SupportHTTPTests.test_duplicate_commit_is_serialized_and_preview_limit_discards_oldest test_support_s7.SupportHTTPTests.test_diagnostics_for_preflight_refusals_and_partial_commit` | **4/4 passed** in 3.501 s. |
| `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` | **PASS**, all 11 manager tabs, expiry vs. unknown result, credential isolation and prior flows. |
| `NODE_PATH=/app/node_modules node tests/gui-smoke-hub.cjs` | **PASS**, 16 UI requests and 7 seeded mods. |
| `NODE_PATH=/app/node_modules node` (stdin; independent probe compiled a copy of `tests/gui-smoke.cjs` in memory) | **PASS**, real production-limit eviction, discard, explicit Retry/Skip, duplicate clicks, game/DB hashes, and conservative edge cases above. |
| `python3 tools/make_release.py --check` and static assertions on Manager, Hub, packager, Compose and Dockerfile | **PASS**, version and allowlist as above. |
| `node --check` on `web/app.js`, `hub/static/app.js`, `tests/gui-smoke.cjs`, `tests/gui-smoke-hub.cjs` | **4/4 passed**. |
| `python3` in-memory `compile()` of `app.py`, `tools/make_release.py`, `tscmod/*.py`, `hub/*.py` | **23/23 passed**, no bytecode written. |
| `git diff --check HEAD`; `git diff --check --no-index /dev/null <path>` for the ten new sprint source/report files | **PASS**, no whitespace diagnostics. |

## Known checks not covered

Docker runtime, native Windows (including junctions and native picker), and real NAS are unverified. DOM smoke is not real-browser rendering, keyboard/assistive-technology, or native desktop validation. Actual matched release and CI execution remain unverified. No real game data, credentials, packages, or personal data used.
