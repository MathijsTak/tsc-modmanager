# Sprint 6 client acceptance — v0.6.0

**Verdict: satisfied** for Sprint 6 (central mod hub for TrueNAS/HexOS, localisation parser, client Hub tab,
stored-key selection and stale update-preview fix) as a packaged release candidate. No blocker or major regression
was found. Docker and live TrueNAS/HexOS behaviour remain **unverified** because Docker is not installed on this
host; this is recorded as required by the sprint and is not treated as a failed build.

**Reviewed build:** `dist/TSC-ModManager-0.6.0.zip`
- Build id: `e61831ac9e5a86fc` — recomputed from the 97 file `path:sha256` entries and matched.
- Archive SHA-256: `8ce00e523f3ce533ab9f6c860e91020f76f0e32e39a7944bf51abf1a5499c4c3` — independently recomputed:
  match.
- Size/count: **503,693 bytes; 98 zip entries** = 97 allowlisted files plus the generated `RELEASE.json` inside the
  archive. All 97 declared per-file sizes and SHA-256 values match the compressed bytes (97/97, 0 mismatches);
  `dist/MANIFEST.sha256` has 97 lines and all 97 match the archive.
- Version: `0.6.0` in `tscmod/__init__.py`, `tscmod/server.py` (`APP_VERSION`), `hub/__init__.py`
  (`HUB_VERSION`) and `tools/make_release.py`; `RELEASE.json` and both health endpoints report it.
- Source state: uncommitted Sprint 6 candidate. The build id pins the allowlisted content, not a Git commit.
  `agile/RELEASE-06.md` and this verdict were written after the build and are not inside the zip; the Sprint 6
  plan/review/security/UX records are.

## Verification performed (from a disposable extraction of the archive)

`/tmp/client060/tsc-modmanager` was extracted from the exact zip; no production file was edited for this
acceptance.

| Command | Result |
|---|---|
| `python3 -m compileall -q tscmod hub app.py` | passed |
| `node --check web/app.js` / `hub/static/app.js` / `tests/gui-smoke.cjs` / `tests/gui-smoke-hub.cjs` | passed |
| `python3 agents/validate_team.py` | **VALID**, 13 roles |
| `python3 tools/make_release.py --check` | `VERSION 0.6.0`; required 95 / present 95; `missing_required []`; `missing_optional []`; include_count 97 |
| `python3 -m unittest discover -s tests -p 'test_*.py'` | **Ran 396 tests in 278.913s — OK** (exit 0; baseline 119 stays green; the printed `OSError: synthetic QA temp build failure` is the expected `test_fresh_qa.py` fixture traceback) |
| `NODE_PATH=/tmp/tsc-linkedom/node_modules node tests/gui-smoke.cjs` | **passed** — all eleven tabs, stale preview/update clearing (typed, browsed, Begin update), update replacement, stored-key form/prompt with `key_id`-only requests, Hub connection/remote list/localisation preview/upload/plan/install with partial-failure results |
| `NODE_PATH=/tmp/tsc-linkedom/node_modules node tests/gui-smoke-hub.cjs` | **passed** — 14 UI requests, 6 seeded mods; sign-in/401, token in `sessionStorage` and Bearer header only, read-only GET-only UI, plan order/missing/cycle, search, sign-out/stale token |
| `python3 -m unittest -v tests.test_sprint6_qa.HubInstallQATests tests.test_sprint6_qa.StoredKeyPreviewQATests tests.test_sprint6_qa.HubProxyAndUploadQATests.test_upload_parses_localisation_and_lists_remote_mod` | **Ran 7 tests in 15.234s — OK** (real hub + local manager HTTP, synthetic ZIPs, temp dirs) |
| `docker --version` / `docker compose config` | **not run — `docker: not found` (exit 127)**. No build or Compose validation is claimed. |

Direct parser probe from the extracted archive produced the required table exactly:

