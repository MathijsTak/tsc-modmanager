# Sprint 6 head developer recheck — reserved/plan/keep-alive fixes, stale previews, Hub UX

**Reviewer:** `head_developer` · **Date:** 2026-12-26
**Scope:** the Sprint 6 working-tree candidate after the REVIEW-07 fix round: `hub/server.py`, `hub/store.py`,
`web/app.js`, `web/index.html`, `web/style.css`, `tests/gui-smoke.cjs`, `tests/test_hub_server.py`, plus the
unchanged `tscmod/server.py` / `tscmod/hub.py` call paths they depend on.
**No production code, tests or other agile files edited by this recheck.** This file is the only repository write.

## Verdict

**Head Developer gate: PASS.** The three REVIEW-07 Medium findings in scope are fixed and exercised:
reserved-upload retry, reserved plans are not installable, and early API errors no longer desynchronise an
HTTP/1.1 connection. The update-preview stale-state fix and the six UX-06 Medium Hub defects (M1–M6) are also
present and covered by the extended GUI smoke. No Critical, High or new Medium finding was found.

Remaining REVIEW-07 Lows (F4, F5, F6, F8) are still open but were not part of this fix round; they are listed
under “Remaining issues” with their current evidence. Docker remains unavailable here.

## Verification run

Tree read and tests run 12:20–12:29 UTC. Other roles were writing concurrently (`agile/SECURITY-09.md` appeared
at 12:24); the hashes below are the exact files exercised. `tscmod/server.py` and `tscmod/hub.py` are
byte-identical to the versions REVIEW-07/SECURITY-08 reviewed.

| Command | Result |
|---|---|
| `python3 -m compileall -q tscmod hub app.py` | **passed** |
| `node --check web/app.js` / `hub/static/app.js` / `tests/gui-smoke.cjs` / `tests/gui-smoke-hub.cjs` | **passed** |
| `python3 agents/validate_team.py` | **VALID**, 13 roles |
| `python3 -m unittest tests.test_hub_server tests.test_hub_client tests.test_key_selection tests.test_localisation tests.test_sprint6_qa` | **Ran 168 tests in 96.331s — OK** |
| `python3 -m unittest discover -s tests -p 'test_*.py'` | **Ran 392 tests in 281.302s — OK** (REVIEW-07 recorded 385; +7 new tests) |
| `NODE_PATH=…/apps/dashboard/node_modules node tests/gui-smoke.cjs` | **passed** — all eleven tabs, stale preview/update clearing (typed, browsed, Begin update), update replacement flow, Hub UX regressions, token/key non-display |
| `NODE_PATH=…/apps/dashboard/node_modules node tests/gui-smoke-hub.cjs` | **passed** — 14 UI requests, 6 seeded mods, read-only GET-only, sign-in/out, token rules |
| `python3 tools/make_release.py --check` | `VERSION 0.6.0`, required 93 / present 93, `missing_required []`, `missing_optional []`, include_count 95 |
| `git diff --check` | clean |
| `docker compose config` / `docker build` | **not run — `docker` is not installed**; still unverified, as in REVIEW-07 |
| Ad-hoc probe `/tmp/probe_retry.py` (temp dirs, real hub + manager) | fail first package PUT, retry through `/api/hub/upload` → second call **200**, one mod from `reserved` to `ready` |
| Ad-hoc probe `/tmp/probe_reserved_plan.py` | reserved dep/route plan `installable:false` with `not_ready` listing both; local `/api/hub/install` → **409 before download** |
| Ad-hoc probe `/tmp/probe_te_cl.py` | `Transfer-Encoding` + `Content-Length` is still accepted (residual SECURITY-08 F2b; see below) |

The full-suite log contains one expected synthetic `OSError: synthetic QA temp build failure` traceback from
`tests/test_fresh_qa.py`; the suite still reported **OK**.

## REVIEW-07 findings in scope

| # | Finding | Status | Evidence |
|---|---|---|---|
| F1 | Interrupted hub upload left a reserved record that blocked retry | **FIXED** | `hub/store.py:418-432` returns the existing `{id, slug, upload_url}` when the duplicate SHA is `reserved` (still `409` for `ready`); `test_duplicate_sha_returns_existing_reserved_reservation`; end-to-end retry probe passed |
| F2 | Plans treated reserved packages as installable | **FIXED** | `hub/store.py:621-636` builds `not_ready` and makes `installable` require `missing`, `cycle` and `not_ready` all empty; `test_plan_marks_reserved_selected_mod_not_installable`, `test_plan_marks_reserved_dependency_not_installable`; local install probe returned `409` with no download |
| F3 | Unread bodies on early errors desynchronised keep-alive | **FIXED** | `hub/server.py:296-353` tracks `_body_consumed`, sends `Connection: close` and sets `close_connection` on any unread body; `KeepAliveHygieneTests` (401, 409/404/405, body-read-still-usable) pass; placeholder token refused too (`hub/server.py:64-81`, test present) |

## UX-06 Medium findings (client Hub tab)

