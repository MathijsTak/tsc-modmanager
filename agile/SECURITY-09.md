# Sprint 6 — Security recheck — Low fixes F1/F2 and spot checks

**Role:** `security_reviewer`
**Sprint/build:** Sprint 6 (v0.6.0), uncommitted working tree — no build id or release zip yet.
**Date:** 2026-12-26
**Scope reviewed:** `hub/server.py`, `hub/store.py`, `hub/.env.example`, `tscmod/server.py`, `tscmod/hub.py`,
`tests/test_hub_server.py`, `tests/test_key_selection.py`, `tests/test_hub_client.py`, `tests/test_sprint6_qa.py`,
`tools/make_release.py`; the earlier findings in `agile/SECURITY-08.md`.
**Write scope:** `agile/SECURITY-09.md` only. No production code, tests or other agile files were modified.

**Verdict:** **PASS on the requested Sprint 6 Low fixes — no Critical, High or Medium finding.** SECURITY-08
finding **F1** (the `.env.example` placeholder token started the hub) is fixed and exercised; **F2**'s reported
desync (an early `401`/`409`/`404`/`405` rejection with an unread request body leaving the HTTP/1.1 connection
usable) is fixed and exercised. The token/key redaction, upload and plan controls were spot-checked again and
remain green.

One **Low** residual in the same family as F2 was not part of the applied fix: ambiguous request framing
(`Transfer-Encoding` + `Content-Length`, or duplicate `Content-Length`) is still accepted and can still
desynchronise the connection (new **F2b** below). Three earlier Lows (**F3**, **F4**, **F5**) are untouched, and
the Info observations from SECURITY-08 remain open. None is a gate blocker under the "no open Critical/High" rule.
**Security gate: PASS.**

**Reviewed revision:** working tree at 2026-12-26 12:25 UTC. `hub/server.py` and `hub/store.py` changed since
SECURITY-08; `tscmod/server.py` and `tscmod/hub.py` are byte-identical to the versions SECURITY-08 reviewed, so
findings in those files are unchanged. Other roles were editing concurrently; re-run the suite on the final
integration tree before tagging.

| File | SHA-256 (first 16) | vs SECURITY-08 |
|---|---|---|
| `hub/server.py` | `9d47d5b902598ee7` | changed (F1/F2 fix) |
| `hub/store.py` | `ec746472d1b07286` | changed (plan cycle selection) |
| `hub/.env.example` | `a51f0be84557819e` | unchanged |
| `tscmod/server.py` | `01f278cfc379ab7e` | unchanged |
| `tscmod/hub.py` | `81b7e0ab223e92f8` | unchanged |
| `tools/make_release.py` | `75c96a4e521072a9` | unchanged |
| `tests/test_hub_server.py` | `2fc3e03d838e0c35` | changed (new F1/F2 tests) |

---

## Commands run

| Command | Result |
|---|---|
| `python3 -m unittest tests.test_hub_server -v` | **Ran 57 tests in 15.225s — OK** (includes `KeepAliveHygieneTests` and the placeholder-token test) |
| `python3 -m unittest tests.test_key_selection tests.test_hub_client` | **Ran 37 tests in 61.099s — OK** |
| `python3 -m unittest tests.test_sprint6_qa` | **Ran 29 tests in 29.660s — OK** |
| `python3 -m compileall -q tscmod hub app.py` | **OK** |
| `node --check web/app.js` / `node --check hub/static/app.js` | **OK** / **OK** |
| `python3 agents/validate_team.py` | **VALID** |
| `python3 tools/make_release.py --check` | **`missing_required: []`, `missing_optional: []`, 95 include entries, no forbidden entry** |
| `docker compose config` / `docker build` | **Not run — `docker: not found`** (same environment limit as SECURITY-08) |
| `node tests/gui-smoke.cjs` / `node tests/gui-smoke-hub.cjs` | **Not run — `linkedom` missing** (same limit as SECURITY-08) |
| Ad-hoc probe `/tmp/sec09_probe.py` | F1/F2 behaviour and residual framing shapes; results below. No repository files touched. |

---

## Requested fixes

### F1 — placeholder token — **FIXED / CLOSED**

`hub/server.py:_validate_token` now rejects any token whose stripped lowercase form starts with `replace-with`
before the length check, with the plain `ConfigError` "TSCMM_HUB_TOKEN is still the placeholder from
hub/.env.example; generate a real token with openssl rand -hex 32". The value is not echoed.

