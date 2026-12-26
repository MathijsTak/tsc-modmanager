# Sprint 6 — Security review — central hub, bearer token, uploads, stored keys

**Role:** `security_reviewer`
**Sprint/build:** Sprint 6 (v0.6.0), uncommitted working tree — no build id or release zip yet.
**Date:** 2026-12-26
**Scope reviewed:** `agile/SPRINT-06.md`; `hub/server.py`, `hub/store.py`, `hub/__init__.py`, `hub/Dockerfile`,
`hub/.env.example`, `hub/static/index.html`, `hub/static/app.js`; `tscmod/hub.py`, `tscmod/server.py` (settings
redaction, `/api/hub/*`, `/api/install/preview` `key_id`, `/api/install/commit`, `/api/export`, `/api/state`),
`tscmod/store.py`, `tscmod/installer.py` / `tscmod/containers.py` (secret handling on the called paths),
`docker-compose.yml`, `.dockerignore`, `.gitignore`, `tools/make_release.py`, `README.md`, `hub/README.md`,
`web/app.js` / `web/index.html` (Hub tab, stored-key selectors), `tests/test_hub_server.py`,
`tests/test_hub_client.py`, `tests/test_key_selection.py`, `tests/test_sprint6_qa.py`.
**Write scope:** `agile/SECURITY-08.md` only. No production code, tests or other agile files were modified.

**Verdict:** **PASS on the security scope — no Critical, High or Medium finding.** Every requested control is
present and was exercised: bearer-only auth with constant-time compare and no token echo; redaction across
state/settings/export/activity/logs/errors; basename-only filenames with traversal rejection; streamed uploads
verified by size + SHA-256 before an atomic rename; parameterized SQL everywhere; dependency cycles reported and
self-dependencies refused; same-origin-only redirects and URL validation on the client; hub install into a private
temp dir with checksum verification and cleanup; stored keys resolved server-side with no value in any response,
log or activity entry; a separate, non-root, token-required container that never contains a DB, package or `.env`.
Five **Low** and six **Info** observations remain below; none is a gate blocker under the "no open Critical/High"
rule. Release gate: **security PASS**; remaining release conditions are non-security (Docker is unavailable here,
the GUI smoke tests need `linkedom`, and the live TrueNAS/HexOS checks are unverified).

**Reviewed revision:** uncommitted working tree at 2026-12-26 11:55 UTC. Other roles were editing concurrently
(`README.md`, `hub/README.md`, `tests/gui-smoke-hub.cjs` appeared during the review); the hashes below are the
exact files exercised by the commands in this report. Re-run the suite on the final integration tree before
tagging.

| File | SHA-256 (first 16) |
|---|---|
| `hub/server.py` | `c8d268c64c019c01` |
| `hub/store.py` | `c7dc8901a4348643` |
| `hub/static/app.js` | `da3c654ce7b05288` |
| `hub/Dockerfile` | `d06f7fd70f9ee8b9` |
| `docker-compose.yml` | `b072ae30f8d39327` |
| `tscmod/hub.py` | `81b7e0ab223e92f8` |
| `tscmod/server.py` | `01f278cfc379ab7e` |
| `tools/make_release.py` | `75c96a4e521072a9` |
| `README.md` | `b216e21544c3267a` |
| `hub/README.md` | `cfb32d3d869b6eb3` |

**Threat-model note (unchanged):** the local manager is a user-writable Python tree on the operator's own
machine; a same-user process can read the SQLite DB, the hub token setting and stored license keys. The hub is a
separate service protected by one shared bearer token over plain HTTP; transport confidentiality relies on a
trusted LAN/VPN or a TLS-terminating reverse proxy (documented in both READMEs). The hub never opens or migrates
the manager DB.

---

## Commands run

