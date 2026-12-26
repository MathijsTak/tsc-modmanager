# Sprint 6 — Release Engineering Report — v0.6.0

**Role:** `release_engineer`
**Sprint:** 6 — Central mod hub, localisation parsing, stored-key selection
**Date:** 2026-12-26
**Artifact:** `dist/TSC-ModManager-0.6.0.zip`
**Build ID:** `e61831ac9e5a86fc`
**Archive SHA-256:** `8ce00e523f3ce533ab9f6c860e91020f76f0e32e39a7944bf51abf1a5499c4c3`
**Archive size:** 503,693 bytes
**File count:** 97 allowlisted files + generated `RELEASE.json` inside the archive (98 zip entries); `dist/RELEASE.json` and `dist/MANIFEST.sha256` regenerated (97 manifest lines).
**Source state:** uncommitted Sprint 6 candidate working tree — `git status --short` shows 13 modified and 18 untracked paths (`agile/SPRINT-06.md`, `agile/REVIEW-07.md`, `agile/REVIEW-08.md`, `agile/SECURITY-08.md`, `agile/SECURITY-09.md`, `agile/UX-06.md`, `hub/`, `docker-compose.yml`, `.dockerignore`, `tscmod/hub.py`, `tscmod/localisation.py`, `tests/test_hub_*.py`, `tests/test_key_selection.py`, `tests/test_localisation.py`, `tests/test_sprint6_qa.py`, `tests/gui-smoke-hub.cjs`, `tests/fixtures/`). No production file was edited by this gate; the release-side changes are the v0.6.0 allowlist in `tools/make_release.py` and this report.

## Sprint 6 items covered by this build

1. **S6-01** — `tscmod/localisation.py` parser for `cUserLocalisedString` fragments with English fallback, name/version extraction and the required `[V2.0] -> Apeldoorn -> …` / `'t Hart van Nederland V2.0` examples.
2. **S6-02** — standalone `hub/` package (stdlib `ThreadingHTTPServer`, own SQLite store, package store), read-only hub UI in `hub/static/`, bearer-token auth, plus `hub/Dockerfile`, root `docker-compose.yml`, `hub/.env.example` and `.dockerignore`.
3. **S6-03** — client `tscmod/hub.py`, hub proxy/upload/plan/install endpoints in `tscmod/server.py`, and the client **Hub** tab in `web/*`.
4. **S6-04** — stored license-key selection in the install form and key prompt; `key_id` preview resolution without exposing the value.
5. **S6-05** — Sprint 6 tests/fixtures, documentation, version `0.6.0` and this release artifact.

## Allowlist (`tools/make_release.py`)

- `VERSION` → `0.6.0`; allowlist size 97 files (`--check`: 95/95 required present, 0 missing required, 0 missing optional).
- **Hub code/UI/config:** `hub/Dockerfile`, `hub/.env.example`, `hub/__init__.py`, `hub/server.py`, `hub/store.py`, `hub/static/{index.html,app.js,style.css}`; optional `hub/README.md` present and included.
- **Deployment:** root `docker-compose.yml` and `.dockerignore` included.
- **Manager code:** `app.py`, `TSC-ModManager.bat`, `tscmod/*.py` (now includes `hub.py`, `localisation.py`), `web/{index.html,app.js,style.css}`, `agents/{AGILE-RULES.md,team-manifest.json,validate_team.py}`, `tools/make_release.py`.
- **Tests:** `tests/test_*.py` (including `test_hub_client.py`, `test_hub_server.py`, `test_key_selection.py`, `test_localisation.py`, `test_sprint6_qa.py`), `tests/gui-smoke.cjs`, optional `tests/gui-smoke-hub.cjs` present and included, `tests/fixtures/localisation/**`.
- **Docs/process:** `README.md`, `TEAM.md`, `agile/*.md`.
- **Excluded by construction:** `*.db`/`*.sqlite*`, `*.pyc`/`__pycache__`, `hub-data/`, `packages/`/`hub/packages/`, real `.env`, `inspect/`, `dist/`, `.exe`/`.dll`, keys/certificates, archives. `hub/.env.example` is the only dot-env file and holds placeholders only. Exactly one `.bat` (`TSC-ModManager.bat`).
- **Report timing:** this report is written after the build (same convention as `RELEASE-05.md`), so it is not inside its own archive; the build ID and SHA-256 above identify exactly the current artifact.