- Test `ConfigurationTests.test_placeholder_token_from_env_example_is_refused` reads the real value from
  `hub/.env.example`, asserts startup is refused for it, for an uppercase `REPLACE-WITH-…` value and via the
  `TSCMM_HUB_TOKEN` environment, and asserts the value is absent from the error. Passes.
- Ad-hoc probe: the exact `.env.example` value (42 chars), an uppercase variant and a spaced variant were all
  refused with the placeholder message; a normal 32-char random token was still accepted.

### F2 — early-error keep-alive — **FIXED / CLOSED for the reported desync**

`hub/server.py` now tracks `_body_consumed` per request; `_has_unread_body()` reports an unread body when
`Transfer-Encoding` is present or a positive/unparseable `Content-Length` was not read;
`_send_api_error()` adds `Connection: close` and sets `close_connection` whenever an `ApiError` is raised with
an unread body; `_dispatch()` has a `finally` that also closes the connection if a body was left unread. The
JSON and package readers set `_body_consumed` only after the full body is read and raise `close=True` on
incomplete/oversize/mismatched lengths.

- New `KeepAliveHygieneTests` (4 tests) cover: unauthenticated POST + pipelined GET on one socket; sequential
  requests after a 401 on one `http.client` connection; 409/404/405 with a body; and a 400 after the body was
  read keeping the connection reusable. All pass.
- Ad-hoc raw-socket probe:
  - `POST /api/mods` without a token, 21-byte body, then `GET /healthz` on the same socket → exactly **one**
    response `401 Unauthorized` with `Connection: close`; no `501`, no second response, no token echo.
  - A second `PUT` of an already-ready package with a body, followed by `GET /healthz` → exactly **one**
    response `409 Conflict` with `Connection: close`; no `501`.
  - The body-consumed error test still keeps the connection alive (no `Connection: close`).
- Scope note: the fix closes before parsing the next request rather than draining the unread body. That is
  sufficient for the reproduced probe and for a reverse proxy that honours `Connection: close`.

### F2b (new) — ambiguous request framing still accepted — **OPEN, Low**

**Where:** `hub/server.py:_dispatch` / `_read_json` / `_handle_upload_package` — no rejection of
`Transfer-Encoding` together with `Content-Length`, or of duplicate/comma-separated `Content-Length` values.
**Issue:** the F2 fix recommended also rejecting these with `400` and closing. That part was not applied. Both
shapes still let the server and a forwarding proxy disagree on where the request ends:
- Probe `POST /api/mods` with `Transfer-Encoding: chunked` **and** `Content-Length: 2`, body `{}` followed by a
  pipelined `GET /healthz`: the server read the 2-byte body, answered `400` (missing filename), then parsed the
  pipelined GET and answered `200` — **two responses, connection stayed open**. A proxy that honours
  `Transfer-Encoding` would treat that byte stream as one request.
- Probe with `Content-Length: 0` followed by `Content-Length: 2`, body `{}` + pipelined GET: first a `400`,
  then `501 Unsupported method ('{…')` from the unread body being parsed as the next request line.
**Why Low:** requires a token-holding or upstream client plus a forwarding proxy that does not normalise/reject
these headers; the hub is a single-shared-token, single-operator LAN service and all state-changing routes still
require the bearer token. It is the residual half of the classic request-smuggling shape F2 described.
**Fix:** at the start of `_dispatch`, reject with `400` and `close=True` if `Transfer-Encoding` is present, or
if `len(self.headers.get_all("Content-Length") or []) != 1`, or a single value contains a comma; add raw-socket
tests mirroring the two probes. (Alternatively, if chunked bodies are out of scope, explicitly refuse every
`Transfer-Encoding` request.)

---

## Spot checks — still PASS

### Token and key redaction — PASS

- Auth matrix re-probed: no header / wrong bearer / `Basic …` / `?token=<correct>` → all `401`
  `{"ok":false,"error":"Unauthorized"}` with no token echo; `GET /healthz` → only `{"ok":true}`. `_require_auth`
  still uses `hmac.compare_digest`, header-only bearer, no query-string token, no CORS.
- `tests.test_key_selection` and the settings/redaction tests in `tests.test_hub_client` pass: `hub_token` is
  replaced by `hub_token_set` in state/settings/export; blank keeps the stored token, `hub_token_clear` clears,
  both together → `400`; activity logs key names only. `tests.test_sprint6_qa` token-log/error/body and
  stored-key preview tests pass.