| Command | Result |
|---|---|
| `python3 -m unittest tests.test_hub_server tests.test_hub_client tests.test_key_selection tests.test_localisation` | **Ran 132 tests in 88.550s — OK** |
| `python3 -m unittest tests.test_sprint6_qa` | **Ran 29 tests in 46.096s — OK** |
| `python3 -m unittest discover -s tests -p 'test_*.py'` | **Ran 385 tests in 516.434s — OK** (baseline 224 kept green; log `/tmp/fullsuite.log`) |
| `python3 -m compileall -q tscmod hub app.py` | **OK** |
| `node --check web/app.js` / `node --check hub/static/app.js` | **OK** / **OK** |
| `python3 agents/validate_team.py` | **VALID** |
| `python3 tools/make_release.py --check` | **90/90 required present, 92 include entries, no forbidden entry** (optional `hub/README.md`, `tests/gui-smoke-hub.cjs` now present) |
| `docker compose config` / `docker build` | **Not run — `docker: not found`** in this environment. Compose YAML was reviewed statically only; record as unverified. |
| `node tests/gui-smoke.cjs` / `node tests/gui-smoke-hub.cjs` | **Not run — `Cannot find module 'linkedom'`** (same environment limitation as SECURITY-06/07). The UI code was reviewed statically. |
| Ad-hoc hub probes (auth matrix, traversal filenames, SHA/size, logs, on-disk token scan) | See "Ad-hoc probes" below — all passed. |
| Ad-hoc client probes (redirects, URL validation, error-body scrub, checksum mismatch) | See "Ad-hoc probes" below — all passed. |
| Ad-hoc keep-alive desync probe (401/409 before reading a request body) | Reproduced the Low finding F2 (below). |

**Static checks:** only `hmac.compare_digest` compares the bearer token; no `subprocess`, `os.system`, `eval`,
`exec` or `popen` in `hub/`; hub imports only stdlib plus `tscmod.localisation` (no `tscmod.store/config/installer/
server`); all SQL in `hub/store.py` and `tscmod/store.py` uses `?` placeholders (the only dynamic SQL builds
column names from hard-coded whitelists); no `console.*`/`localStorage`/`sessionStorage` of the token in
`web/app.js`, and the hub UI uses `sessionStorage` only; no 32+ hex token-like string committed in docs, tests or
code; no `*.db`, `hub-data/` or `.env` in the tree; `tests/fixtures` contains only synthetic localisation text.

---

## Ad-hoc probes

**Hub server** (`hub.server.create_server`, temp data dir, 32-char token):

- `GET /api/mods` with no token, an empty bearer, `Basic …`, a wrong bearer, and `?token=<correct>` → all **401
  `{"ok":false,"error":"Unauthorized"}`**, no token echo, no `Access-Control-Allow-Origin`. `OPTIONS /api/mods`
  → 401. `GET /healthz` → 200 `{"ok":true}` only. `GET /api/health` with the token → `{ok, version:"0.6.0",
  mods, packages}` (no paths). `/api` and unknown routes require auth too.
- Traversal: `/api/mods/../..//etc/passwd`, `/api/%2e%2e/%2e%2e/etc/passwd`, `/../hub.db`, `/%2e%2e/hub.db` → all
  **404**. `/` and `/app.js` served with `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, restrictive CSP, no CORS header.
- Filenames rejected with 400: `../evil.zip`, `..\evil.zip`, `/abs.zip`, `sub/evil.zip`, `CON.zip`, `evil.txt`,
  ` evil.zip`, `evil.zip.`, `.zip`, `evil..zip`, 184-char name. `ok.zip` accepted.
- Create → upload with wrong bytes → **400 `SHA-256 mismatch`** (no partial file left), correct upload → 200,
  download → 5 bytes with `X-Content-SHA256` and `Content-Disposition: attachment; filename="ok.zip"`; second
  upload → 409; duplicate SHA → 409; slug collision → `widget-486ea462`.
- With hub logging at DEBUG, the full log contained only `method path` (query stripped) lines; the token was
  absent. Scanning every file under the data dir found no token. `Server: TSCModHub/0.6.0` (no Python version).

**Hub client** (`tscmod.hub.HubClient` against stub servers):

- URL validation: userinfo, query, fragment, non-http(s), invalid port, spaces rejected; `http://h`, `https://…/x/`
  (trailing slash stripped), IPv6 normalised. `http://h/%2e%2e` is preserved (harmless; see I2).
