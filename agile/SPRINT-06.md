# Sprint 6 — Central mod hub, localisation parsing, stored-key selection

**Owner:** Product Owner · **Plan date:** 2026-12-26 · **Baseline:** v0.5.0, 119 tests passing
(`python3 -m unittest discover -s tests -p 'test_*.py'` → `Ran 119 tests — OK`, evidence in
`agile/CLIENT-VERDICT-07.md`).
**Target version:** v0.6.0.

## User goal (verbatim intent)

1. A Dockerized central mod hub for **TrueNAS / HexOS**: persistent package storage and SQLite metadata on a mounted
   volume; API and web UI listing mods and dependencies; upload packages from the client; an install plan that
   resolves dependencies and installs routes with their dependencies.
2. A localisation parser for `cUserLocalisedString` fragments with **English fallback** and name/version extraction,
   including `[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht` and `'t Hart van Nederland V2.0`.
3. A client **Hub** tab: hub URL/token settings, remote mod list, upload local package, display parsed localisation
   name/version, preview the dependency install plan, and install a selected mod with dependencies through the
   existing installer.
4. Vendor key/password selection must allow choosing **stored license keys**, not typing only, in the install form and
   the key prompt. The preview endpoint accepts `key_id` and resolves the value without exposing or logging it.
5. Dockerfile + docker-compose for TrueNAS/HexOS volume + token auth; tests and docs; version `0.6.0`.

**Out of scope:** cloud sync; automatic upload of all local mods; multi-user ACLs or per-user permissions; replacing
or merging the local manager database; live TrueNAS/HexOS deployment during this sprint.

## Corrections to the draft plan (repository reality)

| Draft plan said | Repository says | Correction |
|---|---|---|
| Parse localisation into a **Go** struct and store it in SQLite `mods` | Project is Python 3.11+ stdlib; local DB is `tscmod/store.py` | `tscmod/localisation.py` (Python, pure functions). The hub has its **own** SQLite DB; never write the manager DB. |
| Scaffold server in `api.py` / generic REST | HTTP layer is `tscmod/server.py`; no third-party server dependency | New standalone `hub/` package for the hub; client proxy endpoints live in `tscmod/server.py`. |
| Hub UI and client UI in one `web/` tree | Local UI is `web/index.html` + `web/app.js` + `web/style.css` | Hub UI is `hub/static/*`; client Hub tab is in the existing `web/*` tree. Both are frontend-owned. |
| Install form selects key by `key_id`; preview accepts it | Preview currently accepts raw `password`; commit already accepts `key_id` | Add mutually exclusive `key_id`/`password` handling to preview; keep commit's existing link behaviour. |
| Version bump only in `__init__.py` | `APP_VERSION` in `tscmod/server.py`; release allowlist in `tools/make_release.py` | Bump `tscmod/__init__.py`, `tscmod/server.py`, `hub/__init__.py`, `tools/make_release.py`; release notes in `agile/RELEASE-06.md`. |
| Dockerfile only | Release build uses an explicit allowlist and must not ship DBs/packages | Add `hub/**` (excluding data), `hub/Dockerfile`, compose, `.dockerignore`; release audit must reject `*.db`, `hub-data/`, real packages. |
| Dependencies discovered automatically | Existing installer detects files/readme hints, not mod dependency graphs | v0.6.0 dependencies are **explicit**: chosen at upload from existing hub mods. Auto-discovery is out of scope. |

## Decisions locked for this sprint

- **Separate hub.** `hub/` is a standalone Python stdlib app with its own SQLite DB and package directory. The local
  manager never opens, migrates, replaces or merges the hub DB, and the hub never opens the manager DB.
- **Hub UI is read-only.** It lists mods/dependencies and previews plans. Uploads happen through the manager client
  (and its local server), so the browser never receives the hub token from a remote origin.