| Input | name | version | version_raw |
|---|---|---|---|
| `[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht` | `Apeldoorn -> Amersfoort -> Utrecht` | `2.0` | `V2.0` |
| `'t Hart van Nederland V2.0` | `'t Hart van Nederland` | `2.0` | `V2.0` |
| `[v1.2.3] Foo` | `Foo` | `1.2.3` | `v1.2.3` |
| `Foo` | `Foo` | `""` | `""` |
| `V2.0` | `""` | `2.0` | `V2.0` |
| `Village Line` | `Village Line` | `""` | `""` |

A pasted `cUserLocalisedString` block selected `en` (`fallback_used: false`) and parsed name/version; a
German-only mapping selected `de` with `fallback_used: true`; `None` returned the empty result without raising.

## Archive audit

| Check | Result |
|---|---|
| SHA-256 / CRC | matches the published digest; `zipfile.testzip()` returned `None` |
| Top-level prefix | only `tsc-modmanager/` |
| `.bat` entries | exactly one: `tsc-modmanager/TSC-ModManager.bat` |
| PE/EXE/DLL content | no `MZ`/PE files and no `.exe`/`.dll` entries |
| Databases/sidecars | no `*.db`, `*.sqlite*`, `-wal`, `-shm` or `-journal` |
| Package/data dirs | no `hub-data/`, `data/`, `packages/` or `hub/packages/` |
| Real `.env` / secrets | no real `.env`; only `hub/.env.example` with the `replace-with-output-of-openssl-rand-hex-32` placeholder. No private-key blocks; secret-like matches are that placeholder, test literals and historical report text |
| Caches / release internals | no `__pycache__`, `*.pyc`/`*.pyo`, `inspect/` or `dist/` |
| Dotfiles | only `.dockerignore` and `hub/.env.example` |
| Required v0.6.0 files | `hub/{Dockerfile,.env.example,README.md,__init__.py,server.py,store.py,static/*}`, root `docker-compose.yml`, `.dockerignore`, `tscmod/hub.py`, `tscmod/localisation.py`, the five new test modules, localisation fixtures and `tests/gui-smoke-hub.cjs` are present |
| Forbidden docs/files | no real vendor package, key or certificate; historical `agile/*.md` records still contain the build host's `/home/node/...` paths, which the release notes disclose and which no runtime code uses |

## User-goal status

### 1. Dockerized central hub for TrueNAS/HexOS — **satisfied in code/tests; runtime unverified**

- `hub/` is a standalone stdlib app with its own SQLite DB and package store under `TSCMM_HUB_DATA_DIR`
  (`/data`); it imports only `tscmod.localisation` plus stdlib and never imports the manager store/config/installer.
  Startup requires a non-placeholder token of at least 16 characters, a writable data dir and a valid bind/port;
  the token is compared with `hmac.compare_digest`, sent only as `Authorization: Bearer`, and absent from
  `/healthz`, logs, errors and bodies. Static UI is read-only and contains no mod data until sign-in.
- `hub/Dockerfile` is `python:3.12-slim`, creates non-root uid/gid 568, copies only `hub/`,
  `tscmod/__init__.py` and `tscmod/localisation.py`, sets `TSCMM_HUB_DATA_DIR=/data`, exposes 8080 and has a
  `/healthz` healthcheck. `docker-compose.yml` publishes `${TSCMM_HUB_PORT:-8088}:8080`, mounts
  `${TSCMM_HUB_DATA:-./hub-data}:/data`, requires `TSCMM_HUB_TOKEN`, sets `PUID`/`PGID` 568 by default,
  `restart: unless-stopped` and the same healthcheck. `.dockerignore` excludes DBs, `hub-data/`, `.env`, `dist/`,
  `inspect/`, caches and real packages.
- Hub tests passed: bearer 401, public `/healthz`, create → upload → list → download, SHA mismatch, oversize 413,
  traversal/reserved names, duplicate SHA, dependency plan order/missing/cycle/reserved, persistence across restart,
  manager DB untouched, placeholder-token refusal and early-error keep-alive hygiene.
- **Unverified here:** `docker compose config`, `docker build`, container start, non-root write access to a mounted
  TrueNAS/HexOS dataset, healthcheck and reboot persistence. Docker is absent on this host.

