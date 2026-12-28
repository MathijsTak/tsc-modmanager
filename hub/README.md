# TSC Mod Hub

The optional central package library for TSC Mod Manager. It is
a standalone Python standard-library service with its **own** SQLite database
and package directory. It never opens, migrates or changes the local manager
database, and the manager never opens the hub database. Only the localisation
parser (`tscmod/localisation.py`) is shared.

The NAS Hub is read-only in the browser: it lists mods and previews dependency
plans. In the local manager, start publishing from **Installed mods** and
install from **Hub → Browse / Install**. The manager never sends its stored
token to a web page; the Hub UI asks you to enter it for that tab only.

## Contents

- `server.py` — `ThreadingHTTPServer`, bearer auth, API and static UI.
- `store.py` — SQLite metadata, package storage and dependency plans.
- `static/` — read-only hub UI (`index.html`, `app.js`, `style.css`).
- `Dockerfile` — non-root image built from the repository root.
- `../docker-compose.yml` — TrueNAS/HexOS-friendly Compose service.
- `../tscmod/hub.py` — client used by the local manager.
- `../tscmod/server.py` — local proxy and install endpoints.

Out of scope: cloud sync, automatic upload of all local mods,
multi-user accounts or ACLs, LDAP/OIDC, deleting or editing hub mods,
automatic dependency discovery from package contents, package signing, and
TLS termination or certificate management inside the app.

## Requirements

- Docker Engine with Compose v2 on the NAS (TrueNAS SCALE/HexOS app host).
- A **local** dataset for the hub data, not an SMB or NFS share. SQLite WAL
  locking is unreliable over network filesystems.
- A bearer token of at least 16 characters, no whitespace or control
  characters. Generate one with `openssl rand -hex 32`.
- The manager runs on Windows with Python 3.11+; Python is not required on the
  NAS because the service runs in the container. When using the Windows bundle,
  extract it into a directory you trust that other users cannot write to, and
  keep the app directory trusted.

