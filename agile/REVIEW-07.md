# Sprint 6 head developer review — central hub, localisation parser, stored-key selection

**Reviewer:** `head_developer` · **Date:** 2026-12-26
**Scope:** Sprint 6 candidate in the working tree (`tscmod/localisation.py`, `tscmod/hub.py`,
`tscmod/server.py`, `tscmod/__init__.py`, `hub/**`, `web/*`, `docker-compose.yml`, `.dockerignore`,
`.gitignore`, `tools/make_release.py`, `tests/test_localisation.py`, `tests/test_hub_server.py`,
`tests/test_hub_client.py`, `tests/test_key_selection.py`, `tests/test_sprint6_qa.py`,
`tests/gui-smoke.cjs`, `tests/gui-smoke-hub.cjs`, `README.md`, `hub/README.md`).
**No production code edited by this review.** This file is the only repository write.

## Tree snapshot

The tree was read between 11:35 and 11:53 UTC. `README.md`, `hub/README.md` and
`tests/gui-smoke-hub.cjs` landed during the review (11:44 and 11:48 UTC); the final static checks and
node smokes below were run on the later tree. The Python production files did not change after the full
suite started.

## Verification run

- `python3 -m compileall -q tscmod hub app.py` — **passed**
- `node --check web/app.js` — **passed**
- `node --check hub/static/app.js` — **passed**
- `node --check tests/gui-smoke.cjs` — **passed**
- `node --check tests/gui-smoke-hub.cjs` — **passed** (file present at the final snapshot)
- `python3 agents/validate_team.py` — **VALID** (13 roles)
- `python3 -m unittest discover -s tests -p 'test_*.py'` — **Ran 385 tests in 461.553s — OK** (started 11:38 UTC)
- `NODE_PATH=/home/node/.openclaw/workspace/apps/dashboard/node_modules node tests/gui-smoke.cjs` — **passed**
  (all eleven tabs, stored-key form/prompt, Hub tab connection/list/localisation/upload/plan/install and
  partial-failure result; DOM/API smoke, not a browser render check)
- `NODE_PATH=/home/node/.openclaw/workspace/apps/dashboard/node_modules node tests/gui-smoke-hub.cjs` — **passed**
  (sign-in/rejected token, sessionStorage token, parsed table, raw localised detail, plan order/missing/cycle,
  read-only GET-only UI, sign-out and resume; 14 UI requests, 6 seeded mods)
- `python3 tools/make_release.py --check` — `VERSION 0.6.0`, required 90 / present 90,
  missing_required `[]`, missing_optional `[]`, include_count 92
- `git diff --check` — clean
- `docker compose config` / `docker build -f hub/Dockerfile -t tscmod-hub:0.6.0 .` — **not run:
  `docker` is not installed in this environment** (`/usr/bin/sh: 1: docker: not found`). Dockerfile/compose
  were inspected statically only; do not claim a successful image build.

## Verdict

**Head Developer gate: PASS — no Critical or High findings.**

Three **Medium** findings remain in error paths and one is HTTP protocol hygiene. F1 and F2 are the same
lifecycle problem seen from two sides; fixing F1/F2 before the release build is strongly recommended (it is a
small, testable change). F3 is a small server fix. The Low findings are safe to schedule, except F7 which is a
docs-reality correction the intern can make immediately. Security, UX, release and Client gates are still
pending in the sprint order.

## Ranked findings

### 1. Medium — An interrupted hub upload leaves a reserved record that blocks every retry

**Where:** `tscmod/server.py:374-390` (`create_mod`, then `upload_package`, with no recovery);
`hub/store.py:418-422` (duplicate SHA → 409); `hub/server.py:436-439` (no resume path from the client);
`tests/test_hub_server.py:556-576` (a failed upload explicitly keeps the reservation).

**Why:** `_hub_upload` first calls `POST /api/mods` (creating a `reserved` row keyed by SHA-256) and then
streams the package with `PUT /api/mods/{id}/package`. If the second step fails — connection drop, hub
restart, proxy timeout, wrong length, or a hash mismatch — the hub correctly keeps the `reserved` row
(`test_sha_mismatch_leaves_no_partial_file_and_keeps_reservation` asserts this). The manager then has no
path to retry it: the next upload of the same file calls `create_mod` again and the hub returns
`409 A package with the same SHA-256 already exists`. The hub has no delete/reset route, the hub UI is
read-only, and the manager does not look for an existing reserved record or use its `upload_url`.

