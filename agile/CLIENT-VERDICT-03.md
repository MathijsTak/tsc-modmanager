# Sprint 2 client review — Mathijs feedback fixes

**Verdict: satisfied** for a disposable-folder pilot only. The four reported usability defects are fixed in the reviewed build, and no blocker, major regression, real executable, real key or personal data was found. This is not native Windows verification: the Windows checks below remain open and must be done before using the manager on the live RailWorks tree.

**Reviewed build:** `dist/TSC-ModManager-0.2.0.zip`
- Build id: `62f3ec4d584dfade`
- Archive SHA-256: `86a429af166003c480c9bfdc13a5131d19ba6638d7865a9daf15611d7bb37c56` (recomputed and matched)
- Contents: 34 zip entries = the 33 files listed in the internal `RELEASE.json` plus `RELEASE.json` itself. Every declared file hash recomputed from the extracted archive matched both the internal `RELEASE.json` and `dist/MANIFEST.sha256`.
- Working tree: commit `e9161ca`; all packaged files other than the expected `RELEASE.json` are byte-identical to the extracted archive and the working tree is clean. As in Sprint 1, `agile/REVIEW-03.md` was written after packaging and is therefore not in the zip; it is the attached review evidence, not an application file.

## Findings disposition

| Reported issue / finding | Status | Independent evidence |
| --- | --- | --- |
| RailWorks set but not recognised | **Satisfied** | `config.inspect_railworks` now reports `exists`, `is_dir`, `has_assets`, `has_content`, `has_serz`, a validity flag and an exact reason. A root is valid with `Assets/` **or** `Content/Routes/`; `resolve_railworks_root` also accepts a parent folder that directly contains `RailWorks`. Settings shows the diagnostic under the field and Save returns it as a warning when invalid; a root change with existing mods/scans warns instead of failing. Dashboard pill, Scanner, Routes and Missing surface the invalid/unset state. Evidence: `test_root_diagnostics_and_recognition`, `test_diagnostics_valid_invalid_and_missing`, `test_settings_root_change_warns_and_persists`, and an independent live probe that saved `…/common` (parent of `RailWorks`) and got back a valid normalised `…/common/RailWorks` root. |
| Scanner must be in the GUI | **Satisfied** | New **Scanner** tab lists routes (name, ID, scenario count, last scan), has select all/none and include-scenarios, starts a background job with polled progress/log, blocks a concurrent job with HTTP 409, shows job errors in the tab and re-enables controls. Built-in scanner ports the reference TscRouteScanner rules: `serz.exe` conversion (30 s), plain XML `.bin` fallback, loose and packed `.ap` sources, route/per-scenario/all-scenarios records, atomic per-route replacement and visible warnings when `serz.exe` is missing or fails. Legacy `state.json` import is still present and documented as optional. Evidence: 13 QA scanner tests including mocked `serz` success/failure and packed `.ap`; `test_native_scanner.py`; independent live probe on the extracted archive scanned 1 route + 1 scenario (4 files, 2 references), stored 3 scan rows, reported one missing asset (`Assets/Test/Mod/route_missing.bin`, count 1) and left a SHA-256 snapshot of the synthetic game tree unchanged (read-only). |
| Install preview Name/Version/Provider/Product unreadable | **Satisfied (CSS/computed evidence; render pending Windows)** | `web/style.css` scopes explicit colours to `.preview-meta`: labels `#f2f7ff` on panel `#171c26` = **15.87:1**, inputs `#ffffff` on `#090d14` = **19.46:1**, with `-webkit-text-fill-color` and dark `select option` colours; focus only changes the border. The preview metadata grid carries `preview-meta` in `web/app.js`. Evidence: `test_preview_labels_and_inputs_have_explicit_contrast` and `test_preview_meta_markup_exists_in_app_js`; ratios independently recomputed. No real browser screenshot exists on this host. |
| Manifest Browse could not select JSON | **Satisfied (functional)** | `_browse_dialog` now offers **JSON manifest** (`*.json`) alongside the package list, a text/key-file filter (`*.txt *.ini *.cfg *.keys`) and **All files**. Evidence: `test_manifest_browse_dialog_includes_json_filter` mocks Tk, confirms `*.json` and the preserved package/key patterns, and returns a selected `manifest.json`. The first/default filter is still “TSC packages”, so the user picks “JSON manifest” or “All files”; a typed full path is unaffected. |