- `tscmod/server.py` and `tscmod/hub.py` are unchanged from the SHA-256 values SECURITY-08 reviewed, so the
  `_preview_key` server-side resolution, no-value-in-response/activity contract and `_hub_install`
  `_redact_secret` wrapping are as verified there.

### Upload path — PASS

- `tests.test_hub_server` `UploadVerificationTests` (6 tests) and `ModLifecycleTests` pass: filename
  traversal/reserved/extension rejection, duplicate SHA, oversize 413, exact `Content-Length` requirement,
  shorter-body cleanup, SHA-256 mismatch leaving no partial file and keeping the reservation, successful
  create → upload → list → download.
- Ad-hoc probe: reserve 201 → upload 200 → duplicate ready upload 409 (with clean connection close).

### Dependency plan — PASS

- `tests.test_hub_server.DependencyPlanTests` (9 tests) and `tests.test_sprint6_qa` plan tests pass:
  dependency-first ordering with selected last, deduplication, missing dependencies, selected/dependency
  reserved state, slug references, self-dependency rejected, 2- and 3-mod cycles reported.
- `hub/store.py` now keeps the shortest cycle when several are found (the `candidate`/`len` comparison in
  `plan.visit`); this is an improvement over SECURITY-08 and introduces no new input handling or output fields.
  F7's recursive DFS depth remains an Info note.

### Static / hygiene — PASS

- Only `hmac.compare_digest` compares the hub token; no new subprocess/eval/exec in `hub/`.
- `tools/make_release.py --check`: no missing required/optional entries, 95 include entries, no forbidden entry.
- `compileall` and both `node --check` runs pass; team manifest validates.

---

## Findings status

| ID | Severity | Status | Summary |
|---|---|---|---|
| F1 | Low | **Closed** | Placeholder token from `hub/.env.example` (and `replace-with*` generally) is refused at startup without echo. |
| F2 | Low | **Closed (reported case)** | Early API errors with an unread body now send `Connection: close` and the connection is closed; pipelined bytes are not parsed as a request. |
| F2b | Low | **Open (new)** | `Transfer-Encoding` + `Content-Length` and duplicate `Content-Length` are not rejected; both reproduced as desync shapes. |
| F3 | Low | **Open (unchanged)** | `/api/install/preview` still lacks the `_redact_secret` wrapper and raw-traceback suppression used by hub install (`tscmod/server.py` unchanged). |
| F4 | Low | **Open (unchanged)** | Hub install still runs outside the global `operation_lock` (docstring says deliberate); interleaving with other mutating requests remains possible. |
| F5 | Low | **Open (unchanged)** | `HubStore` still does not explicitly `chmod` the data dir, `packages/`, `.tmp/` or `hub.db`; this host happened to create them `0770`, typical hosts will use `0755`/`0644`. |
| F6 | Info | Open (unchanged) | Pre-existing 7-Zip `-p<password>` argv exposure under the same-user threat model. |
| F7 | Info | Open (unchanged) | `plan()` still uses unbounded recursive DFS; a very deep dependency chain can raise `RecursionError` (generic 500, no crash/leak). Cycle reporting now picks the shortest cycle. |
| F8 | Info | Open (unchanged) | `Server` version header, HSTS over plain HTTP, 16-char minimum token (docs recommend `openssl rand -hex 32`). |
| F9 | Info | Open (unchanged) | `finalize_package` renames before the DB `UPDATE`; a failed update can orphan a correctly named package file. |
| F10 | Info | Open (unchanged) | Pre-existing `/api/keys/{id}` "Copy linked key" endpoint returns one key value to the local browser on request; Hub flows never call it. |
| F11 | Info | Open (unchanged) | Unbounded threads and no rate/quota limiting on the hub. |

**Release gate:** security **PASS** — the two Sprint 6 Low fixes requested for this recheck are verified, no
Critical/High/Medium is open. Remaining security follow-ups are Low: **F2b** (recommended next if the hub is
exposed through a reverse proxy), then F3, F4, F5.

## Unverified / out of scope

- Docker is unavailable here (`docker: not found`); `docker compose config`/`docker build` and live
  TrueNAS/HexOS dataset ownership/reboot behaviour remain unverified, as in SECURITY-08.
- `linkedom` is missing, so the GUI smoke tests did not run; the UI trees are unchanged since SECURITY-08 and
  its static review applies.
- Real encrypted packages with a stored key via a real 7-Zip binary, real dependency chains on a NAS volume and
  Windows-specific flows remain out of scope for this recheck.