- **Dependencies are explicit hub mod slugs**, selected during upload from mods already on the hub. Missing/cyclic
  dependencies are reported; they are not guessed. Upload dependencies first.
- **Token is a bearer secret.** Required at startup, sent only in `Authorization: Bearer …`, never in URLs, HTML,
  response bodies, logs or error messages. Container TLS is not terminated inside the app; use a trusted LAN/VPN or a
  reverse proxy for remote access.
- **No automatic upload/download sync.** Upload is one explicit user action; install downloads only the selected mod
  and its resolved dependency chain.

## Sprint goal

A user can start the hub with Docker Compose on a TrueNAS/HexOS dataset, upload a dependency package and a route
package from the manager, see both in the hub and client, preview the route's dependency-first plan, and install the
route plus its dependency through the existing installer. Stored license keys are selectable in both key flows and
never leave the local backend as values.

**Demo script:** `docker compose up -d` → hub UI at `:8088` lists mods → local **Hub** tab saves URL/token, tests the
connection, uploads `AssetPack.zip` then `Route.zip` with `AssetPack` selected as dependency → remote list shows
parsed names/versions; selecting `Route` previews `AssetPack` first, then `Route` → **Install with dependencies**
installs both through the existing installer and a second run skips the already-installed dependency. Paste
`[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht` in the upload form and see name `Apeldoorn -> Amersfoort -> Utrecht`,
version `2.0`. On a protected package, choose a stored key in the install form and in the prompt; preview succeeds
and no key value appears in the response, UI or activity log.

## Scope

**In scope:** S6-01 localisation parser; S6-02 hub server, SQLite schema, package store, hub UI, Dockerfile/compose,
token auth; S6-03 client hub module, proxy endpoints, Hub tab, upload, dependency plan, sequential install; S6-04
stored-key selection in install form and key prompt, `key_id` preview; S6-05 tests, docs, version `0.6.0`, release.

**Out of scope:** cloud sync; automatic upload of all local mods; multi-user accounts/ACLs; hub-side authentication
providers (LDAP/OIDC); replacing the local manager DB; automatic dependency discovery from package contents; editing
uploaded mod metadata/dependencies; deleting hub mods; live TrueNAS/HexOS deployment; TLS termination, reverse-proxy
configuration or certificate management inside the app; code signing.

## Capacity and ownership

| Role | Items | Write scope |
|---|---|---|
| `data_integration` | S6-01 parser + fixtures | `tscmod/localisation.py` (new), `tests/test_localisation.py` (new), `tests/fixtures/localisation/**` (new) |
| `backend_senior` | S6-02 hub server/DB; S6-03 client module + proxy/install endpoints; S6-04 preview `key_id`; S6-05 version strings | `hub/__init__.py`, `hub/server.py`, `hub/store.py` (new), `tscmod/hub.py` (new), `tscmod/server.py`, `tscmod/__init__.py`, `tests/test_hub_server.py`, `tests/test_hub_client.py`, `tests/test_key_selection.py` (new) |
| `frontend_senior` | S6-02 hub UI; S6-03 client Hub tab; S6-04 key selectors (sole writer of both UI trees) | `hub/static/index.html`, `hub/static/app.js`, `hub/static/style.css` (new), `web/index.html`, `web/app.js`, `web/style.css`, `tests/gui-smoke.cjs`, `tests/gui-smoke-hub.cjs` (new) |
| `release_engineer` | Docker/compose; allowlist; release notes | `hub/Dockerfile`, `docker-compose.yml`, `hub/.env.example`, `.dockerignore`, `.gitignore`, `tools/make_release.py`, `agile/RELEASE-06.md` |
| `intern` | Deployment and feature docs | `README.md`, `hub/README.md` (new) |
| `qa_engineer` | Independent tests | `tests/test_sprint6_qa.py` (new); no production files |
| `head_developer` | Review | `agile/REVIEW-07.md` |
| `security_reviewer` | Token, upload, path, secret and Docker review | `agile/SECURITY-08.md` |
| `ux_accessibility` | Hub tab, hub UI, key selection | `agile/UX-06.md` |
| `scrum_master` | Gate checklist/retro | `agile/GATE-06.md` |
| `client` | Acceptance | `agile/CLIENT-VERDICT-08.md` |
| `coordinator` | Integration/gate order | integration only |

