# TSC Mod Manager

A Windows-first, local browser GUI for managing Train Simulator Classic
(RailWorks) add-ons. Preview package changes, track and verify installed
files, and check saved route and scenario references. An optional central hub
(Docker) can hold a shared package library on a NAS; the local manager remains
the only thing that installs into RailWorks.

## Quick start

1. Install **Python 3.11 or newer** (needed for legacy ZIP filename encoding).
   No third-party Python packages are required to run the app.
2. On Windows, double-click **`TSC-ModManager.bat`** (the only launcher) or run
   `py -3 app.py` from this folder. With Python on `PATH`, `python app.py` also
   works. The `.bat` forwards any extra arguments to `app.py`, for example
   `TSC-ModManager.bat --fresh`. Open the URL printed in the terminal if the
   browser does not open automatically. It normally starts at
   `http://127.0.0.1:8765/` and may choose a nearby port if that one is busy.
   Press Ctrl+C in the terminal to stop it.
3. In **Settings**, confirm the **RailWorks folder** that contains `Assets/`
   and `Content/`, then **Save settings**. The status line below the field
   says whether the folder is valid and whether `serz.exe` was found. If
   **Browse…** is unavailable, or to select a package folder, paste the full
   path.
4. Go to **Install package → Analyse**. Check the destination paths, conflicts
   and warnings before **Install**. Use **Advanced mapping and ZIP encoding**
   and analyse again if the wrapper, destination prefix or names need fixing.
   **Discard preview** leaves the game files untouched. In **Installed mods**,
   use **Details**, **Verify**, or **Uninstall**.

The app accepts folders and ZIP-compatible **`.zip`, `.rwp`, `.rpk`, and
`.rdp`** packages. For `.7z`, `.rar`, non-ZIP variants and other containers,
follow the vendor's unpacking instructions outside the manager, then point it
at the extracted folder. For a native RWP that cannot be previewed, use
RailWorks Utilities as directed by the vendor. If a 7-Zip path is configured,
EXE installers are first inspected with 7-Zip (and a vendor key/password prompt
appears when the package is protected); without 7-Zip they launch in
run-and-capture mode. For an unknown `.rdp` variant, confirm the extension or
provide a non-sensitive sample before assuming support. Unpack multiple nested
packages separately and preview them one at a time.

## Fresh Start

Use Fresh Start for a clean RailWorks install or when you want a new, empty
mod database. It starts the app with a fresh, empty database and does not
reuse or modify an existing manager data directory.

- Launch with **`TSC-ModManager.bat --fresh`** or `python app.py --fresh`.
  This creates a new data directory named `TscModManager-Fresh-YYYYMMDD-HHMMSS`
  (UTC) under the normal data parent (on Windows, `%LOCALAPPDATA%`) and points
  the app at it. A same-second collision gets a unique suffix instead of
  reusing an existing directory. The new directory starts with an empty
  `modmanager.db` and `fresh_start=1` in its settings. If you also pass
  `--data "C:\path"`, that path is used as the parent, never as the target
  directory itself. `TSC-ModManager.bat` is the single launcher and forwards
  its arguments to `app.py`, so the same flags (`--fresh`, `--data`, `--port`,
  `--no-browser`) work there.
- The **Fresh Start** tab shows a clean-setup checklist computed from the
  current state: RailWorks root valid, baseline scan done, package library
  configured, no legacy adopted mods, and first package installed. Each item
  links to the relevant tab or action (**Settings**, **Scanner**, **Install
  package**). The checklist is a guide, not a gate; the normal tabs remain
  usable before it is complete.
- **Adoption tools are optional.** For a fresh install you can skip **Adopt
  library mods** and the other adoption tools.
- **Fresh Start reset** archives the current manager data only: `modmanager.db`,
  `staging/`, `backups/` and `trash/` are moved into an
  `archive-YYYYMMDD-HHMMSS` folder (UTC) inside the manager data directory
  (absent folders are skipped), then a fresh empty database is created with
  `fresh_start=1`. The manager data directory is the one shown on the
  **Manager data** card, not a fixed `data/` path in the app folder. Archives
  are kept until you remove them yourself; the app never deletes them. Reset
  never touches, uninstalls or deletes game files under RailWorks. Reset is
  refused with an error if the manager data directory overlaps the RailWorks
  folder (the same path, or one inside the other), so archives are never
  written into the game tree.
