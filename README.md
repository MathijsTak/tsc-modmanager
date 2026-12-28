# TSC Mod Manager

A Windows-first, local browser GUI for managing Train Simulator Classic
(RailWorks) add-ons. Preview package changes, track and verify installed
files, and check saved route and scenario references. An optional central hub
(Docker) can hold a shared package library on a NAS; the local manager remains
the only thing that installs into RailWorks.

**Sprint 8 candidate (`0.8.0`) — not released yet.** Wait until the release
gates pass and the matching artifacts are published before using the pull-only
Hub deployment instructions below.

## Manager downloads

- **Windows x64 — `TSC-ModManager-0.8.0-windows-x64.zip`:** The candidate
  bundles the unmodified `7z.exe` and adjacent `7z.dll` from the official
  7-Zip 26.06 release under `vendor/7zip/windows-x64/`. Both files are pinned
  by SHA-256 and neither has an Authenticode signature. Keep the pair together
  when extracting the ZIP. Extract into a directory you trust that other users
  cannot write to, and keep the app directory trusted. Native Windows runtime
  testing is still pending.
- **Source — `TSC-ModManager-0.8.0.zip`:** The default build is binary-free.
  For local RAR preview from source or on other operating systems, provide a
  full 7-Zip CLI (`7z` or `7zz`) with RAR and RAR5 support. If it isn't found
  automatically, point **Settings** at the executable.

Neither build downloads 7-Zip at runtime.

The corresponding source for **both** bundled 7-Zip files is
`7z2606-src.tar.xz`, a separate attachment to be published alongside the
Windows x64 ZIP, not inside it. The ZIP includes `vendor/7zip/NOTICE.txt`,
`vendor/7zip/windows-x64/License.txt`, `vendor/7zip/LGPL-2.1.txt`, and
`vendor/7zip/unRarLicense.txt`. The candidate CI artifact
`release-0.8.0-<commit>` stages the Windows ZIP and source attachment together;
it is not a published release.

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
`.rdp`** packages. Starting with **0.7.0**, local `.rar` preview requires a
full 7-Zip CLI (`7z` or `7zz`), bundled in the Windows x64 candidate or
provided separately as described above. Standalone `7za` is not sufficient.
For split (multi-volume) RARs, `.7z`, non-ZIP variants and other unsupported
containers, follow the vendor's unpacking instructions outside the manager,
then point it at the extracted folder. For a native RWP that cannot be
previewed, use RailWorks Utilities as directed by the vendor.
When a compatible 7-Zip CLI is available, the manager first tries to inspect
EXE installers without running them. If the vendor program must run, the
preview requires you to confirm **Run trusted installer** on Windows. For an
unknown `.rdp` variant, confirm the extension or provide a non-sensitive
sample before assuming support. Unpack multiple nested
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
- Docker checks: `docker compose config --quiet` validates the pull-only
  configuration (with a private `.env`); `docker build -f hub/Dockerfile -t
  tscmod-hub:local-test .` is a separate source-build check.
  These were **not run for this runbook**. With a working Docker daemon,
  also start the image against a disposable `/data` volume and
  upload/download a synthetic ZIP. If Docker is unavailable,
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
  scan**; progress and warnings appear in the tab. A running scan can be
  stopped with **Cancel scan**, and a scan that exceeds the server time limit
  ends as timed out without replacing evidence for the interrupted route.
  The older **Settings → Import scanner state** path still accepts
  TscRouteScanner's `state.json`
  (normally `%LOCALAPPDATA%\TscRouteScanner\state.json`).
- **Routes & dependents:** Select a route to see grouped summaries with asset,
  route and dependent-scope counts. Filter by **Tracked owner**, **Asset evidence
  state** or **Scenario / scan scope**, then expand a group to see exact paths
  and match evidence. **Owned / verified** means a present asset has one exact
  active tracked owner. **Ambiguous ownership** shows multiple exact owners;
  **Unmanaged files** are present but have no exact tracked owner. Dependent
  scopes show which route or scenario scans reference assets with exact tracked
  owners, even if an asset is now missing. An all-scenarios scan does not identify
  individual scenarios. Older scans may lack grouped evidence; rescan for it.