## Build command and result

```text
cd /home/node/.openclaw/workspace-mathijs/tsc-modmanager
python3 tools/make_release.py
```

Result:

```json
{
  "archive": "/home/node/.openclaw/workspace-mathijs/tsc-modmanager/dist/TSC-ModManager-0.6.0.zip",
  "build_id": "e61831ac9e5a86fc",
  "sha256": "8ce00e523f3ce533ab9f6c860e91020f76f0e32e39a7944bf51abf1a5499c4c3",
  "files": 97
}
```

`dist/RELEASE.json` records the same `version`, `build_id`, `archive`, `archive_sha256` and all 97 per-file hashes; `dist/MANIFEST.sha256` has 97 lines. `sha256sum dist/TSC-ModManager-0.6.0.zip` independently produced the same digest.

## Archive audit

Checks run against `dist/TSC-ModManager-0.6.0.zip` with Python `zipfile` (read-only after build):

| Check | Result |
|---|---|
| SHA-256 re-computed | matches `8ce00e523f3ce533ab9f6c860e91020f76f0e32e39a7944bf51abf1a5499c4c3` |
| `zipfile.testzip()` | `None` (no CRC errors) |
| Archive size / entries | 503,693 bytes; 98 zip entries (97 files + `RELEASE.json`) |
| Top-level prefix | `tsc-modmanager/` only |
| Per-file hashes + sizes in embedded `RELEASE.json` | 97/97 match extracted bytes (0 mismatches) |
| `.bat` entries | exactly one: `tsc-modmanager/TSC-ModManager.bat` (sha256 `aa60c124bb3055ac0190ea71c44dbb2006d3c05b046c3363dc05170a9d21be5c`) |
| `inspect/` present | **no** |
| `__pycache__` / `*.pyc` / `*.pyo` present | **no** |
| `dist/` present | **no** |
| `*.db` / `*.sqlite*` / `-wal` / `-shm` / `-journal` present | **no** |
| `hub-data/`, `data/`, `packages/`, `hub/packages/` present | **no** |
| Real `.env` present | **no** (only `hub/.env.example`, placeholder token) |
| `.exe` / `.dll` / `.pem` / `.key` / `.zip` / `.7z` / `.rar` present | **no** |
| Hidden/dot files | only `tsc-modmanager/.dockerignore` and `tsc-modmanager/hub/.env.example` |
| Secret-like scan (`TSCMM_HUB_TOKEN=<value>`, 64-hex strings) | only the placeholder line in `hub/.env.example`; 64-hex matches are SHA-256 digests in historical `agile/` reports |
| Machine-specific paths (`/home/node/...`) | only inside historical `agile/` markdown records; none in runtime code, hub UI, Docker files or READMEs |
| Version in archive | `0.6.0` in `RELEASE.json`; `tscmod/__init__.py` `__version__ = "0.6.0"`; `tscmod/server.py` `APP_VERSION = "0.6.0"`; `hub/__init__.py` `HUB_VERSION = "0.6.0"`; `tools/make_release.py` `VERSION = "0.6.0"` |
| Required v0.6.0 additions present | `hub/{Dockerfile,.env.example,README.md,__init__.py,server.py,store.py,static/*}`, `docker-compose.yml`, `.dockerignore`, `tscmod/hub.py`, `tscmod/localisation.py`, `tests/{test_hub_client,test_hub_server,test_key_selection,test_localisation,test_sprint6_qa}.py`, `tests/gui-smoke-hub.cjs` |

No production file was modified during this gate; the archive was built from the existing Sprint 6 candidate tree.

## Verification from the extracted archive

All commands below ran in a disposable extraction of the artifact, **not** in the production checkout:

```text
rm -rf /tmp/rel060 && mkdir -p /tmp/rel060
python3 -c "import zipfile; zipfile.ZipFile('dist/TSC-ModManager-0.6.0.zip').extractall('/tmp/rel060')"
cd /tmp/rel060/tsc-modmanager
```

| Command | Result |
|---|---|
| `python3 -m compileall -q tscmod hub app.py` | exit 0 (`COMPILE_OK`) |
| `node --check web/app.js && node --check hub/static/app.js` | exit 0 (`NODE_CHECK_OK`) |
| `python3 agents/validate_team.py` | `VALID` (13 roles) |
| `python3 -m unittest discover -s tests -p 'test_*.py'` | **Ran 396 tests in 259.678s — OK** (baseline 119 stays green; includes `test_localisation`, `test_hub_server`, `test_hub_client`, `test_key_selection`, `test_sprint6_qa`) |
| `NODE_PATH=/tmp/tsc-linkedom/node_modules node tests/gui-smoke.cjs` | exit 0 — all eleven tabs, stored-key form/prompt with `key_id`-only requests, Hub connection/remote list/localisation preview/upload/plan/install, partial-failure results |
| `NODE_PATH=/tmp/tsc-linkedom/node_modules node tests/gui-smoke-hub.cjs` | exit 0 — 14 UI requests, 6 seeded mods; sign-in, token in sessionStorage + Bearer header only, parsed names/versions, missing-dep and cycle plans, read-only GET-only UI, sign-out/resume/stale-token handling |

`linkedom 0.18.x` was resolved from a local install at `/tmp/tsc-linkedom/node_modules`; it is a test-only dependency and is not shipped.

## Container check — unverified here

Docker is not installed in this environment:

```text
$ docker --version
/usr/bin/sh: 1: docker: not found
$ docker compose version
/usr/bin/sh: 1: docker: not found
$ docker compose config
exit 127 — docker: not found
```

**No image build or compose validation is claimed.** The release candidate contains `hub/Dockerfile`, `docker-compose.yml`, `hub/.env.example` and `.dockerignore` as reviewed, but the following remain to be run where Docker exists:

```text
cd <repo root>
TSCMM_HUB_TOKEN=$(openssl rand -hex 32) docker compose config
docker build -f hub/Dockerfile -t tscmod-hub:0.6.0 .
# start against a disposable /data volume, then upload/download a synthetic ZIP
```

## Remaining unverified checks (Mathijs / live environment)

1. **TrueNAS/HexOS deployment:** dataset creation, `PUID`/`PGID` 568 ownership (`chown -R 568:568 <dataset>`), compose up, hub UI at `:8088`, reboot persistence, backup of `hub.db` + `packages/`.
2. **Docker:** `docker compose config`, `docker build -f hub/Dockerfile`, container start, healthcheck, non-root write access to the mounted volume, upload/download round-trip.
3. **Windows:** launcher `TSC-ModManager.bat`, registry registration, local install/update/uninstall and Fresh Start/reset flows with the shipped zip.
4. **Real browser:** large-package upload/download, dependency install with real packages, token entry/forget flows.
5. **Real encrypted package with a stored key:** preview and install linking, confirming no key value appears in UI/response/activity log.
6. **Real dependency chain:** upload dependency-first, plan preview, install order and skip-by-SHA on a second run.
7. **Reverse proxy/TLS** for remote access (not terminated by the app; LAN/VPN or proxy recommended).

## Gate verdict

**Release candidate built and self-verified; client acceptance (`agile/CLIENT-VERDICT-08.md`) is the next gate.** Build ID `e61831ac9e5a86fc`, SHA-256 `8ce00e523f3ce533ab9f6c860e91020f76f0e32e39a7944bf51abf1a5499c4c3`, 97 allowlisted files (98 entries). Archive audit is clean: no DB, packages, real `.env`, `hub-data/`, `inspect/` or caches; exactly one `.bat`. Full suite and both GUI smokes pass from the extracted archive. Docker and live TrueNAS/HexOS/Windows/browser checks remain unverified as listed above.