`frontend_senior` lands S6-03 UI before S6-04 UI. `backend_senior` may implement S6-04 backend in parallel with
S6-03 because the files are disjoint. Sizes: **S** ≤ ½ day, **M** ≈ 1 day, **L** ≈ 2 days.

## Backlog

### S6-01 — Localisation parser (`cUserLocalisedString` fragments)
**Owner:** `data_integration` · **Reviewers:** `head_developer`, `qa_engineer` · **Size:** S · **Priority:** Must

**Acceptance criteria — module `tscmod/localisation.py` (stdlib only, no I/O, no DB)**
- `parse_fragment(source)` accepts a single display string, a mapping `{language: text}`, a list of
  `{language, text}` records, or a pasted `cUserLocalisedString`-style block with lines such as
  `en = "Apeldoorn"` / `nl = "Apeldoorn"` (optional `cUserLocalisedString` header, `#`/`//` comments, quoted values).
  It returns
  `{raw, english, language_used, fallback_used, name, version, version_raw, segments}` and never raises for
  `None`, non-string input, empty/whitespace or malformed lines.
- **English fallback:** prefer an exact `en` tag, then `en-*` (case-insensitive, first in input order), then
  `english`; then the first non-empty language in input order; then `""`. Whitespace-only values are ignored.
  `language_used` names the chosen tag and `fallback_used` is true when it is not English.
- `parse_display_string(text)` normalises NFC, trims and collapses internal whitespace, and extracts:
  - a leading bracketed version: `[V2.0]`, `[v2.0]`, `[V 2.0]`, `[Version 2.0]`, `[2.0]`, optionally followed by
    `->`;
  - or a trailing standalone `V2.0` / `v2.0` / `Version 2.0`;
  - `version` without the `V`/`Version` prefix (for example `2.0`); `version_raw` preserves what was written.
  - `name` is the remaining text with the version token and leading/trailing `->` removed. For `->` chains, join
    non-empty segments with ` -> ` and return them in `segments`. Apostrophes are preserved (`'t Hart` stays intact).
  - A string with no version returns `version: ""`; a version-only string returns `name: ""`. Do not treat
    `Village`, `V2` inside a word, a year, or a bare `2.0` with no `V`/`Version`/brackets as a version.
- **Required examples**
  | Input | name | version |
  |---|---|---|
  | `[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht` | `Apeldoorn -> Amersfoort -> Utrecht` | `2.0` |
  | `'t Hart van Nederland V2.0` | `'t Hart van Nederland` | `2.0` |
  | `[v1.2.3] Foo` | `Foo` | `1.2.3` |
  | `Foo` | `Foo` | `""` |
  | `V2.0` | `""` | `2.0` |
  | `Village Line` | `Village Line` | `""` |
- Tests (`tests/test_localisation.py`) cover the table, English fallback with German-only and mixed maps, empty
  languages, Unicode/accents, block parsing, malformed lines, leading/trailing separators, false-positive version
  cases and idempotence (parsing an already-clean name does not invent a version). Synthetic fixtures only.

### S6-02 — Hub server, SQLite metadata, package storage, Docker, web UI
**Owner:** `backend_senior` (server/DB), `frontend_senior` (hub UI), `release_engineer` (Docker/compose) ·
**Reviewers:** `head_developer`, `security_reviewer`, `ux_accessibility` · **Size:** L · **Priority:** Must