- Cross-origin redirect and a userinfo redirect were refused with plain messages; the target server received **no
  request** and no token. A same-origin redirect is followed.
- An error body echoing the token came back as `bad token [redacted]`. JSON cap enforced by `MAX_JSON_BYTES`.
- Download with a mismatched advertised SHA-256 was refused and left neither the destination nor the `.part` file.

**Keep-alive desync (F2):** an unauthenticated `POST /api/mods` with `Content-Length` + body, followed on the same
socket by `GET /healthz`, got the 401 and then a second response `501 Unsupported method ('…')` because the unread
body was parsed as the next request. No token or cross-user data is involved; see F2.

---

## Requested controls — verified

### 1. Bearer token handling and redaction — PASS

- **Server auth:** every `/api/*` request goes through `_require_auth` (`hub/server.py`), header `Authorization:
  Bearer <token>` only, scheme case-insensitive, `hmac.compare_digest` on bytes, `401` with a fixed message and
  `WWW-Authenticate`; `_validate_token` refuses missing/short (<16)/whitespace/control tokens at startup with a
  plain `ConfigError` and never echoes the value. Tokens are never read from query strings; `log_message` logs
  only method + path up to 200 chars with the query stripped, and `log_error` discards arguments. No CORS headers;
  `OPTIONS` on API paths is 401.
- **Client:** `HubClient` attaches `Authorization: Bearer` on every request, never puts the token in a URL
  (`validate_base_url` rejects userinfo/query/fragment), scrubs its own token from error text, and refuses redirects
  that leave the origin. `_http_error` reads at most 4 KiB of error body and scrubs it.
- **Redaction in the local manager:** `hub_token` is removed from `_public_settings` and replaced by
  `hub_token_set`; `/api/state`, `/api/settings`, `/api/settings` POST response, and `/api/export`
  (`include_keys=False`, the only caller) therefore carry no value. `POST /api/settings` accepts a non-empty token
  (blank keeps, `hub_token_clear` clears, both → 400), and `settings.update` activity logs key **names** only.
  `_hub_upload` logs `filename (size bytes) -> hub mod N` only; `_log_hub_install` logs name/version/status/id.
  Tests assert the token is absent from `/api/state`, `/api/settings`, `/api/export`, activity and every hub error.
- **Browser UIs:** hub UI keeps the token in tab `sessionStorage` and memory only, clears the input after sign-in
  and on sign-out, sends it only as a header, uses `credentials:'omit'`, `redirect:'error'`, `redact()`s API error
  text, and never touches `location`/`history`/`console`. The local Hub tab stores it via the local backend only
  and shows `token stored (never shown)`; the field is `type=password` and cleared after save.
- **Policy:** state/settings/export/logs/errors hold no token; hub token exists in `.env` (compose env), the local
  settings table and, per the sprint requirement, the hub UI's `sessionStorage`.

### 2. Upload path, filename, size, SHA, atomicity, traversal, SQL — PASS

