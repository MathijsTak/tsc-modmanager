# TSC Mod Hub

The optional central package library for TSC Mod Manager, version 0.6.0. It is
a standalone Python standard-library service with its **own** SQLite database
and package directory. It never opens, migrates or changes the local manager
database, and the manager never opens the hub database. Only the localisation
parser (`tscmod/localisation.py`) is shared.

The hub is read-only in the browser: it lists mods and previews dependency
plans. Uploads and installs go through the manager's **Hub** tab. The manager
never sends its stored token to a web page; the hub UI asks you to enter the
same token directly, for that tab only.

## Contents

- `server.py` — `ThreadingHTTPServer`, bearer auth, API and static UI.
- `store.py` — SQLite metadata, package storage and dependency plans.
- `static/` — read-only hub UI (`index.html`, `app.js`, `style.css`).
- `Dockerfile` — non-root image built from the repository root.
- `../docker-compose.yml` — TrueNAS/HexOS-friendly Compose service.
- `../tscmod/hub.py` — client used by the local manager.
- `../tscmod/server.py` — local proxy and install endpoints.

Out of scope for 0.6.0: cloud sync, automatic upload of all local mods,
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
  NAS because the service runs in the container.

## Deploy on TrueNAS/HexOS

The Compose file builds from the repository root and needs the `hub/`,
`tscmod/__init__.py` and `tscmod/localisation.py` paths. Put the repository or
release archive on the NAS before starting.

### 1. Create the dataset

Create a local dataset such as `/mnt/tank/apps/tscmod-hub`. Apps datasets
normally use uid/gid `568:568`; if you use another owner, set `PUID`/`PGID`
accordingly. The directory must be writable by the container user.

```sh
sudo mkdir -p /mnt/tank/apps/tscmod-hub
sudo chown -R 568:568 /mnt/tank/apps/tscmod-hub
sudo chmod 770 /mnt/tank/apps/tscmod-hub
```

Do not point this at an SMB/NFS mount. A local ZFS dataset is the supported
layout.

### 2. Configure the environment

From the repository root:

```sh
cp hub/.env.example .env
openssl rand -hex 32
```

Paste the generated value into `TSCMM_HUB_TOKEN` in `.env`. Set the dataset
path and, if needed, the host port:

```dotenv
TSCMM_HUB_TOKEN=<output of openssl rand -hex 32>
TSCMM_HUB_DATA=/mnt/tank/apps/tscmod-hub
TSCMM_HUB_PORT=8088
TSCMM_HUB_MAX_UPLOAD_MB=2048
PUID=568
PGID=568
```

`.env` is ignored by git and by the Docker build context. Never commit it or
paste the token into a URL, chat, screenshot or support bundle.

### 3. Start and check

```sh
docker compose up -d --build
docker compose ps
docker compose logs -f hub
curl http://127.0.0.1:8088/healthz
```

The host port is `${TSCMM_HUB_PORT:-8088}`; the container always listens on
8080. Open `http://<nas-address>:8088/`, sign in with the token, and confirm
the read-only mod list appears. A healthy service logs a listening line and
the health check reaches `/healthz`; startup errors are plain and never print
the token.

Useful commands:

```sh
docker compose restart hub          # restart without rebuilding
docker compose down                 # stop and remove the container
docker compose build --pull         # rebuild after an upgrade
docker compose up -d                # start the rebuilt image
docker compose logs --tail=200 hub  # recent logs
```

Startup refuses a missing or too-short token, a token with whitespace or
control characters, an unwritable data directory, or an invalid bind host or
port.

## Configuration reference

Compose variables (read from `.env` or the environment):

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

For a consistent backup, stop the hub first, then copy the whole dataset:

```sh
cd /path/to/tsc-modmanager
docker compose stop hub
tar czf /path/to/backup/tscmod-hub-$(date +%F).tar.gz \
  -C /mnt/tank/apps tscmod-hub
docker compose start hub
```

Do not copy `hub.db` on its own while the service is running; include the
`-wal`/`-shm` sidecars or stop the container. Restore by stopping the
container, replacing the dataset contents, restoring ownership
(`568:568` by default) and starting again. Backups may contain private vendor
packages and metadata; keep them private.

## Security model and limits

- **Token:** required at startup; compared with a constant-time comparison;
  sent only as `Authorization: Bearer …`. Failures return `401` without
  echoing the token. Tokens are never placed in URLs, response bodies, HTML,
  logs or error messages. To rotate, change `TSCMM_HUB_TOKEN` in `.env` and
  recreate the container (`docker compose up -d`), then update the manager's
  saved token.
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
All `/api/*` calls require `Authorization: Bearer <token>`; a missing or bad
token gets `401`. `/healthz` is the only public endpoint. JSON request bodies
are capped at 1 MiB. A mod reference may be its numeric id or slug.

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

Typical create/upload flow:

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