**Acceptance criteria — server/DB**
- New `hub/` package: `hub/server.py` runs a stdlib `ThreadingHTTPServer`; `hub/store.py` owns SQLite; static UI
  lives in `hub/static/`. It imports only the parser (`tscmod.localisation`) and stdlib; it never imports
  `tscmod.store`, `tscmod.config` or `tscmod.installer`.
- Data dir from `TSCMM_HUB_DATA_DIR` (default `/data`), containing `hub.db` and `packages/`. The DB schema is created
  idempotently and uses parameterized SQL; `mods` stores `id`, `slug` (unique), `name`, `version`, `parsed_name`,
  `parsed_version`, `localised_raw`, `provider`, `product`, `category`, `filename`, `size_bytes`, `sha256` (unique),
  `package_rel`, `dependencies_json`, `state` (`reserved`/`ready`), `created_at`, `updated_at`. WAL is enabled;
  writes are transactional. Restart preserves all metadata and files.
- Startup validation: non-empty `TSCMM_HUB_TOKEN` of at least 16 characters, writable data dir, bind/port. Refuse to
  start with a plain, non-secret message otherwise. The token is compared with `hmac.compare_digest`.
- **Auth:** every `/api/*` request requires `Authorization: Bearer <token>`; failures return `401` with no token
  echo. `/healthz` is public and returns only `{ok: true}`. Static UI is public but contains no data. No CORS headers.
  Security headers: `X-Content-Type-Options: nosniff`, a restrictive `Content-Security-Policy`, `Referrer-Policy:
  no-referrer`. Access/error logs never include tokens, query strings with secrets or absolute data paths.
- **API contract (v1):**
  | Method/path | Behaviour |
  |---|---|
  | `GET /api/mods` | List ready/reserved mods with display name/version, provider, product, category, size, sha256, dependencies (resolved `{slug, name, missing}`), upload state, timestamps. No package bytes. |
  | `GET /api/mods/{id}` | One mod, same shape, plus `localised_raw`, `upload_url` when reserved. |
  | `POST /api/mods` | JSON metadata: `filename`, `size`, `sha256`, `name`, `version`, `provider`, `product`, `category`, `dependencies` (list of dependency slugs), `localised` (optional raw fragment). Validates types/lengths; parses `localised` and uses its non-empty name/version over explicit fields; derives a stable slug with a short suffix on collision; rejects duplicate SHA (`409`) and self-dependency (`400`). Unresolved dependency slugs are accepted and reported as missing by the plan. Returns `201 {id, slug, upload_url}`. |
  | `PUT /api/mods/{id}/package` | Raw `application/octet-stream`, exact `Content-Length`, streamed to a private temp file, SHA-256 verified against the record, atomic rename into `packages/<sha-prefix>/<sha>.<ext>`, state `ready`; mismatch `400`, oversize `413`, wrong state `409`, no partial file remains. |
  | `GET /api/mods/{id}/package` | Streams the stored package with `Content-Length`, `X-Content-SHA256`, safe `Content-Disposition`; `404` if absent; never reveals the data dir path. |
  | `GET /api/mods/{id}/plan` | `{ok, installable, mods: [...], missing: [...], cycle: [...]}`. Dependencies first, selected mod last, deduplicated; `installable:false` with missing slugs/names when a dependency is absent; cycle reported with the participating slugs. No package bytes. |
  | `GET /api/health` | Auth-required `{ok, version, mods, packages}`; no filesystem paths. |