- The same reset is available without Fresh Start: **Settings → Manager data →
  Remove manager data…**. That button opens the identical reset modal and
  calls the same reset. The **Fresh Start** tab keeps its **Fresh Start
  reset…** button; both archive manager data only, keep archives until you
  remove them manually, and never uninstall or delete game files.
- **Archives may contain secrets:** each `archive-*` folder inside the manager
  data directory holds a full copy of the previous SQLite database, including
  any plaintext license keys and settings stored at the time of the reset.
  Keep archives private and local (not in shared or synced folders), and
  delete them manually when they are no longer needed.
- The reset modal requires typing exactly `FRESH` (case-sensitive). **Keep
  settings** and **Keep keys** are optional and off by default; when off, the
  prior settings or license keys remain only in the archive. A reset is
  refused with an error while a scan is running.
- **Not yet verified here:** `TSC-ModManager.bat`, `--fresh` and the reset flow
  have not been run on Windows. Check them there with a disposable RailWorks
  tree, synthetic packages and dummy keys only.

## RailWorks registry (Settings)

The **Settings** tab has a **RailWorks registry** card. It reads and, on
request, writes the same registry values as the Just Trains
`RegDetectandFix` / `RW3RegFix` tool, so other RailWorks tools and utilities
find your install.

- Target key: `HKEY_LOCAL_MACHINE\SOFTWARE\Railsimulator.com\RailWorks`, in the
  32-bit (`KEY_WOW64_32KEY`) and 64-bit registry views. Values: `Install_Path`
  (`REG_SZ`, the RailWorks folder with one trailing `\`) and `EXE_Path`
  (`REG_SZ`, `<root>\RailWorks.exe`).
- The card shows the `Install_Path`/`EXE_Path` found in each view, which view
  answered, and whether they match the RailWorks folder saved in Settings. It
  fetches this when the Settings tab is opened; nothing is read on every
  refresh and nothing is written automatically at startup.
- **Register RailWorks path (admin)** writes the two values after a Windows
  UAC prompt. No write happens unless you approve the prompt; cancelling or
  denying it writes nothing and is reported. Only one registration can be in
  flight at a time (a second request is rejected with `409`) so UAC prompts do
  not stack.
- Before elevation the saved RailWorks folder is checked: it must exist, be a
  directory and contain `RailWorks.exe`. Otherwise the request is refused with
  a specific message and no UAC prompt appears.
- It writes only those two values under that one key. It never deletes the key
  or any other value and never touches the Steam key, the game folder or other
  files. If one registry view succeeds and the other fails, the result is
  reported as partial, not as success.
- This reproduces the vendor tool's behaviour in the manager. The supplied
  `.exe` is not shipped, copied into the app or run by the manager — the
  manager writes the two values itself.
- On Linux and other non-Windows systems the card is read-only, the button is
  disabled with a reason, and the register API answers `501` for a valid saved
  root. Validation runs before the platform check: a missing or empty root, or
  a root that does not exist, is not a folder or lacks `RailWorks.exe`, is
  rejected with `400` on every platform, including non-Windows systems.
- A failed registry status read (for example access denied) is reported on the
  card but does not block the register request for a valid saved root. The
  register API does not depend on the status read: it validates the root
  itself and, on Windows, writes the two values, treating a view it cannot
  read as having no matching values.

## Running the tests

Run these from the repository root. The Python tests use disposable temp
directories and synthetic fixtures; no real packages, keys or game files are
needed.

- Full Python suite:
  `python3 -m unittest discover -s tests -p 'test_*.py'`
- Localisation parser only:
  `python3 -m unittest tests.test_localisation -v`
- Hub server only (auth, upload/download, checksums, plans):
  `python3 -m unittest tests.test_hub_server -v`
- Hub client, stored-key preview and independent Sprint 6 QA:
  `python3 -m unittest tests.test_hub_client tests.test_key_selection tests.test_sprint6_qa -v`
- Syntax and compile checks: `python3 -m compileall -q tscmod hub app.py`,
  `node --check web/app.js`, `node --check hub/static/app.js`,
  `node --check tests/gui-smoke.cjs`, `node --check tests/gui-smoke-hub.cjs`.
- GUI smoke test: `node tests/gui-smoke.cjs`. It requires `linkedom` via
  `NODE_PATH` (point it at a directory that has `linkedom` installed) or an
  installed dependency in the repo. A reproducible POSIX example:

  ```sh
  npm install --prefix /tmp/tsc-gui-smoke linkedom
  NODE_PATH=/tmp/tsc-gui-smoke/node_modules node tests/gui-smoke.cjs
  ```

  On Windows Command Prompt, set `NODE_PATH` first, for example
  `set "NODE_PATH=C:\path\to\node_modules"`, then run
  `node tests\gui-smoke.cjs`. This is a DOM/API smoke test, not a browser
  render check.
- Hub GUI smoke: `tests/gui-smoke-hub.cjs` is available and uses the same
  `linkedom` install. It loads `hub/static/index.html` and
  `hub/static/app.js` against a disposable hub server (it needs `python3` on
  `PATH`) and checks sign-in, token storage, the mod list/detail view,
  dependency plans, search and sign-out. After the `npm install` above:

  ```sh
  NODE_PATH=/tmp/tsc-gui-smoke/node_modules node tests/gui-smoke-hub.cjs
  ```

  On Windows Command Prompt, set `NODE_PATH` as above and run
  `node tests\gui-smoke-hub.cjs`. This is a DOM/API smoke test, not a browser
  render check.
- Docker checks: `docker compose config` and
  `docker build -f hub/Dockerfile -t tscmod-hub:0.6.0 .`. These require a
  working Docker daemon and were **not run here** (Docker is not installed in
  this environment). Also start the image against a disposable `/data`
  volume and upload/download a synthetic ZIP. If Docker is unavailable,
  record the exact command as unverified; never claim a successful build.

## Library, routes, updates and keys

- **Existing library:** Enter one library root per line in **Settings**, for
  example a parent with `payware/` and `freeware/`. Use **Adopt library mods**
  to review installed files by source folder. Identical bytes are content
  matches; **Include path-only matches** also matches files that exist at the
  same RailWorks path but differ in bytes (useful when installers are gone).
  By default adopted files are references only and Uninstall keeps them. Tick
  **Take ownership** to let Uninstall move these already-installed files to
  the manager trash. Review the preview before taking ownership.
- **Scanner:** Use the **Scanner** tab to scan RailWorks routes directly in
  the GUI. It reads `Content/Routes`, converts `.bin` files with the
  RailWorks `serz.exe` (or reads plain XML-text `.bin` files when `serz.exe`
  is absent), and stores route, per-scenario and all-scenarios results.
  Select routes, choose whether to include scenarios, and press **Start
  scan**; progress and warnings appear in the tab. The older **Settings →
  Import scanner state** path still accepts TscRouteScanner's `state.json`
  (normally `%LOCALAPPDATA%\TscRouteScanner\state.json`). **Routes & dependents** and **Missing
  assets** check direct recorded references against loose files and entries in
  `.ap` asset archives. Missing assets are grouped **by scenario** with route
  and scenario names; the filter shows only the assets missing from a chosen
  scenario. Library search suggests candidates, not fixes; no missing
  references found is not a guarantee that a route will run. Route rows are
  clickable to open their dependents; missing-asset references show route and
  scenario names when known, otherwise the route ID.
- **Updates:** The manifest **Updates** tab is hidden for now while that
  feature is reworked. The **Update** button on an installed mod still opens
  the install preview with `update_mod_id`, so you can point it at a local
  replacement package and review withdrawn files before applying. No remote
  download or vendor-update reconciliation is performed.
- **License keys:** Add or import keys under **License keys** and use **Copy**
  (or **Copy linked key** in a mod's Details) to paste into a vendor installer
  yourself. A stored key selected in the install form, or a one-off key typed
  there, is used to open a password-protected ZIP or EXE payload when the
  analyzer reads the package; it is not written to the plan. The manager
  cannot auto-fill a vendor GUI installer's serial field, so paste that key
  manually. Keys in the local database are plaintext; keep it out of
  shared/synced folders and avoid exposing the clipboard or key files.

## Central mod hub (Docker on TrueNAS/HexOS)

Version 0.6.0 adds an optional central hub: a separate Python service with
its **own** SQLite database and package directory. The hub never opens,
migrates or changes the manager database, and the manager never opens the hub
database. The hub only lists packages and previews dependency plans in its
browser UI; uploads and installs go through the local manager.

### Deploy with Docker Compose

The image runs as a non-root user (uid/gid 568 by default), listens on
container port 8080, and keeps all state under `/data`.

1. On TrueNAS/HexOS, create a **local dataset** for the hub, for example
   `/mnt/tank/apps/tscmod-hub`. Do not use an SMB or NFS share: SQLite WAL
   locking is unreliable on network filesystems. Apps datasets normally use
   uid/gid `568:568`; keep that ownership or set `PUID`/`PGID` to the owner
   you use.
2. Put this repository (or the release archive) on the NAS and change into
   it. `docker-compose.yml` builds from the repository root with
   `hub/Dockerfile`.
3. Create the environment file and generate a token:

   ```sh
   cp hub/.env.example .env
   openssl rand -hex 32
   ```

   Paste the output as `TSCMM_HUB_TOKEN` in `.env`. The token must be at least
   16 characters and contain no spaces or control characters. Treat it as a
   password; never commit `.env`.
4. Set `TSCMM_HUB_DATA` to the dataset mount point, for example
   `TSCMM_HUB_DATA=/mnt/tank/apps/tscmod-hub`, and make it writable by the
   runtime user:

   ```sh
   sudo chown -R 568:568 /mnt/tank/apps/tscmod-hub
   ```

   Adjust the ids if you changed `PUID`/`PGID`. The hub refuses to start when
   the data directory is not writable (the error is plain and does not print
   the token).
5. Start it and check health:

   ```sh
   docker compose up -d --build
   docker compose ps
   docker compose logs -f hub
   curl http://127.0.0.1:8088/healthz
   ```

   Open `http://<nas-address>:8088/`. The host port comes from
   `TSCMM_HUB_PORT` (default 8088); the container itself always listens on
   8080. `/healthz` returns only `{"ok": true}`.

Compose settings:

| Variable | Default | Meaning |
|---|---|---|
| `TSCMM_HUB_TOKEN` | required | Bearer token for every `/api/*` request |
| `TSCMM_HUB_PORT` | `8088` | Host port published to the container's 8080 |
| `TSCMM_HUB_DATA` | `./hub-data` | Host directory mounted at `/data` |
| `TSCMM_HUB_MAX_UPLOAD_MB` | `2048` | Accepted package size cap |
| `PUID` / `PGID` | `568` / `568` | Runtime uid/gid for container files |

Inside the container Compose sets `TSCMM_HUB_DATA_DIR=/data`,
`TSCMM_HUB_HOST=0.0.0.0` and `TSCMM_HUB_PORT=8080`; only the host port is
configurable through the compose variable above.

### Data, backup and restore

The data directory contains `hub.db` (SQLite, WAL mode) and
`packages/<sha-prefix>/<sha>.<ext>`. Both live on the mounted dataset, so they
survive image rebuilds.

For a consistent backup, stop the hub first so WAL is checkpointed and no
upload is in flight:

```sh
cd /path/to/tsc-modmanager
docker compose stop hub
tar czf /path/to/backup/tscmod-hub-$(date +%F).tar.gz \
  -C /mnt/tank/apps tscmod-hub
docker compose start hub
```

Include `hub.db`, any `hub.db-wal`/`hub.db-shm` files and the whole
`packages/` tree. Do not copy a live database file on its own. To restore,
stop the container, replace the dataset contents, restore ownership
(`568:568` by default), and start it again. Keep backup archives until you
remove them yourself.

### Network, TLS and access limits

- The app serves plain HTTP and does not terminate TLS. The bearer token
  therefore crosses the network in cleartext on plain HTTP. Run the hub only
  on a trusted LAN or VPN, or put a TLS-terminating reverse proxy in front
  (for example Caddy, nginx or Traefik) and publish only the proxy. The proxy
  must forward `Authorization` and should not log it. No CORS headers are
  sent; keep the UI and API on the same origin.
- Every `/api/*` call requires `Authorization: Bearer <token>`; a missing or
  wrong token gets `401` without echoing the token. `/healthz` is public and
  returns only `{"ok": true}`. The static UI shell is public but contains no
  mod data until sign-in. Security headers include `X-Content-Type-Options:
  nosniff`, a restrictive `Content-Security-Policy` and
  `Referrer-Policy: no-referrer`.
- The hub UI keeps the token in this tab's `sessionStorage` and sends it as a
  header; it is never placed in the URL, DOM text or console. The manager
  keeps its own copy in the local SQLite database, redacts it from settings
  responses, and never hands it to the browser.
- Uploads are streamed to a private temp file, size-capped
  (`TSCMM_HUB_MAX_UPLOAD_MB`, default 2048 MB), SHA-256 checked, and moved
  atomically into the package store. The hub never executes packages.
  Filenames are basenames with an allowlist of `.zip`, `.rwp`, `.rpk`, `.rdp`,
  `.exe`, `.7z` and `.rar`.
- There are no accounts, ACLs or per-user permissions. Anyone with the token
  has the full read/upload API. There is no delete or edit endpoint, and no
  automatic upload or cloud sync.

### Hub API and web UI

Open `http://<nas>:8088/`, enter the token, and the read-only UI lists mods
with display name/version, provider, category, size, upload state and
dependency chips. Selecting a mod shows its detail, raw localised text and a
**Preview dependency plan** action; missing dependencies and cycles are
visible. Upload and install are deliberately not possible in the hub UI.

The browser UI is read-only. The HTTP API is not: it exposes the read
endpoints below plus metadata/package upload for the manager, but no delete or
edit endpoint. API v1 (all `/api/*` require the bearer token; a numeric id or
slug identifies a mod):

| Method and path | Behaviour |
|---|---|
| `GET /healthz` | Public. `{ok: true}` only. |
| `GET /api/health` | Auth. `{ok, version, mods, packages}`; no paths. |
| `GET /api/mods` | List records: id, slug, display name/version, provider, product, category, filename, size, SHA-256, state, resolved dependencies (`slug`, `name`, `missing`), timestamps. |
| `GET /api/mods/{id}` | One record plus `parsed_name`, `parsed_version`, `localised_raw`, and `upload_url` while reserved. |
| `POST /api/mods` | JSON metadata: `filename`, `size`, `sha256`, optional `name`, `version`, `provider`, `product`, `category`, `dependencies` (slug list) and `localised`. Returns `201 {id, slug, upload_url}`; duplicate SHA `409`; self-dependency `400`. |
| `PUT /api/mods/{id}/package` | Raw `application/octet-stream` with the exact reserved `Content-Length`; SHA-256 must match. `400` mismatch, `409` already uploaded, `413` over the cap, `411` missing length. |
| `GET /api/mods/{id}/package` | Streams the stored package with `Content-Length`, `X-Content-SHA256` and a safe `Content-Disposition`; `404` if absent. |
| `GET /api/mods/{id}/plan` | `{ok, installable, mods, missing, cycle}`; dependencies first, selected last, deduplicated. |

Example (use a token from your own `.env`):

```sh
curl -H "Authorization: Bearer $TSCMM_HUB_TOKEN" \
  http://nas:8088/api/mods
```

When `localised` is supplied, the hub parses it and uses a non-empty parsed
name/version over the explicit fields. The list shows the resulting display
name/version; the detail record keeps the parsed fields and raw text.

### Client Hub tab: connect, upload, plan, install

1. Start the local manager, open **Hub**, enter the hub URL (for example
   `http://truenas.local:8088`) and the token, then **Save**. **Test
   connection** reports the hub version. The token is stored in the local
   manager database; leave the field blank on later saves to keep it, or use
   **Forget token** to clear it. The page only shows whether a token is
   stored, never its value.
2. **Upload a local package**: choose a local file (not a link) with an
   allowed extension, optionally set name/version/provider/product/category,
   choose dependency mods from the current remote list, and paste a
   localisation fragment. The fragment is parsed as you type; its name and
   version are shown before upload. A non-empty parsed name or version from
   the fragment overrides the explicit Name/Version fields; the explicit
   values are used only where the fragment yields nothing. Upload computes
   SHA-256 locally and sends metadata followed by the package; a duplicate
   checksum is refused with `409`.
3. **Upload dependencies first.** Dependencies are explicit hub mod slugs
   chosen in the upload form, not discovered from package contents. A package
   may name a dependency that is not on the hub; it can still be uploaded, but
   its plan reports the dependency as missing and it is not installable until
   that package (and its own dependencies) is uploaded. Cycles are reported by
   slug.
4. Select a remote mod and press **Preview dependency plan**. The plan is
   ordered dependencies first, selected mod last, deduplicated, with size and
   an "already installed" mark when a local mod has the same source SHA-256.
5. **Install with dependencies** checks the plan, downloads every planned
   package to a private temp directory, verifies each size and SHA-256, then
   runs the normal installer preview and commit in order. Packages whose
   SHA-256 already matches an installed mod are skipped. It stops at the first
   failure; earlier successful installs are not rolled back, and per-mod
   results stay visible. One hub install runs at a time (`409` while another
   is in flight). The temp directory is removed afterwards. There is no cloud
   sync and no automatic upload of local mods.

### Localisation parsing

The upload preview and `POST /api/localisation/parse` use the same pure parser
(`tscmod/localisation.py`). It accepts a single display string, a mapping
`{"en": "...", "nl": "..."}`, a list of `{language, text}` records, or a
pasted `cUserLocalisedString`-style block with `en = "..."` lines, an
optional header and braces, `#` or `//` comments and quoted values. It never
raises for empty, non-string or malformed input.

English is preferred: exact `en`, then `en-*` (case-insensitive, first in
input order), then `english`; if no English value exists, the first non-empty
language in input order is used and `fallback_used` is true. Whitespace-only
values are ignored. The result has `raw`, `english`, `language_used`,
`fallback_used`, `name`, `version`, `version_raw` and `segments`.

Name/version rules:

- a leading bracketed version `[V2.0]`, `[v2.0]`, `[V 2.0]`,
  `[Version 2.0]` or `[2.0]`, optionally followed by `->`;
- otherwise a trailing standalone `V2.0`, `v2.0` or `Version 2.0`;
- `version` is the numeric part (`2.0`); `version_raw` keeps what was written
  (`V2.0`, `v1.2.3`, `Version 2.0`);
- `name` is the remaining text with leading/trailing `->` removed; chains are
  joined with ` -> ` and returned in `segments`; apostrophes are preserved;
- a bare `2.0`, a year such as `2024`, `Village`, or a `V2` inside a word is
  not a version. A version-only string returns an empty name.

| Input | name | version |
|---|---|---|
| `[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht` | `Apeldoorn -> Amersfoort -> Utrecht` | `2.0` |
| `'t Hart van Nederland V2.0` | `'t Hart van Nederland` | `2.0` |
| `[v1.2.3] Foo` | `Foo` | `1.2.3` |
| `Foo` | `Foo` | `""` |
| `V2.0` | `""` | `2.0` |
| `Village Line` | `Village Line` | `""` |

### Stored license keys in the install flow

The **Install package** form has a **Stored license key** select (populated
from **License keys**) and a separate **One-off key / password** field. Choose
one: selecting a stored key and typing a one-off value blocks analysis with an
inline error, and the request sends either `key_id` or `password`, never both.
If a package needs a key during analysis, the key prompt offers the same
stored-key list plus **Type a new key/password**; it retries the preview once,
and a stored key stays selected so commit links the installed mod to that key.
Cancel sends no request.

The stored value is resolved in the local backend and passed only to the
installer as its internal password. It is not written to the plan, response,
warnings, activity log or UI; the only key-related field in the response is
the numeric `key_id`. A one-off typed key is used for that preview and is not
saved. **License keys** itself never returns key values; **Copy** there (and
**Copy linked key** in a mod's Details) puts a key on the clipboard for you to
paste into a vendor installer.

Two cases:

- **Password-protected archive or extracted payload:** the installer reads it
  with the stored key (or one-off value) during preview; the committed files
  come from that preview and no value is displayed. This covers a protected
  ZIP and an EXE payload unpacked with 7-Zip.
- **Vendor GUI installer (EXE):** the manager launches the vendor program but
  cannot auto-fill its serial/password field. Use **License keys → Copy** (or
  **Copy linked key**) and paste the key into the vendor window yourself.
  Where the platform supports it, the manager may copy the linked key to the
  clipboard when it launches the installer; that is only a clipboard
  convenience, not auto-fill, so paste it manually. Keys in the local database
  are plaintext; keep the data directory out of shared or synced folders.

The `/api/hub/install` endpoint also accepts `overrides` with `key_id` or
`password` for the selected mod and resolves a stored key server-side. The
current **Hub** tab does not send a key override, so a protected hub package
cannot be installed from that tab yet; the install reports the failure.

### Hub deployment status here

Docker is not installed in this environment, so the image build, Compose
startup, volume permissions, health check and reboot persistence were **not
verified here**. A live TrueNAS/HexOS deployment, a reverse proxy/TLS setup, a
real browser upload of a large package, a real encrypted package with a
stored key, and a real dependency chain are also unverified. Use a disposable
dataset, synthetic packages and dummy keys for the first check, and record the
exact commands and results. A failed or skipped Docker check must be reported
as unverified, not as a successful build.

## Safety and limits

- The local manager server only listens on `127.0.0.1`. Use it on the machine
  that can access RailWorks and the package paths. Do not proxy or forward the
  local manager to other devices. The separate hub is the supported shared
  service; see its network limits above.
- Analysis does not write into RailWorks. File installs skip conflicts by
  default; approved replacement of an unowned file backs it up first. Files
  owned by another mod are not overwritten. Normal uninstall keeps modified,
  shared and pre-existing files, restores available valid backups where safe,
  and moves removed files to manager trash by default. Copy retries apply to
  replacement writes, not every filesystem operation. Install/update can be
  partial; check the result and **Activity**. Keep your own backup of RailWorks.
- **EXE installers:** On Windows, **Run trusted installer** requires explicit
  confirmation and launches the installer interactively, with no sandbox. The
  manager detects additions and changes by comparing file size and modification
  time under `Assets/`, `Content/`, `Manuals/` and `PackageInfo/`. It does not
  track deletions, registry changes or writes elsewhere. Check the vendor's
  result yourself: captured changes do not prove a successful install.
  Uninstall leaves changed pre-existing files in place; there is no pre-run
  backup or rollback for them. Run vendor updates separately.
- **Console text encoding:** 7-Zip writes its console messages in the OEM code
  page of the Windows installation, which may not be UTF-8. The manager decodes
  captured `stdout`/`stderr` bytes only for error display (UTF-8, then GBK, then
  Windows code pages, then a byte-preserving fallback), so a non-UTF-8 message
  no longer raises a decode traceback in the reader thread. ASCII content —
  exit codes, file names, `7-Zip`/`ERROR` tokens — is preserved. Perfect glyph
  fidelity for non-Latin console text is not claimed: some characters may show
  as replacement characters or mojibake in the error text. The decoded text is
  never used for file names or archive contents.
- On Windows the app keeps `modmanager.db`, staging, backups and trash under
  `%LOCALAPPDATA%\TscModManager` by default. Use `--data "C:\TSCMM-QA\data"`
  to select a fresh, local data directory for testing.

## Windows / NAS QA checklist (not yet verified here)

Use a fresh local data directory and a disposable RailWorks tree with `Assets/`
and `Content/`. Use synthetic packages and dummy keys only. Keep the app and
its database local even when testing an SMB/NAS path.

- [ ] On TrueNAS/HexOS, create a local dataset (not SMB/NFS), set
  `TSCMM_HUB_DATA` to it, generate `TSCMM_HUB_TOKEN` with
  `openssl rand -hex 32`, and run `docker compose up -d --build`. Confirm the
  container runs as the expected `PUID`/`PGID`, `/healthz` returns
  `{"ok": true}`, the data directory contains `hub.db` and `packages/`, and
  the data survives a container restart and a host reboot. Stop the container,
  back up the dataset, restore it and confirm the mod list is unchanged.
- [ ] From a Windows manager, save the hub URL/token, test the connection and
  upload a synthetic dependency package and a synthetic route package with
  the dependency selected. Confirm the remote list shows the parsed names and
  versions, the plan puts the dependency first, and **Install with
  dependencies** installs both; a second run must skip the already-installed
  dependency. Check that the token and any key value never appear in the UI,
  page DOM, activity log or error text.
- [ ] Preview a password-protected synthetic ZIP or EXE payload with a stored
  key in the install form and again through the key prompt; confirm the stored
  key opens the package, the preview and commit succeed, and no key value is
  displayed or logged. For a vendor GUI EXE, confirm the manager cannot fill
  the vendor's serial field and that **License keys → Copy** supplies it for
  manual pasting. Confirm choosing both a stored key and a one-off value is
  blocked before analysis.
- [ ] Put the hub behind a TLS reverse proxy or VPN, confirm plain HTTP is not
  exposed beyond the trusted network, and check that proxy access logs do not
  contain the bearer token. This is a deployment check, not something the hub
  app configures.
- [ ] In Command Prompt, set a fresh local data path, e.g.
  `set "TSCMM_DATA=C:\TSCMM-QA\data"`, then run `TSC-ModManager.bat` there.
  Check that the browser opens on loopback and the printed database path is in
  that directory. Select the disposable RailWorks tree before trying writes.
- [ ] Confirm this folder holds a single launcher, `TSC-ModManager.bat`, and
  that `TSC-ModManager.bat --fresh` alone creates a new
  `TscModManager-Fresh-YYYYMMDD-HHMMSS` data directory and starts with an empty
  database; check the error pause by launching with a broken Python path.
- [ ] Open **Settings**. Confirm the **Manager data** card's **Remove manager
  data…** button opens the same modal as the Fresh Start tab, that typing
  anything other than `FRESH` blocks it, and that confirming archives
  `modmanager.db`, `staging/`, `backups/` and `trash/` into
  an `archive-YYYYMMDD-HHMMSS` folder inside the manager data directory and
  leaves a clean database. Confirm the archive is still there afterwards and
  the RailWorks folder is byte-for-byte untouched.
- [ ] On the **RailWorks registry** card, click **Register RailWorks path
  (admin)**, approve the UAC prompt, and check both views:
  `reg query "HKLM\SOFTWARE\Railsimulator.com\RailWorks" /reg:32` and the same
  with `/reg:64` must show `Install_Path` and `EXE_Path` matching the saved
  root. Cancel a second attempt at the UAC prompt and confirm nothing changed;
  try a RailWorks folder without `RailWorks.exe` and confirm the request is
  refused before any UAC prompt.
- [ ] On a non-English Windows (for example Cyrillic or Chinese), trigger a
  7-Zip error while analysing a package and confirm the error text is readable
  with no `UnicodeDecodeError` traceback and no crashed reader thread. Exact
  glyphs in the console language are not guaranteed.
- [ ] Preview, discard, install and verify a small ZIP-compatible package and a
  folder with spaces, accents, brackets and parentheses. Check an explicit
  legacy ZIP encoding if a fixture is available. Confirm no game writes on
  preview/discard and visible rejection of unsafe or case-colliding entries.
- [ ] Confirm an unowned conflict is skipped by default, then opt in and check
  backup and byte-for-byte restoration on uninstall. Confirm newly installed
  files go to trash, manually edited files are kept, and identical adopted
  library files remain untouched on uninstall.
- [ ] In **Scanner**, scan a real route and confirm `serz.exe` is found and
  progress completes. Check a loose reference, an `.ap` member, and a truly
  missing file. Importing a synthetic scanner state twice must also stay
  duplicate-free.
  In **License keys**, import or add and copy a dummy key. Check a local update
  manifest; a wrong checksum must be rejected. Preview the matching archive,
  apply it and verify the new version and expected file changes.
- [ ] Try the mapped drive or UNC path intended for use, first with a synthetic
  package or library, then with a disposable game tree on the share if relevant.
  Set a short, nonzero retry delay and several retries. Hold a target open
  while allowing other reads but denying rename/delete, so the backup can be
  read. Release the lock during the retry window, then hold it past the window
  in a fresh trial. Compare the result and **Activity** with the bytes on disk;
  a persistent failure must be visible and not truncate the original. Check
  uninstall/restore with local trash and backups from that share.
- [ ] Review the EXE warning and cancel at the confirmation; nothing should run.
  To verify capture behavior separately, use only an approved harmless test
  executable on a disposable Windows tree, never a real vendor installer.