- `validate_filename` (hub) enforces a basename, rejects `..`, `/`, `\`, control chars, leading whitespace/trailing
  dot, hidden files, reserved Windows device names, extension allowlist `.zip .rwp .rpk .rdp .exe .7z .rar`, and a
  180-char cap; metadata strings are capped and control-character free. Upload metadata and package bytes are
  separate requests; `finalize_package` re-checks size and SHA, derives `package_rel = <sha[:2]>/<sha><ext>` and
  `os.replace`s from `packages/.tmp` (same filesystem) before marking `ready` transactionally.
- `_handle_upload_package` requires `Content-Length`, rejects > limit (413) and a mismatch with the reserved size
  (400), streams in 1 MiB chunks into a `mkstemp` file (chmod 0600), hashes while writing, fsyncs, verifies, and
  unlinks the temp on every failure path (confirmed: SHA mismatch leaves no partial and keeps `reserved`; tests
  cover shorter bodies, oversize and length mismatch). Only one upload can finalize a reservation (`UPDATE … WHERE
  state='reserved'` rowcount check).
- Download resolves `packages/<package_rel>` with `resolve()` + `relative_to(packages_root)` and serves only ready
  records; `_safe_disposition` strips quotes/backslashes/semicolons and adds an RFC 5987 `filename*` for non-ASCII.
- Static serving resolves under `hub/static` with `relative_to`; `_has_bad_path` rejects `.`/`..` segments,
  backslashes and control chars both before and after percent-decoding.
- **SQL:** `hub/store.py` and `tscmod/store.py` use literal SQL with `?` parameters; the only string-built SQL is
  `tscmod/store.py` insert/update column lists restricted to a hard-coded whitelist. No f-string or `%` value
  interpolation was found.

### 3. Dependency cycles and plan — PASS

- Self-dependency is rejected at create (`slug in dependencies` → 400); unresolved slugs are accepted and reported
  `missing`; two- and three-mod cycles are reported in `cycle` with `installable:false`; traversal deduplicates and
  returns dependencies first with the selected mod last. Tests cover all of these plus cycle-via-slug.
- Client install rejects missing/cycle with 409 before any download and validates that the plan ends with the
  selected id and lists each id once (`_plan_entry`, `_hub_install`).

### 4. Hub install temp dir, hash/SHA verification, cleanup — PASS

- `_hub_install` creates a `0700` temp dir under the system temp root, downloads every needed package there, passes
  `expected_sha256` and `max_bytes` to `HubClient.download_package` (which verifies the advertised checksum and
  enforces the declared size), re-checks size and SHA against the plan, skips packages whose SHA already matches an
  installed mod's `source_sha256`, analyses and commits in plan order, stops at the first failure, reports per-mod
  results, and `shutil.rmtree`s the temp dir in `finally`. One install at a time (`hub_install_lock`, 409); Fresh
  reset returns 409 while an install is in flight. Hub-supplied metadata/packages are never executed by the hub;
  a hub `.exe` that would need `run_and_capture` fails closed because the hub path never sets `run_confirmed`.

### 5. SSRF / redirects / cross-origin — PASS

- The hub URL is operator-configured in the local app (loopback-only API) and validated to http/https, no userinfo,
  no query/fragment; the client builder refuses non-same-origin redirects and URL credentials (probe: target got
  zero requests). Download requires a checksum (advertised or expected), refuses a mismatch, enforces a byte cap and
  deletes the `.part` on any failure. The hub UI uses `redirect:'error'` and `connect-src 'self'`.
- The local API itself is loopback-bound (`serve` refuses non-`127.0.0.1`), requires `Host: 127.0.0.1:<port>` and
  `X-TSC-Local: 1`, and checks `Origin`/`Sec-Fetch-Site`, so a web page cannot drive it. Hub responses carry no CORS
  headers and `OPTIONS` is 401.

### 6. Stored license-key selection (`key_id`) — PASS

- `/api/install/preview` accepts `key_id` or `password` exclusively (both → 400; unknown/empty/non-integer/negative →
  400; empty `key_id` treated as absent), resolves `store.get_key(key_id)["value"]` and passes it only as
  `overrides["password"]` to `installer.analyze`. `installer.analyze` does not persist overrides or the password in
  `plan.json`; the response contains `key_id` (an integer) and no value; the "used only to read this package"
  warning remains. Tests capture stdout/stderr, response JSON and activity for both key sources; the key snapshot
  is unchanged. `/api/install/commit` keeps its link behaviour; the hub install path resolves a stored key the same
  way, redacts download/install exception text with `_redact_secret`, and logs only names/ids.
- `/api/keys` remains value-free; the only value-returning endpoint is the pre-existing `/api/keys/{id}` used by
  "Copy linked key" (see F10). The Hub flows never request it. UI selectors render labels/sections only and send one
  of `key_id` / `password`; the prompt resolves a choice and retries once.
- **On disk / in memory:** the key value stays in the local manager SQLite (`Store` opens it 0600; the data dir is
  0700) and in process memory for the analyse call; it is not written to `plan.json`, the hub DB, a temp file, the
  response, the activity table or the log. The hub never receives it (the hub install resolves it locally and only
  hands the bytes to the local installer). See F6 for the pre-existing 7-Zip argv caveat.

### 7. Hub local API boundaries — PASS

- The hub package imports only stdlib + `tscmod.localisation`; it never imports or opens the manager store, config or
  installer. Its DB lives under `TSCMM_HUB_DATA_DIR` (`hub.db`, `packages/`); a QA test asserts the manager DB is
  untouched. The manager reaches the hub only through `HubClient` (`tscmod/hub.py`).

### 8. Docker / compose / secrets — PASS (static; Docker unavailable)

- `hub/Dockerfile`: `python:3.12-slim`, creates uid/gid 568 `hub`, `chown 568:568 /data` (`0770`), explicit copies
  of `hub/` plus only `tscmod/__init__.py` and `tscmod/localisation.py`, `PYTHONDONTWRITEBYTECODE=1`, `USER hub`,
  `EXPOSE 8080`, `/healthz` healthcheck, `CMD python -m hub.server`. No DB, package, `.git`, `inspect/`, key or
  `.env` is copied.
- `docker-compose.yml`: required `TSCMM_HUB_TOKEN` (`${…:?}`), `user: ${PUID:-568}:${PGID:-568}`, volume
  `${TSCMM_HUB_DATA:-./hub-data}:/data`, `restart: unless-stopped`, `no-new-privileges:true`, healthcheck, host port
  configurable. `hub/.env.example` holds placeholders only (no token committed); `.dockerignore` excludes `.git/`,
  `dist/`, `inspect/`, caches, `*.db`, `hub-data/`, `data/`, `.env*` (incl. `hub/.env.example`), tests, web, agile,
  tools, agents and archives; `.gitignore` adds `hub-data/`, `.env`. The release allowlist has no DB/package/env
  entry and the audit rejects them (check: 90/90 present, 92 entries). The README/hub README document token
  generation (`openssl rand -hex 32`), the dataset/`chown` step, plain-HTTP/LAN limits, reverse-proxy TLS, and that
  backups/archives contain private packages and plaintext secrets.

---

## Findings

### F1 — Low — the `.env.example` placeholder passes token validation

**Where:** `hub/server.py:_validate_token`; `hub/.env.example:10` (`TSCMM_HUB_TOKEN=replace-with-output-of-openssl-rand-hex-32`).
**Issue:** the placeholder is 42 printable characters, so a copy of `.env.example` to `.env` that is not edited
starts the hub with a **publicly known bearer token** (and compose publishes the port on all interfaces by
default). Anyone on the LAN could then list/download/upload packages through the API.
**Why Low:** both the example and the README tell the operator to replace it, compose refuses an unset variable,
and the value is self-describing, so it requires the operator to skip a documented step. It is still a default
credential.
**Fix:** reject the known placeholder (and values starting with `replace-with-`) in `_validate_token` with the
existing plain `ConfigError`, and add one test asserting startup fails for the example value. Optionally document
`TSCMM_HUB_TOKEN` length ≥ 32.

### F2 — Low — API rejections before the body is read leave the HTTP/1.1 connection desynchronised

**Where:** `hub/server.py:_dispatch` / `_require_auth` / `_route_api` (`405`, `409` on already-ready package,
`404`); `BaseHTTPRequestHandler.protocol_version = "HTTP/1.1"`.
**Issue:** when a request with a body is rejected before that body is consumed (auth 401, method 405, already
uploaded 409), the response has no `Connection: close`; the unread body is then parsed as the next request line.
Reproduced: unauthenticated `POST /api/mods` + body, then `GET /healthz` on the same socket produced
`401` followed by `501 Unsupported method ('<start of body>…')`. There is no token or cross-user data involved,
and every state-changing API still needs the bearer token, but when the hub is placed behind a connection-reusing
TLS reverse proxy (the documented recommendation) this is the classic request-smuggling / desync shape. The server
also does not reject duplicate `Content-Length` or a `Transfer-Encoding` header.
**Fix:** track whether the body was consumed; on any `ApiError` raised while `Content-Length > 0` and unread, set
`close=True` (send `Connection: close`), or drain the declared body with a small cap. Reject requests carrying
both `Transfer-Encoding` and `Content-Length` or duplicate `Content-Length` with `400` and close. Add a raw-socket
test that sends a rejected POST plus a pipelined request and asserts the second bytes are not interpreted as a
request.

### F3 — Low — local preview error path lacks the secret-redaction safety net used by hub install

**Where:** `tscmod/server.py:/api/install/preview` handler and `_run_with_store`.
**Issue:** `_preview_key` puts the resolved stored key into `overrides["password"]` and `analyze` can raise;
`_run_with_store` returns `str(exc)` for `ValueError`/`KeyError` and prints a traceback (message only) for
unexpected exceptions. Current `installer`/`containers` messages are constants and were verified not to include
the password, so **no leak was demonstrated**, but unlike `_hub_install` there is no `_redact_secret(..., secret)`
wrap here; a future extractor message that echoed an argument would reach the browser response and console.
**Fix:** resolve the secret once in the preview handler, then wrap `analyze` in
`try/except Exception as exc: raise ApiError(_redact_secret(str(exc), secret)) …` and avoid printing the raw
traceback for the preview route. Add a test with a stub analyzer that raises `ValueError("bad " + key)`.

### F4 — Low — hub install bypasses the global operation lock

**Where:** `tscmod/server.py:_handle_hub_install` (deliberately not under `operation_lock`).
**Issue:** a hub install can interleave with other mutating local requests that do take `operation_lock`
(uninstall, verify, key add/delete, settings changes, install commit). Fresh reset is guarded by
`hub_install_in_flight`, and `commit` re-validates the RailWorks root, so no path escape or secret leak was found;
the risk is inconsistent file/mod tracking when the operator triggers two mutating actions at once.
**Fix:** either acquire `operation_lock` for the duration (reads would wait, as they already do for installs), or
add a "mutation in progress" guard that returns 409 for the other mutating endpoints while `hub_install_in_flight`
is set (mirroring the Fresh reset guard).

### F5 — Low — hub data directory and `hub.db` are not explicitly restricted

**Where:** `hub/store.py:HubStore.__init__`.
**Issue:** `data_dir`, `packages/` and `hub.db` are created with the process umask (typically `0755`/`0644` in the
image); only upload temp files are explicitly `0600`. The hub DB stores no token or license key (verified in the
probe: no token in any file), but it holds mod metadata/filenames and `packages/` holds vendor packages. On a
multi-user host or a shared dataset group, that content can be readable beyond the hub user.
**Fix (defence in depth):** `os.chmod(db_path, 0o600)` after opening, and `0o700` on `packages/`/`.tmp` (or rely
on documenting dataset permissions). The compose volume is operator-owned, so do not chmod the mount root itself.

### F6 — Info — 7-Zip receives the package password on its command line

**Where:** `tscmod/containers.py:_extract_7z` (`-p<password>`), pre-existing.
**Note:** the error text and exception are already kept free of the password and command line (SECURITY-06), and
the stored-key flow does not add a new sink. On the same machine, another process of the same user can read
`/proc/<pid>/cmdline` (or the Windows process command line) while extraction runs. Under the documented same-user
threat model this is not a boundary, but it is worth knowing when stored keys are used more often. No fix is
suggested beyond the existing per-user file permissions on the DB and data dir.

### F7 — Info — plan trusts hub-supplied order; recursive traversal is unbounded

**Where:** `hub/store.py:plan`, `tscmod/server.py:_hub_install`.
**Note:** the client verifies the plan's selected-last ordering and uniqueness but cannot verify dependency
ordering itself; it trusts the configured hub (operator's own service) for that. `plan()` uses recursive `visit`:
a chain of >~1000 mods created by a token holder raises `RecursionError`, caught as a generic 500; no process
crash and no leak. Low-value hardening: convert to an iterative DFS, or cap plan depth.

### F8 — Info — minor header/version hygiene

`Server: TSCModHub/0.6.0` discloses the version (low value behind a LAN). `Strict-Transport-Security` is sent on
plain HTTP responses (ignored by browsers over HTTP; harmless, but only meaningful behind the TLS proxy). The
16-character minimum token is 64 bits if used as hex — the docs correctly recommend `openssl rand -hex 32`; consider
raising the minimum to 32 characters. `.env`/`.dockerignore`/allowlist handling is correct.

### F9 — Info — package finished before DB update can be orphaned

**Where:** `hub/store.py:finalize_package`.
**Note:** `os.replace` happens before the transactional `UPDATE`. A concurrent finalize or a DB error after the
rename can leave a correctly-named, content-addressed package file with no `ready` record (the row stays
`reserved`, or the second caller gets 409). No data disclosure or traversal; at worst an unlinked file stays in
`packages/` until manual cleanup. Content is SHA-addressed and verified, so no integrity issue.

### F10 — Info — pre-existing `/api/keys/{id}` returns a value to the local browser

**Where:** `tscmod/server.py` GET `/api/keys/<id>`; used by "Copy linked key" in `web/app.js`.
**Note:** the sprint's "no new endpoint returns key values" is met, and the Hub flows never call this route. It
remains a deliberate local-UI copy affordance behind the loopback/Host/custom-header/Origin checks, unchanged by
Sprint 6. Mentioned so the contract "values never leave the local backend" is read precisely: values are absent
from every Sprint 6 response, state, export, log and activity entry; the pre-existing explicit copy endpoint can
still return the linked key to the operator's own browser on request.

### F11 — Info — upload/token quotas and threading

`ThreadingHTTPServer` spawns an unbounded thread per connection and there is no rate limiting; the 1 MiB JSON cap
and streamed upload cap bound per-request resources. A token holder can still fill the volume or open many
connections. Acceptable for a single-user LAN hub; if it becomes multi-user, add a max-connection/queue setting and
possibly a per-token upload quota.

---

## Unverified / out of scope

- `docker compose config` and `docker build` (Docker absent here); the container's runtime user, volume
  permissions and healthcheck were reviewed in the Dockerfile/compose text only. Live TrueNAS/HexOS dataset
  ownership, reboot persistence and SMB/NFS behaviour remain for the operator.
- GUI smoke tests (`tests/gui-smoke.cjs`, `tests/gui-smoke-hub.cjs`) could not run because `linkedom` is not
  installed; the Hub tab, key selectors and no-token-in-DOM assertions were reviewed statically and the Python API
  tests cover the redaction contract.
- Real encrypted packages with a stored key via a real 7-Zip binary, a real dependency chain on a NAS volume, and
  Windows-specific flows are not exercised here.
- TLS termination/reverse-proxy configuration is explicitly out of scope inside the app; the docs state the plain
  HTTP limitation and the proxy requirements.

**Release gate:** security **PASS** (no Critical/High/Medium). F1–F5 are Small follow-ups; F2 and F3 are the two
most worth doing before the hub is exposed through a reverse proxy or the key flow gains new extractor messages.