- Filename handling: basename only, reject `..`, `/`, `\`, control characters and reserved names; accept only
  `.zip`, `.rwp`, `.rpk`, `.rdp`, `.exe`, `.7z`, `.rar`; positive size up to `TSCMM_HUB_MAX_UPLOAD_MB` (default
  2048). Package files are never executed by the hub. Metadata strings are length-capped and escaped by the UI.
- Tests (`tests/test_hub_server.py`, temp dirs, port 0): auth 401/healthz; create → upload → list → download;
  SHA mismatch; oversize with a small configured cap; traversal filename; duplicate SHA; dependency listing;
  plan order, missing, self-rejection and a two-mod cycle; persistence across restart; no token in errors/log capture;
  version.

**Acceptance criteria — Docker/compose**
- `hub/Dockerfile`: `python:3.12-slim` (or 3.13-slim), non-root `hub` user, copies only `hub/`, `tscmod/__init__.py`
  and `tscmod/localisation.py`, sets `PYTHONDONTWRITEBYTECODE=1`, `EXPOSE 8080`, `CMD ["python","-m","hub.server"]`,
  healthcheck against `/healthz`. No DB, package, `.git`, `inspect/`, key or secret is copied into the image.
- `docker-compose.yml` at repo root: service `hub`, build context `.` / dockerfile `hub/Dockerfile`, published
  `${TSCMM_HUB_PORT:-8088}:8080`, volume `${TSCMM_HUB_DATA:-./hub-data}:/data`, required
  `TSCMM_HUB_TOKEN`, `TSCMM_HUB_MAX_UPLOAD_MB`, `user: "${PUID:-568}:${PGID:-568}"`, `restart: unless-stopped`,
  healthcheck. `hub/.env.example` contains placeholders only; no token is committed.
- `.dockerignore` excludes `.git/`, `dist/`, `inspect/`, `__pycache__/`, `*.py[cod]`, `*.db`, `hub-data/`, `data/`,
  `.env` and test caches. `.gitignore` gains `hub-data/` and `.env`.
- `docker compose config` passes and `docker build` succeeds where Docker is available; otherwise the gate records
  the exact unverified status and does not claim a successful build.

**Acceptance criteria — hub UI (`hub/static/*`)**
- Token entry stored in `sessionStorage` only; every API call sends the bearer header; a missing/invalid token shows
  a plain sign-in state and no mod data. The token is never put in a URL, DOM text or console.
- Mod table shows parsed name/version (with raw localised text in detail), provider, category, size, upload state and
  dependency chips (missing dependencies visibly distinct). Selecting a mod shows its detail and a **Preview
  dependency plan** action that renders the ordered plan, missing dependencies and cycle state.
- Keyboard reachable, labelled controls, visible focus, AA contrast, readable at the supported narrow width; all
  server strings go through the local escaping helper; no `innerHTML` with unescaped data. UI is read-only (no
  upload/delete/edit).

### S6-03 — Client hub integration, upload, dependency plan and install
**Owner:** `backend_senior` (client/API), `frontend_senior` (Hub tab) · **Reviewers:** `head_developer`,
`security_reviewer`, `ux_accessibility` · **Size:** L · **Priority:** Must

**Acceptance criteria — client module `tscmod/hub.py`**
- Stdlib-only `HubClient(base_url, token, timeout=15)` with URL validation (`http`/`https`, no userinfo, no query
  secrets, trailing slash normalised). Methods: `health`, `list_mods`, `get_mod`, `create_mod`, `upload_package`,
  `plan`, `download_package`. Every request sends the bearer token; JSON responses are capped (8 MiB); download
  streams to a caller-provided file, enforces a maximum size and verifies the advertised SHA-256; redirects to a
  different origin are refused; errors are plain messages with the HTTP status, never the token.
- Settings gain `hub_url` and `hub_token` in `SETTINGS_KEYS`. The token is stored in the local SQLite DB like license
  keys but **redacted** from `GET /api/state` and `GET /api/settings`; those expose `hub_url` and
  `hub_token_set: true/false`. `POST /api/settings` accepts a non-empty token (blank keeps the stored one) and
  `hub_token_clear: true` clears it. No response, activity entry or exception includes the token value.
- Local API:
  | Method/path | Behaviour |
  |---|---|
  | `POST /api/hub/test` | Calls hub health; `200 {ok, version}`; `401`/`502` with a plain message. |
  | `GET /api/hub/mods` | Proxies the hub list; `502` when unreachable; never returns the token. |
  | `POST /api/hub/upload` | JSON `{path, name?, version?, provider?, product?, category?, dependencies?, localised?}` where `dependencies` is a list of hub slugs. Validates a real file (not a link), allowed extension and max size, computes SHA-256, calls create then streams the package. Returns `{ok, mod}`; `400` local validation, `409` duplicate, `502` hub failure. Logs filename/size/id only. |
  | `GET /api/hub/mods/{id}/plan` | Proxies the dependency plan. |
  | `POST /api/hub/install` | `{id, overrides?}`. Fetches the plan, rejects missing/cycle with `409` before any download, downloads **all** planned packages to a private `0700` temp dir, verifies size/SHA-256, skips mods whose SHA-256 already equals an installed mod's `source_sha256`, then runs the existing `installer.analyze` + `installer.commit` in dependency-first order. Stops at the first failure; earlier successful installs are not rolled back; reports per-mod `installed`/`skipped`/`failed`; cleans the temp dir in `finally`. One hub install at a time (`409` while in flight). Does not replace/merge the local DB, does not auto-upload, does not install unrelated mods. |
  | `POST /api/localisation/parse` | `{text}` or `{fragments}` up to 64 KiB → parser output for the upload preview; no secrets. |
- Existing `/api/install/preview`, `/api/install/commit` and local path installs remain unchanged for non-hub flows.
- Tests (`tests/test_hub_client.py`): stub hub HTTP server for auth header, 401/404/500, malformed/oversized JSON,
  cross-origin redirect rejection, upload streaming with hash mismatch, download hash mismatch, plan; API settings
  redaction; install orchestration with a stub hub and synthetic ZIPs, including dependency order and skip-by-SHA.

**Acceptance criteria — client Hub tab (`web/*`)**
- New **Hub** nav item and tab. Connection card: URL, token field (password, blank keeps stored), **Save** and
  **Test connection**, configured/not-configured status, **Forget token**; token never rendered back.
- Remote mods table: parsed name/version, provider, size, upload state, dependency count/missing; refresh and search.
  Selecting a row shows detail with raw localised text and parsed name/version.
- Upload card: local package path + **Browse…** (existing `/api/browse`), optional name/version/provider/product/
  category, dependency multi-select from the current remote list, and a localisation fragment textarea. Typing or
  pasting a fragment calls `/api/localisation/parse` and shows the parsed name/version before upload. Upload shows
  progress and maps `409`/`502` to readable errors.
- Plan/install: **Preview dependency plan** renders an ordered table (Dependency / Selected, size, already
  installed); **Install with dependencies** confirms, shows per-mod progress/results and keeps partial-failure
  details visible. No token or key value is displayed.
- All new markup is keyboard reachable with visible focus, has labels, uses `role="status"` for results, keeps AA
  contrast and the narrow layout, and escapes every server value.

### S6-04 — Stored license-key selection in install form and key prompt
**Owner:** `backend_senior` (preview `key_id`), `frontend_senior` (selectors/prompt) · **Reviewers:**
`head_developer`, `security_reviewer` · **Size:** M · **Priority:** Must

**Acceptance criteria — backend**
- `POST /api/install/preview` accepts `key_id` (positive integer) at the top level, in addition to the existing
  one-off `password`. Exactly one may be used: both non-empty → `400`; unknown `key_id` → `400`; non-integer →
  `400`. The server resolves `store.get_key(key_id)["value"]` and passes it only as the internal
  `overrides["password"]` to `installer.analyze`.
- The key value is never written to the plan, response, warnings, activity log, exception or console. The existing
  "used only to read this package; not stored" warning stays. Preview does not add, update or delete a key.
- `/api/install/commit` keeps its current `key_id` link behaviour; the UI passes the same `key_id` after a
  stored-key preview so the installed mod is linked. A one-off typed key is not stored and links nothing.
- Tests (`tests/test_key_selection.py`): stored key preview succeeds with a stub encrypted fixture/stub analyzer;
  response/activity/log capture contains no key value; unknown key/both/non-integer are `400`; commit links the
  selected id; one-off password still works; no key mutation.

**Acceptance criteria — UI**
- Install form gains a **Stored license key** select populated from `/api/keys` (labels/sections only; no values),
  with **No stored key**. A **one-off key/password** field remains. Selecting a stored key and typing a value at the
  same time shows an inline error and blocks analysis; the request sends either `key_id` or `password`, never both.
- The key prompt (`askKey`) offers the same stored-key select plus a **Type a new key/password** option. It resolves
  the chosen `key_id` or typed value, retries the preview once, and leaves the selected stored key set for commit.
  Cancel sends no request. Focus starts in the select/input; Enter activates the chosen action; Escape cancels.
- `/api/keys` remains value-free; no new endpoint returns key values. GUI smoke covers both the form and the prompt,
  including that no key value appears in the rendered DOM after selection.

### S6-05 — Tests, docs, version `0.6.0`, release
**Owner:** `qa_engineer` (independent tests), `intern` (docs), `backend_senior` (`tscmod`/hub version strings),
`release_engineer` (`tools/make_release.py`, build/release notes) · **Reviewer:** `head_developer` · **Size:** M ·
**Priority:** Must

**Acceptance criteria**
- Independent `tests/test_sprint6_qa.py`: parser examples/fallback/false positives; hub auth and token redaction;
  upload/download/hash/traversal/duplicate; plan order/missing/cycle; client proxy errors; `key_id` preview
  redaction; sequential install with a stub hub and synthetic ZIPs (order, skip, stop-on-failure); local manager DB
  untouched by the hub. Disposable temp dirs only; no real packages, keys or game files.
- `tests/gui-smoke.cjs` (extended) and `tests/gui-smoke-hub.cjs` (new) cover: Hub tab connection, remote list,
  localisation preview, upload, plan, install; stored-key select in the install form and prompt; no token/key value
  in the DOM; existing tabs still work.
- README: hub deployment on TrueNAS/HexOS (dataset, `PUID`/`PGID` 568 example, token generation such as
  `openssl rand -hex 32`, compose up, data backup, reverse proxy/TLS recommendation, HTTP/LAN limitation), hub API
  and UI, client Hub workflow, upload dependency-first behaviour, localisation parser formats and the two required
  examples, stored-key selection and the "value never leaves the backend" contract, exact test commands, and all
  unverified checks. `hub/README.md` covers the same deployment details more fully.
- `tscmod/__init__.py` `__version__`, `tscmod/server.py` `APP_VERSION` and `hub/__init__.py` `HUB_VERSION` are
  `0.6.0`; `tools/make_release.py` `VERSION` is `0.6.0`; `/api/health` and the hub health report it.
- `agile/RELEASE-06.md` lists changed files, the allowlist (hub code/UI/Dockerfile/compose/docs; no DB, package,
  `.env`, `hub-data/`, `inspect/`, caches), build id and SHA-256 after QA/acceptance.
- Full suite green with a recorded count; `node --check web/app.js`, `node --check hub/static/app.js`,
  `python3 -m compileall -q tscmod hub app.py`, `python3 agents/validate_team.py`, `docker compose config` pass.

## Test plan

1. **Parser:** `python3 -m unittest tests.test_localisation -v` — required examples, fallback, Unicode, block input,
   false positives.
2. **Hub server:** `python3 -m unittest tests.test_hub_server -v` — temp data dir, auth, create/upload/download,
   hash/size/traversal/duplicate, plan missing/cycle/order, restart persistence.
3. **Client/API:** `python3 -m unittest tests.test_hub_client tests.test_key_selection -v` — stub hub, redaction,
   upload/download, install orchestration, stored-key preview.
4. **Independent QA:** `python3 -m unittest tests.test_sprint6_qa -v`.
5. **Full suite:** `python3 -m unittest discover -s tests -p 'test_*.py'` — baseline 119 must stay green; record the
   exact new count.
6. **UI:** `node tests/gui-smoke.cjs` and `node tests/gui-smoke-hub.cjs` — Hub tab, plan/install, stored-key form and
   prompt, token/key non-display, existing tabs.
7. **Container:** `docker compose config`; `docker build -f hub/Dockerfile -t tscmod-hub:test .`; start against a
   disposable `/data` volume and upload/download a synthetic ZIP. If Docker is unavailable, record the exact command
   and unverified status; do not claim a build.
8. **Manual/unverified here:** live TrueNAS/HexOS dataset permissions and reboot persistence; real browser upload of
   a large package; real encrypted package with a stored key; real dependency chain; Windows local app flows. List
   them as unverified in the release notes.

## Risks

- **Token leakage:** bearer token in logs/URLs/HTML or browser storage. Mitigation: header only, constant-time
  compare, redaction tests, `sessionStorage`, no query tokens, security review.
- **Docker volume permissions on TrueNAS/HexOS:** non-root container cannot write `/data`. Mitigation: `PUID`/`PGID`
  default 568, documented `chown`, startup writability check with a plain error.
- **SQLite on network storage:** WAL/locking can misbehave on SMB/NFS. Mitigation: document a local dataset, not a
  network share; WAL and short transactions.
- **Large uploads/downloads:** memory/disk exhaustion. Mitigation: streamed raw uploads, `Content-Length` cap,
  configurable max, temp+atomic rename, no full-body JSON/base64.
- **Partial dependency installs:** commit failure midway leaves earlier mods installed. Mitigation: pre-download and
  hash-verify all packages before any commit; stop on first failure; report partial results; no rollback claim.
- **Untrusted hub metadata/packages:** path traversal or executable content. Mitigation: filename validation,
  installer's existing path checks, no hub execution, checksum verification, same-origin download rule.
- **Dependency graph errors:** missing/cyclic/self references. Mitigation: explicit IDs, plan refuses with details
  before download.
- **Secret key exposure in preview:** `key_id` resolved server-side. Mitigation: mutually exclusive fields, no value
  in plan/log/response, tests.
- **Scope creep:** multi-user ACLs, cloud sync, auto-upload, live deployment. Explicitly out of scope; defer to a
  later sprint with a new packet.
- **Docker unavailable in this environment:** release cannot prove the image. Record as unverified; do not publish a
  claim; Mathijs performs the live TrueNAS/HexOS check.

## Gate plan

1. Plan/backlog approved by Product Owner + Scrum Master (`agile/GATE-06.md`).
2. Implementation in the disjoint write scopes; `frontend_senior` lands S6-03 UI before S6-04 UI; Coordinator
   integrates. S6-01 lands before hub parsing/UI preview.
3. Independent QA (`qa_engineer`): new QA tests + full-suite count + UI smoke.
4. `head_developer` review: no open Critical/High findings (`agile/REVIEW-07.md`).
5. `security_reviewer`: token/auth, upload size/path, SQLite, SSRF/redirects, key redaction, Docker non-root
   (`agile/SECURITY-08.md`).
6. `ux_accessibility`: Hub tab, hub UI, plan table, key selection and prompt (`agile/UX-06.md`).
7. `release_engineer`: clean v0.6.0 artifact from the updated allowlist, Docker/compose check, build id + SHA-256,
   archive audit (`agile/RELEASE-06.md`).
8. `client`: independent acceptance on the exact build → `agile/CLIENT-VERDICT-08.md`; blockers/major findings go
   back to the owning implementer with a regression test and a full rerun (max 2 rework loops, then escalate to
   Mathijs).
9. Mathijs handoff with evidence and the remaining unverified TrueNAS/HexOS, Docker, browser and Windows checks.