## Regression and archive audit

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -q` from the **extracted archive**: **Ran 35 tests in 31.052s — OK**. The same suite from the working tree also passed 35 tests. This includes the Sprint 1 install → verify → uninstall, update and legacy `state.json` import flows.
- `python3 -m compileall -q app.py tscmod` and `node --check web/app.js`: passed.
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` from the extracted archive: passed — all ten tabs, root status, settings, non-mutating preview, accented install, masked dummy key and confirmed uninstall (DOM/API smoke, not a browser render).
- Archive audit: only `.bat`, `.cjs`, `.css`, `.html`, `.js`, `.json`, `.md` and `.py` entries; only `TSC-ModManager.bat` is an executable-type file and it is the expected launcher (`py -3 app.py` / `python app.py`). No `inspect/` scanner build, `__pycache__`, `dist/`, database, `.pem`/`.key`/`.exe`/`.dll`, C# source or real game data. No secret-like strings or private-key patterns; tests contain only synthetic fixtures (`Dummy fixture`, `NOT-A-REAL-KEY`) and temporary directories. Single zip root `tsc-modmanager`, no traversal paths or symlinks.
- README matches the built-in Scanner tab, root diagnostics, optional legacy import, and the safety/limits statements. It does not claim Windows verification and keeps its checklist unchecked.

## Non-blocking observations

- **README wording (S2-04 documentation bullet):** the Updates section describes checking a local manifest but does not explicitly say that **Browse…** now offers a JSON filter. The behavior is present and tested; add a short sentence when the README is next touched.
- **Invalid-root banner with existing rows:** on Routes and Missing the invalid-root banner is placed in the empty state, so if scan rows already exist it is hidden; the dashboard root pill still shows the invalid state. Consider a persistent banner if the root can change while data exists.
- **Native browse default filter:** JSON is selectable only after switching the filter from the default “TSC packages” (or choosing All files). A manifest-specific browse kind defaulting to JSON could reduce friction later.
- **Archive packaging:** `agile/REVIEW-03.md` is not inside the zip because it was written after packaging (same precedent as `REVIEW-02.md` in Sprint 1). The working tree and archive application files match.

## Remaining Windows checks

Perform these on Windows with a fresh local data directory and a separate disposable RailWorks tree; do not use the live game tree for writes or real vendor keys.

1. Point Settings at the real RailWorks folder (and its parent) and confirm it is accepted, `serz.exe` is reported, and a **real route `.bin`** converts and scans; record a route’s reference count and missing items. Also try a tree without `serz.exe` and confirm the visible warning and partial result.
2. Open the Install package preview in a real browser and confirm Name/Version/Provider/Product (and Category / Existing key) are legible in default, hover and focus states; attach a screenshot.
3. In Updates, open the native **Browse…** dialog, confirm `.json` manifests are visible/selectable, that selection fills the path and **Check** reads it, and that package and key-file filters still work.
4. Confirm real RailWorks route-directory variations, packed `.ap` route IDs (top-level archives share the `Routes` id, as in the reference tool) and permission-denied paths behave with clear messages.
5. Windows file-lock, retry/backoff, trash/restore, mapped-drive/UNC and library-offline checks carried over from Sprint 1 remain open.
6. Keep the SQLite database local and out of shared/synced folders; it is plaintext as documented.

**Scope reminder:** This is a disposable-folder pilot acceptance based on Linux headless tests, DOM/API smoke and an independent synthetic live API probe. No native Windows run, real `serz.exe`, real RailWorks content, vendor installer, personal key or production share was used. No production code was edited; only this verdict file was written.