**Consequence:** after one interrupted upload, that exact package cannot be uploaded again through the
product without manual DB surgery or modifying the file. This is a one-way dead end for the package.

**Reproduction (verified against an in-process hub):**
1. `POST /api/mods` with valid metadata for `Asset.zip` (no package PUT) → `201 {"id":1,...,"upload_url":"/api/mods/1/package"}`.
2. Simulate the failed PUT (drop the connection / return 500 / send a different body); the row remains `state:"reserved"`.
3. `POST /api/mods` with the same `sha256` → `409 {"error":"A package with the same SHA-256 already exists"}`.
4. `GET /api/mods` still lists the reserved row; no manager endpoint offers resume or delete.

**Fix:** make upload retryable. At minimum, on a create `409` (or before create) look up the existing mod by
SHA and, when its `state` is `reserved`, call `upload_package` on that id (a selected `upload_url` from
`GET /api/mods/{id}` is already available). Alternatively add a hub cleanup/delete for reserved rows, or make
`POST /api/mods` for an identical reserved SHA idempotently return the existing `{id, slug, upload_url}`
instead of 409. Add a regression test that fails the PUT once and retries through `/api/hub/upload`.

### 2. Medium — Plans treat reserved (metadata-only) packages as installable; installation starts and fails at download

**Where:** `hub/store.py:561-613` (`plan` checks only missing/cycle, never `state`);
`tscmod/server.py:511-553` (`_plan_entry` ignores the plan entry's `state`);
`tscmod/server.py:597-611` (install proceeds when `installable` is true);
`hub/static/app.js:467-468` (reserved note exists only in detail, not in the plan).

**Why:** `plan()` walks every row regardless of `state`. A reserved dependency (or a reserved selected mod)
is therefore reported with `installable:true`, `missing:[]`, `cycle:[]`. `_plan_entry` accepts the entry
(its filename/sha/size are valid) and `_hub_install` starts downloading; the hub's
`GET /api/mods/{id}/package` returns `404 Package not available`, and the request ends as a `failed` record
inside a `200` result instead of a pre-download `409`.

**Consequence:** combined with F1, an interrupted upload is not only stuck: any route that depends on it
can be "previewed" as installable and then fails part-way through an install. Even without F1, a user can
select a reserved mod in the Hub tab and start an install that must fail.

**Reproduction (verified against an in-process hub):**
1. `POST /api/mods` for `Asset.zip` (reserved, no PUT) → `201`.
2. `POST /api/mods` for `Route.zip` with `dependencies:["asset"]` → `201`.
3. `GET /api/mods/2/plan` → `200 {"installable":true,"mods":[{"state":"reserved",...},{"state":"reserved",...}],"missing":[],"cycle":[]}`.

**Fix:** have `plan()` mark the plan not installable when any ordered mod is not `ready` (for example a
`not_ready` list alongside `missing`/`cycle`, and include it in the UI message), and have `_hub_install`
reject any entry whose state is not `ready` with `409` before any download. Add a hub plan test and a
`test_hub_client` install test for a reserved dependency.

### 3. Medium — Unread request bodies on 401/404/409 desynchronise HTTP/1.1 keep-alive connections

**Where:** `hub/server.py:291-331` (`_dispatch`, `_require_auth`); `hub/server.py:436-439`
(`state != reserved` 409); `hub/server.py:354-356` (405 before reading a body); `hub/server.py:381`
(unknown API route 404 after auth).
Authentication (and several early errors) respond without consuming `Content-Length` bytes and without
setting `close_connection`. The server runs HTTP/1.1 (`protocol_version = "HTTP/1.1"`).

**Why / consequence:** the leftover body is read as the next request line on the same connection. A client
sharing a connection (or a reverse proxy reusing upstream connections) sees a spurious `501`/`400` after an
auth failure; if a proxy is in front, the unread body can be parsed as a second request, which is the
classic keep-alive desync pattern. Auth is still required on every routed request, so no token bypass was
demonstrated, but the connection state is wrong.

**Reproduction (verified):** on one `http.client.HTTPConnection`, send
`POST /api/mods` with a JSON body and no `Authorization` header → `401 Unauthorized`; then send
`GET /healthz` on the same connection → `501 Unsupported method` (the JSON bytes were parsed as the request
line) and the server closes the connection. The same pattern applies to a second `PUT` to an already-ready
mod (409) and to an authenticated POST to an unknown `/api/...` route.

**Fix:** in `_dispatch`, when an error is raised while a request body has not been read (auth failure,
404/405/409 before reading, etc.), either drain a bounded `Content-Length` or set `self.close_connection = True`
so the connection cannot be reused. Setting `close=True` on `ApiError` raised by `_require_auth` when
`Content-Length` is present is the smallest fix; add a one-connection regression test.

### 4. Low — `/api/hub/upload` runs under the global operation lock and its limits are looser than the hub's

**Where:** `tscmod/server.py:1358` (`self._with_store(handle)` uses `serialize=True`; `/api/hub/upload`
is handled at `1166-1169`); `tscmod/server.py:299,340,363` vs `hub/store.py:32-37`.

**Why:** `_hub_upload` hashes and streams a package (up to 2 GiB) while holding `operation_lock`, which all
local GET/POST handlers use; the whole local UI appears frozen for the duration of a large upload. Unlike
hub install, upload has no single-flight lock of its own. In addition the local caps differ from the hub's:
name 512 vs 200, version 128 vs 80, provider/product 256 vs 120, category 128 vs 60, localised 64 KiB vs
8192 chars. Long values pass local validation, the file is hashed, and the hub then rejects create with 400.

**Reproduction:** start a large `/api/hub/upload` with a slow/stub hub; `GET /api/state` blocks until the
upload completes. Submit a 300-character name or an 8 KiB+ localisation fragment; local endpoint accepts it
and the hub returns `400 Field ... too long`.

**Fix:** run `/api/hub/upload` with `serialize=False` and its own non-blocking upload lock (like
`hub_install_lock`), or at least do the hashing out of lock; align local validation limits with the hub
constants (share them from a small module or mirror exactly) and add a boundary test.

### 5. Low — A one-off key used during an update can still link the previously linked stored key

**Where:** `web/app.js:586` (`state.linkKeyId!=null ? ... : k.id===m.key_id`); `web/app.js:640`
(`state.linkKeyId=keyId` where `keyId` is `null` for a typed key); `web/app.js:235`
(`finish({password:v})` from the prompt); `preview` error path `619`.

**Why:** for an update, `renderPlan` uses `u.mod` as `m`, which carries the old `key_id`. A stored-key
preview sets `state.linkKeyId` to the id, but a one-off typed key (typed in the prompt or the one-off field)
leaves `state.linkKeyId = null`; the fallback then selects `m.key_id` in `#p-key`, and commit sends that
old key id. The S6-04 criterion says a one-off typed key "is not stored and links nothing". New installs
have no old `key_id`, so the existing smoke test does not catch the update path.

**Reproduction (DOM/code path):** install a mod with stored key A linked → `Begin update` → leave
**No stored key**, type a one-off key B in the prompt (or in the one-off field) → preview succeeds →
`#p-key` shows key A selected → commit payload contains `key_id:A`. Expected `key_id:null`.

**Fix:** track an explicit link choice (e.g. a sentinel `state.linkKeyChoice = 'none'` or numeric `0` after
any one-off preview) and have `renderPlan` select `None` when that choice is set, instead of falling back to
`m.key_id`; clear it on cancel/source change as today. Add the update-flow case to `tests/gui-smoke.cjs`.

### 6. Low — `_unique_slug` last-resort candidate exceeds the 64-character slug limit

**Where:** `hub/store.py:340-348` (`base[: MAX_SLUG - length - 1]` with `length=64`).

**Why:** for the last fallback (`length=64`), the slice is `base[:-1]`; with a 48-character base the
candidate is `47 + 1 + 64 = 112` characters, above `MAX_SLUG=64`. It needs four earlier collisions to reach,
so practically unreachable, but if reached it stores a slug that cannot be used as a dependency slug
(`validate_dependency_slug` rejects >64) and violates the schema expectation.

**Reproduction (verified by monkeypatching `_get_by_slug`):** `_unique_slug('a'*48, 'f'*64)` returns a
112-character slug once the 8/12/16/32 candidates are reported present.

**Fix:** clamp the prefix with `max(0, MAX_SLUG - length - 1)` and/or reduce the final hash length to fit
`MAX_SLUG`; assert `len(candidate) <= MAX_SLUG` before returning.

### 7. Low — README and hub/README still say `tests/gui-smoke-hub.cjs` is absent, although it now exists and passes

**Where:** `README.md:166-169`; `hub/README.md:381`; file now present at `tests/gui-smoke-hub.cjs`.

**Why:** both docs state the file is not present and instruct readers not to report the hub smoke as run.
The file landed at 11:48 UTC and `node tests/gui-smoke-hub.cjs` passed (14 UI requests, 6 seeded mods);
`tools/make_release.py --check` now reports `missing_optional: []`. Rule 11 (docs match reality) is violated
even though the code is fine.

**Reproduction:** `ls tests/gui-smoke-hub.cjs` exists; `node --check tests/gui-smoke-hub.cjs` passes;
`node tests/gui-smoke-hub.cjs` prints "hub UI smoke passed"; compare README lines.

**Fix:** replace the "not present" paragraphs with the actual command/result (and note linkedom/NODE_PATH),
and add `node --check tests/gui-smoke-hub.cjs` to the command list.

### 8. Low — Partial hub-install results leave unattempted mods as `"pending"`, which the UI paints as failed

**Where:** `tscmod/server.py:615-617` (records start `"pending"`); `tscmod/server.py:630-700` (failure
raises `InstallStop` before later records are updated); `web/app.js:388-394` (unknown status → `bad`).

**Why:** on the first download/commit failure, `_hub_install_summary(records)` returns later records with
`status:"pending"`. The API contract describes per-mod `installed`/`skipped`/`failed`; the UI's
`tone()` treats anything other than installed/skipped as `bad` and shows a red "pending" pill with no
detail, while the counts (`installed/skipped/failed`) exclude it.

**Reproduction:** make the second of two planned packages fail; response `result.mods` contains
`[installed, failed, pending]` (for a three-mod chain); the UI shows a red "pending" row and a summary
that does not mention it.

**Fix:** mark unattempted records `"not_attempted"` (or `"skipped"` with `reason:"Not started after an
earlier failure"`), include it in the summary/UI message, or return only processed records plus a
`stopped_at` marker. Update the UI tone/text and tests.

## Verified sound (spot checks)

- **Localisation:** required examples (`[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht`,
  `'t Hart van Nederland V2.0`, `[v1.2.3] Foo`, `Foo`, `V2.0`, `Village Line`), bracket/trailing
  forms, `en` → `en-*` → `english` precedence, German-only fallback, block parsing, malformed input safety
  and false-positive cases; manual probes matched the table; `tests/test_localisation.py` and
  `tests/test_sprint6_qa.py` pass.
- **Hub server:** bearer auth on every `/api/*`, public `/healthz` only `{ok:true}`, no CORS headers,
  `hmac.compare_digest`, token-free logs/errors, filename/traversal rejection, streamed hash/size upload
  with atomic rename, duplicate SHA, dependency-first/missing/cycle plans, restart persistence and no
  manager-DB imports; `tests/test_hub_server.py` passes.
- **Client hub:** URL validation (scheme/userinfo/query), same-origin redirect enforcement, JSON cap,
  upload/download streaming with SHA-256 and size checks, settings token redaction, `key_id` preview with
  no value in response/activity, install order/skip/stop-on-failure/temp cleanup; tests pass.
- **UI:** Hub tab token is password-only, never rendered back; sessionStorage only in hub UI; escaped
  server values; stored-key form/prompt mutual exclusion and `key_id`-only requests; `tests/gui-smoke.cjs`
  and `tests/gui-smoke-hub.cjs` pass.
- **Version/release surfaces:** `tscmod.__version__`, `APP_VERSION`, `HUB_VERSION`,
  `make_release.VERSION` are `0.6.0`; health endpoints report `0.6.0`; allowlist check clean.
- **Docker files (static only):** Dockerfile copies only `tscmod/__init__.py`,
  `tscmod/localisation.py`, `hub/` and static files; non-root uid/gid 568; healthcheck on `/healthz`;
  compose publishes `${TSCMM_HUB_PORT:-8088}:8080`, mounts `${TSCMM_HUB_DATA:-./hub-data}:/data`, defaults
  `restart: unless-stopped`; `.dockerignore` excludes DBs/packages/caches/secrets. Runtime build not verified.

## Open risks / unverified checks

- **Docker build/compose:** not run (no Docker binary); image build, non-root volume permissions and the
  container healthcheck remain unverified. The release engineer must record the exact skipped command and
  must not claim a successful build.
- **TrueNAS/HexOS:** no live dataset, uid/gid ownership, reboot persistence or WAL-on-dataset test.
- **Browser/UX:** DOM smokes only; no real browser render, focus/contrast or narrow-layout check; UX gate pending.
- **Real packages:** no real encrypted package with a stored key, real dependency chain or large upload;
  all tests use synthetic fixtures/stubs.
- **Windows/local app flows:** not exercised in this environment.
- **Security review:** token/auth/upload/SQLite/SSRF/redirects/key redaction still need `SECURITY-08.md`;
  this review did not replace it.