| # | Finding | Status | Evidence |
|---|---|---|---|
| M1 | `#hub-url` unstyled | **FIXED** | `web/style.css:115` includes `input[type="url"]`; smoke asserts the selector |
| M2 | `<tr role="button">` destroyed table semantics | **FIXED** | `web/app.js:295` keeps `<tr>` as a row and puts a real `<button class="select-btn">` in the first cell; smoke asserts no `role`/`tabindex` on the row and five cells |
| M3 | Keyboard selection dropped focus to BODY | **FIXED** | `markHubModSelection()` toggles state without rebuilding (`web/app.js:306-314`); `focusHubDetailTitle()` moves focus to `#hub-mod-detail-title tabindex="-1"`; smoke asserts focus |
| M4 | Upload dependency selection carried over | **FIXED** | `clearHubUploadDeps()` called on success (`web/app.js:562`); smoke asserts zero selected options after upload |
| M5 | Fragment silently overrode Name/Version | **FIXED** | `#hub-upload-localised-hint` states the fragment replaces those fields and empty fragment fields fall back (`web/index.html:229`); smoke matches the copy |
| M6 | No archive-vs-vendor-installer key explanation | **FIXED** | Install hint (`web/index.html:148`) and key prompt (`web/app.js:223`) explain archive extraction, EXE clipboard paste via License keys → Copy; License keys subtitle updated (`web/app.js:13`); empty-select hint added |

## Update-preview stale-state fix

`web/app.js` now (a) discards and clears an existing plan/update in `beginUpdate` (`:192`), (b) clears a stale
preview and update target when the install source changes with a live plan (`sourceChanged`, `:613-623`), and
(c) re-checks the source inside `preview` so an update target cannot survive a different preview
(`:635`). `tests/gui-smoke.cjs` exercises typed source changes, browsed source changes and Begin update, and
asserts the old preview token is discarded, the plan is empty, the button returns to **Install**, and
`update_mod_id` is absent. Passed.

## Remaining issues (not gate blockers)

- **Low — REVIEW-07 F4 remains:** `/api/hub/upload` still runs under the global operation lock (`tscmod/server.py`
  unchanged). A large upload can still block local GET/POST handling; limits still differ from the hub’s.
- **Low — REVIEW-07 F5 remains (static):** on an **update**, a one-off typed key preview leaves
  `state.linkKeyId = null`, and `renderPlan` falls back to the old `m.key_id`, so `#p-key` can preselect the
  previously linked stored key. The new install path is correct; the update path has no smoke assertion.
- **Low — REVIEW-07 F6 remains:** `_unique_slug` (`hub/store.py:340-347`) still computes the 64-hash candidate
  with a negative slice (`base[:-1]`), so the last-resort slug can exceed `MAX_SLUG` (practically unreachable).
- **Low — REVIEW-07 F8 remains:** unattempted hub-install records are still `"pending"`; `_hub_install_summary`
  and the UI tone treat them as red/failed without a “not attempted” message (`tscmod/server.py` unchanged).
- **Low — client re-check (new observation):** `_hub_install` trusts the hub’s `installable` flag and does not
  independently reject plan entries whose `state` is not `ready`. Against this hub that is safe (F2 fix makes
  `installable:false`); a different/older hub claiming `installable:true` could still start a doomed download.
- **Low — client copy for `not_ready`:** `normalizePlanResponse` drops the `not_ready` list, so a reserved-only
  plan shows “Fix the missing or cyclic dependencies…” although neither is present. The install button is
  correctly disabled and the server returns `409`; only the explanation is imprecise.
- **Low — no in-repo end-to-end retry regression test:** the hub-level retry is tested and my manager-level probe
  passed, but REVIEW-07’s requested `/api/hub/upload` retry test was not added to `tests/`.
- **Low — SECURITY-08 F2b still open:** ambiguous framing (`TE` + `CL`, duplicate `CL`) is accepted; confirmed
  by probe and already recorded in `agile/SECURITY-09.md`. Early-error closing itself is fixed.

## Unverified (unchanged)

Docker build/compose runtime, TrueNAS/HexOS dataset permissions/reboot persistence, real browser rendering and
screen readers, real encrypted packages with stored keys, real dependency chains on a NAS volume, and Windows
flows. The GUI smokes are DOM/API tests, not browser renders. Docker is absent in this environment; no build was
claimed.

## File hashes reviewed

| File | SHA-256 |
|---|---|
| `hub/server.py` | `9d47d5b902598ee7c4629503051709514d852d88617dd34f417672b2faf2f87b` |
| `hub/store.py` | `ec746472d1b07286c8a435eadf7ee1528c487e78bdcb19ab55eb1d2c403606c5` |
| `tscmod/server.py` | `01f278cfc379ab7ed785f682c69f47c699686363b86d0b3dfc3eef875600ee92` (unchanged) |
| `tscmod/hub.py` | `81b7e0ab223e92f8321307ad8f5f78eb6ba875dd7f8932725fa169c8e5c04b52` (unchanged) |
| `web/app.js` | `7bbf6b99e48a23527ab0afe7b68d4133567c1668ffd172b84e4b0ef5e04ad2f0` |
| `web/index.html` | `7bb440a37c83c18c526fe3b432624eee44f5b7a3988aaa69ef7bd83ca8dba1e3` |
| `web/style.css` | `f6a0647674d08dd5a5fc91d7a9a955a12436dd41b1e690237dbb360d89e418c3` |
| `tests/gui-smoke.cjs` | `c36930724f36d685153c55204070bfc3c801982cab3e7bf03fd93043870e876b` |
| `tests/test_hub_server.py` | `2fc3e03d838e0c3583b875f0d0c6b9cc30592c80bda0d5ef53a0aef30908ec3e` |