### 2. Localisation parser — **satisfied**

`tscmod/localisation.py` is pure stdlib and I/O-free. It accepts a display string, mapping, record list or pasted
block with comments/quotes and returns the documented keys; English fallback prioritises exact `en`, then `en-*`,
then `english`, then the first non-empty language. The required examples, false-positive cases (`Village`, bare
`2.0`, years), Unicode normalisation, malformed lines and idempotence are covered by `tests/test_localisation.py`
and independently probed above.

### 3. Client Hub tab — upload, list, localisation preview, plan, install with dependencies — **satisfied**

- `web/index.html` has a **Hub** nav tab with URL/token settings (password field, blank keeps stored, **Save**,
  **Test connection**, **Forget token**), a remote mods table/detail area, an upload card with path/browse,
  optional metadata, dependency multi-select and a localisation textarea whose input calls
  `POST /api/localisation/parse` and renders the parsed name/version; and a plan/install card.
- `tscmod/hub.py` validates the URL (http/https, no userinfo/query secrets), sends the bearer header on every call,
  caps JSON, refuses cross-origin redirects and verifies download size/SHA-256. `/api/hub/upload` validates a real
  file (not a link), extension and size, computes SHA-256, creates metadata then streams the package.
  `/api/hub/mods/{id}/plan` proxies the plan; `/api/hub/install` rejects missing/cycle/not-installable plans before
  download, downloads and verifies all packages, skips already-installed SHA-256 values, installs dependency-first
  through `installer.analyze`/`commit`, stops at the first failure, reports per-mod `installed`/`skipped`/`failed`,
  cleans the temp dir and allows one install at a time. `hub_token` is stored locally but redacted from state and
  settings responses.
- Evidence: the client GUI smoke passed Hub connection, remote list, raw localised detail, localisation preview,
  upload, plan and install with partial-failure results; the real-HTTP QA `upload_pair` test uploaded a dependency
  and a route, saw plan order `[assetpack, route]`, installed both markers into a synthetic RailWorks tree, then
  skipped both by SHA-256 on a second run; the missing-dependency test returned `409` before download and the
  stop-on-failure test kept the earlier successful install and removed its temp dir. No token or key value appeared
  in the DOM, settings, activity or output.
- **Documented limitation (not a Sprint 6 gate blocker):** the **Hub** tab sends no key/password override, so a
  password-protected package cannot be installed from that tab; `/api/hub/install` itself accepts `overrides` with
  `key_id`/`password` for scripted use. README and `hub/README.md` state this explicitly. Sprint 6's protected-key
  requirement is scoped to the local install form and key prompt, which are covered next.

### 4. Stored license-key selection — **satisfied**

- The install form has a **Stored license key** select populated from `/api/keys` (labels/sections only) plus a
  **No stored key** option, and a separate one-off key/password field. Selecting both blocks analysis with an inline
  error; the request sends `key_id` or `password`, never both. After a successful preview the stored key stays
  selected for the commit link; a typed key is not saved and links nothing.
- The key prompt offers the same stored-key select plus **Type a new key/password**, focuses the relevant control,
  retries the preview once, keeps the selected stored key for commit and sends no request on Cancel. Install and
  prompt hint copy explains archive extraction versus a vendor GUI EXE, where the manager cannot auto-fill the
  serial field: use **License keys → Copy** (or **Copy linked key**) and paste it manually.
- `POST /api/install/preview` accepts top-level `key_id`; `_preview_key` rejects both `key_id` and `password`,
  unknown/zero/negative/non-integer ids, resolves `store.get_key(key_id)["value"]` server-side and passes it only
  as the internal `overrides["password"]`. The value is absent from the plan, response, warnings, activity log,
  exceptions and console.
- Evidence: the client GUI smoke passed stored-key form and prompt selection, `key_id`-only preview requests, the
  both-selected error and no key value in the DOM; `test_key_selection` and the real-HTTP `StoredKeyPreviewQATests`
  passed success, ambiguity/bad-id `400`s, one-off password, commit linking and no mutation/leak. `/api/keys`
  remains value-free.