1. In the manager, open **Hub**. Enter the URL and token and **Save**. **Test
   connection** calls the hub health endpoint and reports its version. The
   token is stored in the local manager database and redacted from settings
   responses; leave the field blank on later saves to keep it. **Forget token**
   clears it and leaves the URL saved.
2. **Upload a local package** with a local path (not a link), an allowed
   extension and optional metadata. Dependencies are selected from the current
   remote list as hub slugs. The localisation textarea parses as you type and
   shows the resulting name/version before upload. A non-empty parsed name or
   version from that fragment overrides the explicit name/version fields in
   the hub record; explicit values are used only where parsing yields nothing.
3. **Upload dependencies first.** A package can be uploaded while a dependency
   is missing, but its plan reports the missing slug and it is not installable
   until that dependency is present. Dependencies are explicit metadata, not
   discovered from package files. Cycles are reported by slug.
4. Select a mod and **Preview dependency plan**. "Already installed" is based
   on a local installed mod with the same source SHA-256.
5. **Install with dependencies** downloads every planned package to a private
   temp directory, verifies size and SHA-256, then analyses and commits in
   dependency-first order. A package whose SHA-256 matches an installed mod is
   skipped. It stops at the first failure; earlier successful installs are not
   rolled back, and per-mod results remain visible. Only one hub install runs
   at a time (`409` while busy). The temp directory is removed in a `finally`
   block. No local database replacement, cloud sync or automatic upload
   happens.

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

English fallback is exact `en`, then `en-*`, then `english`, then the first
non-empty language in input order. `fallback_used` is true whenever the chosen
tag is not English. The result keys are `raw`, `english`, `language_used`,
`fallback_used`, `name`,
`version`, `version_raw` and `segments`. Malformed input returns an empty
result instead of raising.

`parse_display_string` extracts a leading bracketed version (`[V2.0]`,
`[v2.0]`, `[V 2.0]`, `[Version 2.0]`, `[2.0]`, optionally followed by `->`)
or a trailing standalone `V2.0`/`v2.0`/`Version 2.0`. `version` is the numeric
part; `version_raw` keeps the written token. Chains are split on `->`, empty
pieces dropped, and joined with ` -> `; apostrophes are preserved. A bare
`2.0`, a year such as `2024`, `Village`, or a `V2` inside a word is not a
version.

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

A stored key is resolved inside the local backend and passed to the installer
only as its internal password. The value never appears in the plan, response,
warnings, activity log, UI or an exception; the only key-related field in the
response is the numeric `key_id`. `/api/keys` never returns values.

A stored key (or a one-off key typed in the form or prompt) is used to open a
password-protected ZIP archive or an EXE payload unpacked with 7-Zip during
preview; the committed files come from that preview, and the value is not
written to the plan. A vendor GUI installer cannot have its serial field
filled automatically: use **License keys → Copy** (or **Copy linked key** in a
mod's Details) and paste it into the vendor window. Where the platform
supports it, the manager may copy the linked key to the clipboard when it
launches the installer; that is only a clipboard convenience, not auto-fill.
Keys are plaintext in the local SQLite database; keep its directory private.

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

Docker checks require a working daemon:

```sh
docker compose config
docker build -f hub/Dockerfile -t tscmod-hub:0.6.0 .
```

Docker is not installed in this development environment, so these were not
run here.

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
| Container exits with a data-directory error | The dataset path exists, is writable by `PUID`/`PGID`, and is a local filesystem. Run `chown -R 568:568 <dataset>`. |
| `401 Unauthorized` in the UI | Token mismatch or rotated. Re-enter the current token; check that `.env` is the file Compose actually reads. |
| `port is already allocated` | Change `TSCMM_HUB_PORT` in `.env` and recreate the container. |
| `413` on upload | Package exceeds `TSCMM_HUB_MAX_UPLOAD_MB` (default 2048 MB) or the manager's 2048 MB cap. |
| `409` on upload | A package with the same SHA-256 already exists. There is no delete endpoint in v1; use the existing record or a different build. |
| Plan says a dependency is missing | Upload the dependency first (and its dependencies), then refresh the plan. |
| Plan reports a cycle | The dependency metadata is cyclic. There is no edit endpoint in v1; upload a corrected build with different dependency metadata. |
| SQLite `database is locked` or I/O errors | Move the dataset off SMB/NFS to a local ZFS dataset; keep the container as the only writer. |
| UI shows no mods | Sign in with a valid token; check `/api/health` and `docker compose logs hub`. |
| Browser loses the session on a new tab | Expected: the hub token lives in `sessionStorage` for the current tab only. Re-enter it. |
| A protected package fails on hub install | The current Hub tab sends no key override; install a local copy through the normal install flow or wait for a future UI change. |

## Out of scope

Cloud sync; automatic upload of all local mods; multi-user accounts, ACLs or
per-user permissions; LDAP/OIDC; replacing or merging the local manager
database; automatic dependency discovery from package contents; editing
uploaded mod metadata or dependencies; deleting hub mods; TLS termination,
reverse-proxy configuration or certificate management inside the app; code
signing.