The Hub image is unchanged by the 7-Zip bundle: it does not include or
require 7-Zip. Archive preview and extraction happen in the local manager, not
on the NAS. See [Manager downloads](../README.md#manager-downloads) for the
Windows x64 candidate ZIP, its separate corresponding-source attachment, and
the external 7-Zip requirement for source installs and other platforms.

## Deploy on TrueNAS/HexOS

This pull-only Custom App targets `ghcr.io/mathijstak/tscmod-hub:0.8.0`
for the **unreleased Sprint 8 candidate**. Do not pull this tag until the
release gates pass and the matching image is published. After publication,
no repository, Dockerfile or build step is needed. For an
immutable pin, replace the image reference with
`ghcr.io/mathijstak/tscmod-hub@sha256:<published-image-digest>` using the
digest from that release, not the checksum of the manager ZIP.

### 1. Create a dedicated local dataset

In TrueNAS **Datasets**, create a dataset such as `tank/apps/tscmod-hub`.
`tank` is a fictional pool. In the YAML below, replace the **entire**
`source` path with the actual absolute mountpoint shown for your dataset
(for example `/mnt/tank/apps/tscmod-hub`). Confirm the dataset is mounted
there before deploying and match the path's exact capitalization; it is
case-sensitive. Leave `target: /data` unchanged. Use a local ZFS dataset,
not an SMB or NFS mount: SQLite WAL locking is not reliable on network
filesystems.

The app runs as non-root UID:GID `568:568`. On a new, empty, dedicated POSIX
dataset, set its owner and group to the identities with IDs `568:568` and
give only the owner read/write/traverse (`0700`). On an ACL-managed dataset,
instead grant the matching app identity read, write and traverse, inherited
by Hub files and directories where applicable; it needs to create and
remove files under `/data`. Ensure that identity can traverse parent
directories where required (traverse only, not list or write). Modify only
the intended dataset and any necessary targeted parent traversal grants.
Do not apply recursive `chown`/`chmod`, replace existing shared ACLs, run the
container as root, or make the dataset world-writable.

### 2. Install via YAML

In the TrueNAS web UI, go to **Apps → Discover Apps → ⋮ → Install via YAML**
(menu labels and location vary by version) and name the app `tscmod-hub`.
For a HexOS-managed host, use the underlying TrueNAS Apps UI. This installs
a custom app in TrueNAS's **Installed Applications** view; it does not add
the Hub to the curated HexOS app catalog.

Generate the bearer token locally in a private terminal with
`openssl rand -hex 32`. In the local install editor, replace the entire
`REPLACE WITH LOCAL SECRET` value with the generated token before saving.
The placeholder deliberately contains spaces and is not a valid token. Keep
the real YAML/config private; do not commit or share it, include it in logs,
screenshots or support bundles, or put the token in a URL. A NAS administrator
can see container environment values; don't share rendered Compose config
or full container inspection output.

```yaml
services:
  hub:
    image: ghcr.io/mathijstak/tscmod-hub:0.8.0
    user: "568:568"
    environment:
      TSCMM_HUB_TOKEN: "REPLACE WITH LOCAL SECRET"
      TSCMM_HUB_DATA_DIR: /data
      TSCMM_HUB_HOST: 0.0.0.0
      TSCMM_HUB_PORT: "8080"
    ports:
      - "8088:8080"
    volumes:
      - type: bind
        source: /mnt/tank/apps/tscmod-hub
        target: /data
        read_only: false
        bind:
          create_host_path: false
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
```

The left port (`8088`) is on the NAS. If it is already in use, change only
the left side and use that host port in your browser and checks. Leave the
container port and `TSCMM_HUB_PORT` at `8080`. The port mapping serves plain
HTTP; restrict access to a trusted LAN/VPN or use a TLS-terminating reverse
proxy without exposing the backend to the internet. The long bind syntax
refuses to create a missing host directory if you mistype the mountpoint.

### 3. Verify startup and access

Open the installed app's container status and logs. Wait for the container
to report **healthy**; its image checks `http://127.0.0.1:8080/healthz`.
Look for a startup line indicating the service is listening. If it exits,
look for a missing/invalid `TSCMM_HUB_TOKEN`, an unwritable `/data`, or an
invalid bind host/port. If it never starts, check deployment events for a
missing bind source, image pull failure or an already allocated host port;
these may not appear in the Hub logs. Inspect logs locally and redact
anything sensitive before sharing.

From a trusted client, replace `nas.example` with your NAS hostname (and
`8088` if changed):

```sh
curl -sS -i http://nas.example:8088/healthz
curl -sS -o /dev/null -w '%{http_code}\n' http://nas.example:8088/api/health
```

Expect HTTP `200` with a body of `{"ok": true}` from `/healthz`, and `401`
from `/api/health` without a token. The root path `/` serves the public
sign-in page, so it is **not** the `401` test. To check authenticated access
without putting the token in a command, open `http://nas.example:8088/` on
the trusted network, enter the token in the sign-in form and confirm the
mod list loads (it may be empty on first start).

The read/write bind keeps `hub.db` and `packages/` on the dataset through
container restarts or replacements. Keep the same mount during upgrades
and do not delete the dataset when removing the app. This runbook has not
been live-tested on TrueNAS/HexOS.

### Docker Compose alternative (pull only)

On a Docker host with Compose v2, save the same YAML as `hub-compose.yml`
in a private directory outside the repository, readable only by the local
operator. Replace the mountpoint and token as above, and run only after the
`0.8.0` image is published:

```sh
docker compose -f hub-compose.yml pull hub
docker compose -f hub-compose.yml up -d --no-build hub
docker compose -f hub-compose.yml ps hub
docker compose -f hub-compose.yml logs --tail=50 hub
```

Use the same health and sign-in checks. This is an alternative to the Apps
UI, not a second deployment to run alongside it on the same dataset.

If you already have the repository, its [`docker-compose.yml`](../docker-compose.yml)
pins the same candidate image, `ghcr.io/mathijstak/tscmod-hub:0.8.0`.
After the image is published, copy
`hub/.env.example` to `.env` in the repository root, keep it readable only by
the local operator, and set `TSCMM_HUB_TOKEN` to your generated secret and
`TSCMM_HUB_DATA` to the existing absolute dataset mountpoint. This file uses
short bind syntax, so verify the exact mountpoint yourself before starting.
`TSCMM_HUB_PORT` is the host port (default `8088`); `PUID`/`PGID` default
to `568:568` and must match your dataset permissions. Do not share `.env`
or rendered configuration. From the repository root:

```sh
docker compose config --quiet
docker compose pull hub
docker compose up -d --no-build hub
docker compose ps hub
```

## Configuration reference

Repository Compose variables (read from `.env` or the environment;
the pull-only YAML above sets container values directly):

| Variable | Default | Purpose |
|---|---|---|
| `TSCMM_HUB_TOKEN` | required | Bearer token for every `/api/*` request. At least 16 characters, no whitespace/control characters. |
| `TSCMM_HUB_PORT` | `8088` | Host port published to the container's port 8080. |
| `TSCMM_HUB_DATA` | `./hub-data` | Host directory mounted at `/data`. On TrueNAS/HexOS use an absolute local dataset path. |
| `TSCMM_HUB_MAX_UPLOAD_MB` | `2048` | Maximum accepted package size in MB. |
| `PUID` / `PGID` | `568` / `568` | Runtime uid/gid for files in the data volume. |

Container settings:

| Variable | Default | Purpose |
|---|---|---|
| `TSCMM_HUB_DATA_DIR` | `/data` | Directory holding `hub.db` and `packages/`. |
| `TSCMM_HUB_HOST` | `0.0.0.0` | Bind address inside the container. |
| `TSCMM_HUB_PORT` | `8080` | Bind port inside the container. |

The compose service also sets `no-new-privileges` and a health check against
`http://127.0.0.1:8080/healthz`. By default the image runs as the non-root
`hub` user (uid/gid 568); Compose's `PUID`/`PGID` override the runtime
uid/gid. The image copies only the hub package, its static UI and the two
permitted manager files. No database, uploaded package, `.git`, `inspect/`,
key or `.env` file is copied into the image.

## Data layout, backup and restore

```text
/data/
  hub.db                 SQLite metadata (WAL mode)
  hub.db-wal, hub.db-shm  present while the database is open / after writes
  packages/
    <sha-prefix>/<sha>.<ext>
```

The package file is named by its SHA-256; metadata records the original
filename, size, checksum, parsed name/version, provider, product, category and
dependency slugs. The database schema is created idempotently, and a restart
preserves metadata and packages.

For a consistent backup, stop the installed app in TrueNAS, or use
`docker compose -f hub-compose.yml stop hub` for the pull-only Compose
installation. Back up the **whole** dataset at its actual mountpoint,
then start the app again (`docker compose -f hub-compose.yml start hub`
for that Compose installation).

Do not copy `hub.db` on its own while the service is running; include the
`-wal`/`-shm` sidecars or stop the container. Restore by stopping the
container, replacing the dataset contents, restoring ownership
(`568:568` by default) and starting again. Backups may contain private vendor
packages and metadata; keep them private.

## Security model and limits

- **Token:** required at startup; compared with a constant-time comparison;
  sent only as `Authorization: Bearer …`. Failures return `401` without
  echoing the token. Tokens are never placed in URLs, response bodies, HTML,
  logs or error messages by the Hub. To rotate, change `TSCMM_HUB_TOKEN` in
  the local app YAML (or `.env` for repository Compose), redeploy/recreate the
  container, then update the manager's saved token.
- **Transport:** the app serves plain HTTP and does not terminate TLS. The
  bearer token is therefore cleartext on plain HTTP. Use a trusted LAN or VPN,
  or put a TLS-terminating reverse proxy in front and publish only the proxy.
  The proxy must forward `Authorization` and should not log it. No CORS headers
  are sent; keep UI and API on one origin.
- **Browser storage:** the hub UI keeps the token in this tab's
  `sessionStorage`, sends it as a header, and never writes it to the URL, DOM
  text or console. Closing the tab drops the session; re-enter the token.
- **Headers:** static and API responses send `X-Content-Type-Options:
  nosniff`, a restrictive `Content-Security-Policy` and `Referrer-Policy:
  no-referrer`.
- **Uploads:** raw streamed bodies only, exact `Content-Length`, the configured
  size cap, SHA-256 verification, a private temp file and atomic rename.
  Filenames are basenames with `.zip`, `.rwp`, `.rpk`, `.rdp`, `.exe`, `.7z`
  or `.rar`; traversal, control characters and reserved names are rejected.
  Packages are stored and served, never executed.
- **No accounts:** anyone with the token has full read/upload API access.
  There are no per-user permissions, no delete endpoint and no edit endpoint.
  The browser UI has no upload or delete control.
- **Read-only UI:** the static shell is public but contains no mod data; the
  list and plans require a valid token.

## API (v1)

The browser UI is read-only; the API is not. It has read endpoints plus the
metadata/package upload used by the manager, and no delete or edit endpoint.
The manager's tracked-only publishing flow uses the same v1 metadata
reservation and package transfer. Existing API clients can still use the
documented package formats; this is not a local-file picker in the manager.
All `/api/*` calls require `Authorization: Bearer <token>`; a missing or bad
token gets `401`. The health probe `/healthz` and static sign-in shell are
public. JSON request bodies are capped at 1 MiB. A mod reference may be its
numeric id or slug.

| Method and path | Behaviour |
|---|---|
| `GET /healthz` | Public. `{ok: true}` only. |
| `GET /api/health` | `{ok, version, mods, packages}`; no filesystem paths. |
| `GET /api/mods` | `{ok, mods:[…]}`. Each item has `id`, `slug`, display `name` and `version`, `provider`, `product`, `category`, `filename`, `size_bytes`, `sha256`, `state` (`reserved`/`ready`), resolved `dependencies` (`slug`, `name`, `missing`) and timestamps. No package bytes. |
| `GET /api/mods/{id}` | `{ok, …mod}` with `parsed_name`, `parsed_version`, `localised_raw`, plus `upload_url` while the record is reserved. |
| `POST /api/mods` | JSON metadata; returns `201 {ok, id, slug, upload_url}`. Required: `filename`, `size`, `sha256`. Optional: `name`, `version`, `provider`, `product`, `category`, `dependencies` (list of hub slugs), `localised` (string, mapping or list). Duplicate SHA-256 `409`; self-dependency `400`; invalid types/lengths `400`. |
| `PUT /api/mods/{id}/package` | Raw `application/octet-stream` with the exact reserved `Content-Length`; checksum must match. Returns `200 {ok, mod}`. `400` length/checksum mismatch, `409` already uploaded, `411` missing length, `413` over the cap. No partial file remains. |
| `GET /api/mods/{id}/package` | Streams the package with `Content-Length`, `X-Content-SHA256` and a safe `Content-Disposition`; `404` when absent. The data directory path is never revealed. |
| `GET /api/mods/{id}/plan` | `{ok, installable, mods, missing, cycle}`. `mods` is dependency-first, selected mod last, deduplicated; `missing` lists `{slug, name}`; `cycle` lists participating slugs. No package bytes. |

Example v1 create/upload flow for API clients (not the manager's workflow):

```sh
TOKEN='<your token>'
HUB='http://nas:8088'

curl -sS -H "Authorization: Bearer $TOKEN" "$HUB/api/mods"

curl -sS -X POST "$HUB/api/mods" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"filename":"Route.zip","size":12345,"sha256":"<sha256>",
       "name":"Apeldoorn -> Amersfoort -> Utrecht","version":"2.0",
       "provider":"Example","product":"Route","category":"freeware",
       "dependencies":["asset-pack"],
       "localised":"[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"}'

curl -sS -X PUT "$HUB/api/mods/7/package" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @Route.zip
```

If `localised` is supplied, the hub parses it and uses a non-empty parsed
name/version over the explicit `name`/`version` fields. The list exposes the
resulting display name/version; the detail record keeps `parsed_name`,
`parsed_version` and `localised_raw`.

## Web UI

Open `http://<nas>:8088/`. The sign-in form asks for the token; a missing or
invalid token shows a plain sign-in state with no mod data. After sign-in:

- the table lists mods with display name/version, provider, category, size,
  upload state and dependency chips (missing dependencies are visibly
  distinct);
- search filters the table; refresh reloads it;
- selecting a mod shows its detail, raw localised text and **Preview
  dependency plan**;
- the plan is ordered dependencies first, selected last, with size, missing
  dependencies and cycle state.

The page is read-only. Uploads and installs happen in the manager. Controls
are keyboard reachable with visible focus and labelled form fields.

## Client workflow

The local manager separates **Hub → Browse / Install** (ready packages,
dependency plans and installs) from **Hub → Publish** (review of a tracked
installed mod). Start the review from **Installed mods → Details → Upload to
Hub**. There is no ZIP or EXE picker in the publish view.

1. In the manager, open **Hub → Connection settings**, enter the URL and
   token, and choose **Save**. **Test connection** reports the Hub version. The
   token is stored in the local manager database and redacted from settings
   responses; leave the field blank on later saves to keep it. **Forget token**
   clears it and leaves the URL saved.
2. In **Browse / Install**, select a mod and **Preview dependency plan**.
   "Already installed" is based on a local installed mod with the same
   source SHA-256. Plans use explicit Hub dependency metadata; the manager
   does not infer links from package files or route scans or add them during
   tracked publishing. Missing dependencies and cycles block installation.
3. **Install with dependencies** downloads every planned package to a private
   temp directory, verifies size and SHA-256, then analyses and commits in
   dependency-first order. A package whose SHA-256 matches an installed mod is
   skipped. It stops at the first failure; earlier successful installs are not
   rolled back, and per-mod results remain visible. Only one hub install runs
   at a time (`409` while busy). The temp directory is removed in a `finally`
   block. No local database replacement, cloud sync or automatic upload
   happens.

### Publish a tracked installed mod

In the local manager, open **Installed mods → Details → Upload to Hub**.
Review the mod name/version, full Hub destination URL, tracked paths, full file
count and total size. The destination is the full normalized credential-free
URL, including any deployment path. Large lists are shown in bounded pages and
must all be viewed (**Show next files**) before consenting; the upload includes
all verified tracked files. Anyone with Hub access may be able to download the
package. Confirm you have permission to redistribute the files, then
separately choose
**Upload to Hub**. Reviewing or choosing **Cancel review** sends nothing. If
the destination or manifest changes or the review expires, choose **Review
again** and confirm redistribution again.

Before contacting the Hub to publish, the manager rechecks the manifest and
builds a private temporary ZIP from only the active tracked files. It refuses
incomplete records, missing files, files that no longer match their recorded
size or SHA-256, and unsafe paths (including symlinks or junctions). The ZIP
does not include untracked files, the original installer or archive, or the
manager's stored keys. The ZIP is cleaned up and the local install is unchanged.
The manager shows labelled activity indicators and status text for Hub loads,
plans, installs and tracked uploads, without a percentage when no total is
known. If an upload outcome is uncertain, check the Hub listing before trying
again; there is no automatic retry.

The Hub tab currently sends no key/password override during install. A
password-protected hub package cannot be installed from that tab yet; the
install reports the failure. `/api/hub/install` accepts an `overrides` object
with `key_id` or `password` for scripted use, and a stored key is resolved on
the local backend.

## Localisation parsing

`tscmod/localisation.py` is pure stdlib and has no I/O. `parse_fragment`
accepts a display string, a `{language: text}` mapping, a list of
`{language, text}` records, or a pasted block:

```text
cUserLocalisedString
{
    # English first
    en = "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"
    nl = "Apeldoorn -> Amersfoort -> Utrecht"
}
```

An explicit, usable route-name field takes precedence. Otherwise the first
usable value wins in this order: `en`, `en-*`, `english`, then other languages
in input order. Non-English route text is preserved and `fallback_used` is
true when a non-English language fallback is chosen. The result keys are
`raw`, `english`, `language_used`, `fallback_used`, `name`, `version`,
`version_raw` and `segments`. Empty or unusable text yields no route name.

`parse_display_string` extracts a leading bracketed version (`[V2.0]`,
`[v2.0]`, `[V 2.0]`, `[Version 2.0]`, `[2.0]`, optionally followed by `->`)
or a trailing bracketed or standalone version such as `V2.0` or `Version 2.0`.
`version` is the numeric part; `version_raw` keeps the written token. Version
markers are not route segments. Usable segments are joined with ` -> ` and
apostrophes are preserved; malformed separators yield no name. A bare `2.0`,
a year such as `2024`, `Village`, or a `V2` inside a word is not a version.

| Input | name | version |
|---|---|---|
| `[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht` | `Apeldoorn -> Amersfoort -> Utrecht` | `2.0` |
| `'t Hart van Nederland V2.0` | `'t Hart van Nederland` | `2.0` |
| `[v1.2.3] Foo` | `Foo` | `1.2.3` |
| `Foo` | `Foo` | `""` |
| `V2.0` | `""` | `2.0` |
| `Village Line` | `Village Line` | `""` |

## Stored license-key selection

The local manager's install form has a **Stored license key** select and a
separate one-off key/password field. Selecting a stored key and typing a value
blocks analysis, and the request sends only one of `key_id` or `password`. The
key prompt offers the same stored-key list plus **Type a new key/password**,
retries the preview once, and keeps a stored key selected for the commit link.
Cancel sends nothing.

An archive password opens a protected package during local analysis; it can
come from a stored key or a one-off value. This does not use the clipboard.
For a serial required by a vendor installer, select a stored key in **Install
package** and press **Copy selected vendor key** before starting the installer.
In a run-required preview, use **Existing local key** and the same copy button
before **Run trusted installer**. The button is disabled until a stored key is
selected. Paste the serial into the vendor prompt yourself. The manager does
not copy or paste on selection, preview or launch, and queued packages do not
inherit the previous key selection.

Stored values are not displayed, logged, bundled in tracked ZIPs or sent to
the NAS Hub. Keys are plaintext in the local SQLite database; keep its
directory private.

## Tests

Run from the repository root:

```sh
python3 -m unittest tests.test_localisation -v
python3 -m unittest tests.test_hub_server -v
python3 -m unittest tests.test_hub_client tests.test_key_selection tests.test_sprint6_qa -v
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m compileall -q tscmod hub app.py
node --check web/app.js
node --check hub/static/app.js
node --check tests/gui-smoke.cjs
node --check tests/gui-smoke-hub.cjs
```

The GUI smoke tests (`tests/gui-smoke.cjs` and `tests/gui-smoke-hub.cjs`) need
`linkedom`. Install it outside the repository and point `NODE_PATH` at its
`node_modules`:

```sh
npm install --prefix /tmp/tsc-gui-smoke linkedom
NODE_PATH=/tmp/tsc-gui-smoke/node_modules node tests/gui-smoke.cjs
NODE_PATH=/tmp/tsc-gui-smoke/node_modules node tests/gui-smoke-hub.cjs
```

The hub smoke loads `hub/static/index.html` and `hub/static/app.js` against a
disposable hub server (it needs `python3` on `PATH`) and checks sign-in, token
storage, the mod list/detail view, dependency plans, search and sign-out. On
Windows Command Prompt: `set "NODE_PATH=C:\path\to\node_modules"`, then
`node tests\gui-smoke.cjs` and `node tests\gui-smoke-hub.cjs`. Both are
DOM/API smoke tests, not browser render checks.

For a separate development source-build check (not the release install):

```sh
docker build -f hub/Dockerfile -t tscmod-hub:local-test .
```

This Docker check was not run for this runbook. A source build does not
verify that the release image can be pulled from GHCR.

## Unverified checks

These need a real deployment and are not proven by the local test suite:

- Docker image build, Compose startup, health check and container restart on
  TrueNAS/HexOS.
- Dataset ownership (`PUID`/`PGID` 568) and persistence across a host reboot.
- Backup and restore of a live dataset.
- Reverse proxy/TLS termination, VPN access, and proxy logs free of the
  bearer token.
- A real browser upload of a large package and a real encrypted package with
  a stored key.
- A real dependency chain and a second install skipping the installed
  dependency.
- Windows manager Hub tab flows, vendor GUI installer key copying, and
  non-English Windows console text.

Use disposable data, synthetic packages and dummy keys. Record the exact
command and result; report a skipped Docker check as unverified.

## Troubleshooting

| Symptom | Check |
|---|---|
| Container exits with a token error | `TSCMM_HUB_TOKEN` is set, at least 16 characters, and has no spaces/control characters. |
| Container exits with a data-directory error | Check the exact local mountpoint and its permissions for UID:GID `568:568` (or the configured identity), including targeted parent traversal. Do not change ownership recursively. |
| `401 Unauthorized` in the UI | Token mismatch or rotated. Re-enter the current token and check the local app configuration privately. |
| `port is already allocated` | Change the left side of `8088:8080` in the pull-only YAML (`TSCMM_HUB_PORT` in `.env` for repository Compose), then redeploy. |
| `413` on upload | Package exceeds `TSCMM_HUB_MAX_UPLOAD_MB` (default 2048 MB) or the manager's 2048 MB cap. |
| `409` on upload | A package with the same SHA-256 already exists. There is no delete endpoint in v1; use the existing record or a different build. |
| Plan says a dependency is missing | Upload the dependency first (and its dependencies), then refresh the plan. |
| Plan reports a cycle | The dependency metadata is cyclic. There is no edit endpoint in v1; upload a corrected build with different dependency metadata. |
| SQLite `database is locked` or I/O errors | Move the dataset off SMB/NFS to a local ZFS dataset; keep the container as the only writer. |
| UI shows no mods | Sign in with a valid token; check the manager's **Test connection** and the local container logs. A new Hub has no mods yet. |
| Browser loses the session on a new tab | Expected: the hub token lives in `sessionStorage` for the current tab only. Re-enter it. |
| A protected package fails on hub install | The current Hub tab sends no key override; install a local copy through the normal install flow or wait for a future UI change. |

## Out of scope

Cloud sync; automatic upload of all local mods; multi-user accounts, ACLs or
per-user permissions; LDAP/OIDC; replacing or merging the local manager
database; automatic dependency discovery from package contents; editing
uploaded mod metadata or dependencies; deleting hub mods; TLS termination,
reverse-proxy configuration or certificate management inside the app; code
signing.