### 5. Update preview no longer stale when selecting another package — **satisfied**

`web/app.js` clears a stale plan/update target in three places: `beginUpdate()` discards an existing plan and
clears `state.update`; the install-source `input` listener calls `sourceChanged()`, which compares the plan source
with the new value and discards the old plan/token/update target; and `preview()` re-checks the source and clears
`state.update` when it differs. `tests/gui-smoke.cjs` exercises typed source changes, browsed source changes and
**Begin update**, asserting the old preview token is discarded, the plan is empty, the button returns to
**Install**, and `update_mod_id` is absent. The smoke passed from the archive.

## Remaining non-blocking observations

1. **Docker / TrueNAS / HexOS runtime is unverified.** No image build, Compose startup, healthcheck, volume
   ownership (`PUID`/`PGID` 568), reboot persistence or live dataset behaviour was exercised. The documentation
   supplies the commands and marks these unverified; Mathijs must run them where Docker exists.
2. **Protected hub packages:** as above, the Hub tab does not send a key override. The failure is reported; local
   install form/prompt flows support stored keys. This is documented as a current limit, not claimed as working.
3. **Reserved-only plan copy:** `normalizePlanResponse` drops the hub's `not_ready` list, so a plan blocked only by
   a reserved (not missing/cyclic) package still shows “Fix the missing or cyclic dependencies…”. The install button
   is disabled and the server returns `409`; only the explanation is imprecise (REVIEW-08 Low).
4. **Update path key preselect:** on an update, a one-off typed key preview leaves `state.linkKeyId = null`, so the
   plan's Existing-local-key select can fall back to the previously linked stored key. The new-install path is
   correct; REVIEW-08 records this as Low and the smoke does not assert the update variant.
5. **Small server-side Lows remain** from REVIEW-08/SECURITY-09 (hub upload under the global operation lock,
   `_unique_slug` last-resort length, unattempted hub-install records shown as failed, ambiguous request framing
   `TE`+`CL`/duplicate `CL`, preview lacking the `_redact_secret` wrapper used by hub install). None is a gate
   blocker under the accepted “no Critical/High” rule; they are not reproduced as failures in this build.
6. **GUI smokes are DOM/API tests**, not real browser renders or screen-reader speech. Contrast, focus-ring pixels,
   Windows font rendering and touch input were not re-verified here.

## Remaining checks (Mathijs / live environment)

1. **Docker:** `TSCMM_HUB_TOKEN=$(openssl rand -hex 32) docker compose config`; `docker build -f hub/Dockerfile
   -t tscmod-hub:0.6.0 .`; start against a disposable `/data` volume; confirm non-root write access, `/healthz`,
   upload/download of a synthetic ZIP and restart persistence.
2. **TrueNAS/HexOS:** local dataset (not SMB/NFS), `chown -R 568:568`, compose up, hub UI at `:8088`, reboot
   persistence, backup/restore of `hub.db` + `packages/`.
3. **Windows manager:** launcher, Hub tab URL/token save/test/forget, real browser upload of a large package,
   dependency-first upload and install, second-run skip.
4. **Real protected package:** preview and commit with a stored key from the install form and the key prompt; confirm
   no key value in UI/DOM/activity/response. For a vendor GUI EXE, confirm manual paste via **License keys → Copy**.
5. **Real dependency chain on a NAS volume:** plan order, missing/cycle reporting, stop-on-failure and no rollback
   claim.
6. **Reverse proxy/TLS:** confirm the bearer token is forwarded but not logged, and plain HTTP is restricted to a
   trusted LAN/VPN.

**Scope reminder:** this acceptance used the extracted Linux build, the full headless suite, both DOM/API GUI
smokes, synthetic ZIPs, temporary data directories and dummy keys. No real EXE was run, no personal key or real
vendor package was accessed, no live TrueNAS/HexOS or Docker daemon was available, and no production code or test
was edited; only this file was written.
