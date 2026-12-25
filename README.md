# TSC Mod Manager

A Windows-first, local browser GUI for managing Train Simulator Classic
(RailWorks) add-ons. Preview package changes, track and verify installed
files, and check saved route and scenario references.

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

- Full Python suite:
  `python3 -m unittest discover -s tests -p 'test_*.py'`
- GUI smoke test: `node tests/gui-smoke.cjs`. It requires `linkedom` via
  `NODE_PATH` (point it at a directory that has `linkedom` installed) or an
  installed dependency in the repo. This is a DOM/API smoke test, not a
  browser render check.
- Syntax checks: `python3 -m compileall -q tscmod app.py`,
  `node --check web/app.js`, `node --check tests/gui-smoke.cjs`.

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
  to paste into a vendor installer yourself. For a key/password-protected ZIP
  or EXE payload, the install analyzer requests the key before reading the
  package and uses it only for that preview; it is not stored in the plan.
  Keys in the local database are plaintext; keep it out of shared/synced
  folders and avoid exposing the clipboard or key files.

## Safety and limits

- The server only listens on `127.0.0.1`. Use it on the machine that can access
  RailWorks and the package paths. Do not proxy or forward it to other devices.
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