- **Missing assets:** A missing reference was not found in loose files or known
  `.ap` archives. **Unknown evidence** is separate and is not counted as missing.
  The view starts with counts by scan scope; use **Show assets** for a scope or
  **Details: exact missing paths**, and combine route, owner, scope and search
  filters. Library matches are suggestions, not ownership or fixes. A scan
  without missing references does not guarantee a route will run.
- **Activity indicators:** Package previews, scans, and Hub loads, plans,
  installs and tracked uploads show status text that assistive technology can
  announce. An activity bar without a count means the total is unknown; scans
  show completed steps out of the total when it is available. Wait for the
  result message rather than treating a busy indicator as success.
- **Updates:** The manifest **Updates** tab is hidden for now while that
  feature is reworked. The **Update** button on an installed mod still opens
  the install preview with `update_mod_id`, so you can point it at a local
  replacement package and review withdrawn files before applying. No remote
  download or vendor-update reconciliation is performed.
- **License keys:** Add or import keys under **License keys**. For a vendor
  installer serial, use **Copy selected vendor key** in **Install package**
  before starting the installer, then paste it yourself when prompted. This
  differs from supplying an archive password during analysis. See
  [Stored license keys in the install flow](#stored-license-keys-in-the-install-flow).
- **Diagnostics (0.7.0):** Open **Activity → Diagnostics → Download
  diagnostic log** to save a local copy of recent diagnostic events. It runs
  only when clicked and does not upload to the Hub or send telemetry.

## Central mod hub (Docker on TrueNAS/HexOS)

The optional central hub is a separate Python service with its **own**
SQLite database and package directory. The hub never opens,
migrates or changes the manager database, and the manager never opens the hub
database. The NAS browser page is read-only: it lists packages and previews
dependency plans. Start publishing from **Installed mods** and installing from
**Hub → Browse / Install** in the local manager.

### Install a pull-only Custom App

Use the [TrueNAS/HexOS runbook and paste-ready YAML](hub/README.md#deploy-on-truenashexos).
It targets `ghcr.io/mathijstak/tscmod-hub:0.8.0` for the **unreleased Sprint 8
candidate**. Do not pull the tag until the release gates pass and the image
is published. After publication, go to
**Apps → Discover Apps → ⋮ → Install via YAML** in TrueNAS (labels vary by
version). HexOS users can use the underlying TrueNAS UI: the Hub appears as
an installed Custom App, not in the curated HexOS app catalog.

1. Create a **dedicated local ZFS dataset**, not an SMB or NFS mount. The
   runbook uses the fictional `tank/apps/tscmod-hub` dataset. Replace the
   **entire** `source` path `/mnt/tank/apps/tscmod-hub` with your actual,
   case-sensitive mountpoint. Keep `target: /data` and the long bind option
   `create_host_path: false` so a typo won't create a different directory.
2. Use non-root UID:GID `568:568`. For a new dedicated POSIX dataset, use
   matching ownership with owner-only access (`0700`); for an ACL-managed
   dataset, grant only the needed read/write/traverse to that identity and
   traverse-only on parents where necessary. Do not apply recursive
   permission changes or grant world write access.
3. Generate a local secret with `openssl rand -hex 32` and replace the
   `TSCMM_HUB_TOKEN` placeholder in the local YAML editor. Keep the token
   and completed YAML out of logs, Git, screenshots and support bundles.
   The example publishes **host `8088` → container `8080`**; pick a free
   host port if needed, leaving container port `8080` unchanged. Use plain
   HTTP only on a trusted LAN or VPN.
4. Check the app is **healthy** and the local logs show it listening. On
   the published host port, `/healthz` should give `200` and `{"ok": true}`;
   `/api/health` without a token should give `401`. The root URL serves the
   public sign-in page. Enter the token there to verify the mod list loads.

After publication, you can also use the [same YAML with Docker Compose](hub/README.md#docker-compose-alternative-pull-only),
without cloning the repository or building an image. The repository's
`docker-compose.yml` pins the same image; see the runbook for its `.env` settings.

### Data, backup and restore

The data directory contains `hub.db` (SQLite, WAL mode) and
`packages/<sha-prefix>/<sha>.<ext>`. Both live on the mounted dataset, so they
survive container restarts or replacement as long as you keep the dataset
and mount it at `/data`.

For a consistent backup, stop the app before backing up the whole dataset,
then start it again. See the [Hub data layout and backup notes](hub/README.md#data-layout-backup-and-restore).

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
edit endpoint. Tracked publishing uses the same v1 NAS protocol: it reserves
metadata, then uploads the generated ZIP as package bytes. The Hub API still
accepts the existing package formats for compatible API clients; this is not
a local-package upload option in the manager. All `/api/*` require the bearer
token; a numeric id or slug identifies a mod:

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

The local manager's **Hub → Browse / Install** view lists ready packages,
previews dependency plans and installs them. **Hub → Publish** shows the
review started from a tracked installed mod. It has no ZIP or EXE picker.

1. In the local manager, open **Hub → Connection settings**, enter the URL (for example
   `http://truenas.local:8088`) and the token, then **Save**. **Test
   connection** reports the hub version. The token is stored in the local
   manager database; leave the field blank on later saves to keep it, or use
   **Forget token** to clear it. The page only shows whether a token is
   stored, never its value.
2. In **Browse / Install**, select a remote mod and press **Preview dependency
   plan**. The plan lists dependencies first and the selected mod last without
   duplicates, and marks packages whose source SHA-256 matches a local install.
   Plans use explicit Hub dependency metadata, not matches from route scans.
   Missing dependencies or cycles block install. The tracked publishing review
   does not add dependency links.
3. **Install with dependencies** checks the plan, downloads every planned
   package to a private temp directory, verifies each size and SHA-256, then
   runs the normal installer preview and commit in order. Packages whose
   SHA-256 already matches an installed mod are skipped. It stops at the first
   failure; earlier successful installs are not rolled back, and per-mod
   results stay visible. One hub install runs at a time (`409` while another
   is in flight). The temp directory is removed afterwards. There is no cloud
   sync and no automatic upload of local mods.

### Publish a tracked installed mod

1. In the local manager, open **Installed mods → Details → Upload to Hub**
   for a tracked mod. This opens a review; it sends no files.
2. Check the mod name/version, full Hub destination URL, tracked paths, full
   file count and total size. The destination is the full normalized
   credential-free URL, including any deployment path. Large lists are shown
   in bounded pages; view all files (**Show next files**) before consenting,
   because the upload includes all verified tracked files. Anyone with Hub
   access may be able to download the package. Choose **Cancel review** to
   send nothing. To publish, confirm
   you have permission to redistribute the files, then separately choose
   **Upload to Hub**. A changed destination or manifest, or an expired review,
   requires **Review again** and fresh consent.
3. Before contacting the Hub to publish, the manager rechecks the manifest
   and creates a private temporary ZIP from only those active tracked files.
   It refuses incomplete records, missing files, files that no longer match
   their recorded size or SHA-256, and unsafe paths such as symlinks and
   junctions. Untracked files, the original archive or installer, and the
   manager's stored keys are not included. The temporary
   ZIP is cleaned up and the local install is unchanged. If the result is
   uncertain, check the Hub listing before trying again; there is no automatic
   retry.

### Localisation parsing

Route names and `POST /api/localisation/parse` use the same parser
(`tscmod/localisation.py`). It accepts a single display string, a mapping
`{"en": "...", "nl": "..."}`, a list of `{language, text}` records, or a
pasted `cUserLocalisedString`-style block with `en = "..."` lines, an
optional header and braces, `#` or `//` comments and quoted values. It never
raises for empty, non-string or malformed input.

An explicit, usable route-name field takes precedence. Otherwise the first
usable value wins in this order: `en`, `en-*` (case-insensitive, first in
input order), `english`, then other languages in input order. Non-English
names are preserved, not translated, and set `fallback_used` when chosen as
a language fallback. The result has `raw`, `english`, `language_used`,
`fallback_used`, `name`, `version`, `version_raw` and `segments`.

Name/version rules:

- a leading bracketed version `[V2.0]`, `[v2.0]`, `[V 2.0]`,
  `[Version 2.0]` or `[2.0]`, optionally followed by `->`;
- a trailing bracketed version or a trailing standalone `V2.0`, `v2.0` or
  `Version 2.0`;
- `version` is the numeric part (`2.0`); `version_raw` keeps what was written
  (`V2.0`, `v1.2.3`, `Version 2.0`);
- `name` contains only the route text, not the version. Usable chain segments
  are joined with ` -> ` and returned in `segments`; apostrophes are preserved.
  Empty or unusable text, including malformed separators, yields no name;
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

- **Archive password:** Analysis uses the stored key or one-off value locally
  to open the protected archive or unpack an EXE payload it can inspect. You
  do not need to copy an archive password to the clipboard for this. A one-off
  value is used for the preview and is not saved.
- **Vendor installer serial:** In **Install package**, select a stored key
  and press **Copy selected vendor key** before starting the installer. If
  the preview requires the vendor EXE, its **Existing local key** selector and
  copy button are available before **Run trusted installer**. The copy button
  is disabled until you select a stored key. Paste the serial into the vendor's
  prompt yourself. Selecting a key, previewing, advancing the queue and
  starting the installer do not copy or paste anything. Choose a key separately
  for each queued package.

Key values are not displayed by the manager, logged, bundled in tracked ZIPs,
or uploaded to the Hub. Copy uses the local key store and writes to your
clipboard only when requested. Keys are plaintext in the local database;
keep the data directory out of shared or synced folders.

The `/api/hub/install` endpoint also accepts `overrides` with `key_id` or
`password` for the selected mod and resolves a stored key server-side. The
current **Hub** tab does not send a key override, so a protected hub package
cannot be installed from that tab yet; the install reports the failure.

### Hub deployment status here

This runbook has **not** been live-tested on TrueNAS/HexOS. Image pull,
container startup, volume permissions, health and reboot persistence on a
NAS remain unverified. A reverse proxy/TLS setup, a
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

- [ ] After the matching image is released, follow the [pull-only NAS
  runbook](hub/README.md#deploy-on-truenashexos) with a disposable dataset.
  Confirm the container runs as UID:GID `568:568` and is healthy, `/healthz`
  returns `200` and `{"ok": true}`, and unauthenticated `/api/health` returns
  `401`. Verify `hub.db` and `packages/` are on the dataset and survive a
  container restart and host reboot. Test backup and restore separately.
- [ ] From a Windows manager, save the Hub URL/token, test the connection and
  publish a tracked synthetic mod from **Installed mods → Details → Upload to
  Hub**. Confirm cancel sends nothing and publishing needs redistribution
  consent and a separate upload action. Verify the ZIP contains only active
  tracked files. For dependency planning separately, use a disposable Hub
  fixture with explicit dependency metadata. Confirm the plan orders the
  dependency first, **Install with dependencies** installs both, and a second
  run skips installed packages. Check that the token and any key value do not
  appear in the manager's UI, page DOM, activity log or error text.
- [ ] Preview a password-protected synthetic ZIP or EXE payload with a stored
  key in the install form and again through the key prompt; confirm the stored
  key opens the package, the preview and commit succeed, and no key value is
  displayed or logged. With an approved harmless run-required test fixture,
  confirm that **Copy selected vendor key** is disabled without a selection
  and copies only the deliberately selected dummy key before launch. Check
  that selection, analysis, launch and queue advancement do not copy or paste
  and that the next package has no inherited selection. Confirm choosing both
  a stored key and a one-off value is blocked before analysis.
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
- [ ] In **Scanner**, scan a disposable route fixture and confirm `serz.exe`
  is found and progress completes. Check a loose reference, an `.ap` member,
  and a truly missing file. Importing a synthetic scanner state twice must
  also stay duplicate-free.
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
