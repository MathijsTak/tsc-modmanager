# Sprint 3 client review — existing installs, scenario gaps, Routes, Updates, protected packages

**Verdict: changes requested** for the disposable-folder pilot. Most of Mathijs's round-3 feedback is implemented and verified in the backend and with headless DOM/API probes, but two defects in the new round-3 UI code block acceptance:

1. The **Settings → Adopt library mods** button is broken: the click event is sent as `match_mode`, the server rejects it with HTTP 400, and the documented path for tracking existing payware/freeware installs fails. (The dashboard quick action still works.)
2. The new **vendor key prompt** cannot be dismissed with **✕**, **Escape**, or a backdrop click without leaving the preview promise unresolved and the **Analyse** button permanently disabled until the page is reloaded.

Both are small frontend fixes, but the first blocks the headline feedback item and the second sits directly on the new key-protected package workflow. No production code was edited; this file is the only write.

**Reviewed build:** `dist/TSC-ModManager-0.3.0.zip`
- Build id: `50bd668a2d6859c8`
- Archive SHA-256: `544cd36f555200d27aab6b50c23f4c3e2003fa25de8f725128babaa67624e3a2` (recomputed and matched)
- Contents: 38 zip entries = the 37 files listed in the internal `RELEASE.json` plus `RELEASE.json` itself. Every declared file hash and size recomputed from the archive matched the internal `RELEASE.json`, and every packaged file is byte-identical to the working tree.
- Working tree: commit `63f7029`; clean before this verdict file was written.

## Feedback disposition

| Reported issue | Status | Independent evidence |
| --- | --- | --- |
| Freeware/payware already installed but original packages gone — track from folder structure | **Changes requested (C4-01)** — backend and quick action work; Settings entry point broken | `library.discover(match_mode="structure", owned=...)` matches by path even when bytes differ, previews `content_files`/`path_only_files`, keeps unowned files as `preexisting` (kept on uninstall) and owns opted-in files as `installed`; update of an owned adopted mod backs up existing bytes (`installer.py:577`). Verified live via the dashboard **Adopt library mods** quick action: preview `200` with `match_mode:"structure"` reported 0 identical / 1 path-only, and adopt with `owned:true` registered 1 manual mod. The **Settings** button fails before that preview opens (see C4-01). |
| Missing assets should show scenarios | **Satisfied** | Every missing asset now carries `scopes` (`route_id`, `route_name`, `scenario_id`, `scope_name`, `aggregate`); detailed scenario scans suppress the aggregate; the Missing tab adds a "Missing by scenario" table, scenario filter and scenario labels. Unit tests assert route name `Alpha Valley` and scenario `Morning Express` / `SC1`; a headless DOM probe rendered the scenario table (`Morning Express · Alpha Valley ROUTE1 · 1 · Show assets`) and asset rows `Alpha Valley / Morning Express` and `Alpha Valley`. |
| Routes & dependents route text clipped; rows need whole-row click | **Satisfied in code/DOM; real-browser render pending** | Route rows are now `<tr class="clickable" data-act="route" data-id="…" tabindex="0" role="button">` with a wrapping `.route-cell` (`overflow-wrap:anywhere`) and `.table-card {overflow:auto}`. A DOM probe clicked the numeric cell (not a button) and the route detail opened and the row gained `selected`; Enter on a fresh row triggered the same `GET /api/routes/ROUTE1`. Source test asserts the row markup and the generic `closest('[data-act]')` handler. |
| Referenced-by must use route name, else ID | **Satisfied** | `route_display` resolves `Content/Routes/<id>/RouteProperties.xml` `DisplayName` with fallback to the route ID; used by route rows, missing scopes and mod-detail dependents. Unit test asserts `Alpha Valley` and the ID fallback path is the dict default. Missing tab renders `route_name||route_id`; mod detail renders `x.route_name` from `_mod_detail`. |
| Remove Updates section | **Satisfied (UI)** | `web/index.html` no longer contains `data-tab="updates"`, `tab-updates` or `updates-body`; `titles` and state lost the Updates entries; no Updates tab/badge/stat card remains; nav has nine tabs, confirmed by GUI smoke. `/api/updates` and `updates.py` remain by design for the Rework manifest API. README wording still calls it "hidden for now" (non-blocking note). |
| Key-protected EXE asks for key before scanning, then scans all info | **Partially satisfied — changes requested (C4-02)** | Server-side: encrypted ZIP flags and encrypted/7-Zip-readable EXE payloads now request a key; `analyze` forwards the password to ZIP/7-Zip extraction, retries the nested path, and produces an `exe-unpacked` plan with the full file list; key is excluded from `plan.json`/plan JSON (asserted); wrong/missing key messages are clear; 7-Zip failures do not echo the command line. Frontend: masked `install-password` field plus a masked modal prompt retry path are present. But dismissing the prompt by ✕/Escape/backdrop wedges the Install tab (C4-02). Real 7-Zip EXE extraction is not executable here and remains a Windows check. |
| 54 tests passing; GUI smoke; archive clean | **Satisfied** | See evidence below. |

## Changes requested (blocking)

### C4-01 — Settings "Adopt library mods" sends the click event as `match_mode` (HTTP 400)

**Where:** `web/app.js:202` (`click('settings-library',reviewLibrary)`) and `web/app.js:192` (`async function reviewLibrary(mode='structure')`); server validation at `tscmod/server.py:468-470`.

`click(id, fn)` wires the listener through `run(b, fn)`, and `run` forwards the DOM event to `fn`. Previously `reviewLibrary()` took no arguments, so the event was ignored; round 3 added the `mode` parameter and passes it straight into the request body:

```js
async function reviewLibrary(mode='structure'){... api('library/scan',{adopt:false,match_mode:mode}) ...}
```

A `MouseEvent` is not `undefined`, so the default never applies. Reproduced in a headless DOM harness against the extracted build (synthetic library with one path-only match):

- Clicking **Settings → Adopt library mods** produced `POST /api/library/scan` with a body whose `match_mode` was the serialized click event (in a real browser it is at best `{}`), and the server answered `400 {"ok": false, "error": "match_mode must be content or structure"}`. The modal never opened; the user only sees that error toast.
- Clicking the dashboard quick action **Adopt library mods** on the same server sent `{"adopt":false,"match_mode":"structure"}` and got `200`, showing the preview modal; ticking **Take ownership** and registering sent `{"adopt":true,"match_mode":"structure","owned":true}` and registered 1 mod.

README directs users to enter library roots in Settings and "Use **Adopt library mods**", so the documented path for the primary round-3 feature is broken even though the hidden alternative works.

**Suggested fix:** bind without the event (`click('settings-library', () => reviewLibrary())`, or inside the handler ignore non-string modes: `mode = mode === 'content' ? 'content' : 'structure'`). Add a DOM-level regression test that clicks the Settings button and asserts a 200 and an open modal; the existing round-3 UI test only checks source strings.

### C4-02 — Dismissing the vendor key prompt never resolves `askKey`

**Where:** `web/app.js:84-93` (`askKey`); shared close wiring at `web/app.js:195`, where `modal-close`, a backdrop click and Escape all call `shut()` without resolving the prompt.

`askKey` resolves its Promise only from the modal's **Use key** and **Cancel** buttons. The shared close paths (`✕`, backdrop, Escape) call `shut()` without resolving the Promise, and there is no close callback. Because `preview()` is invoked through `run()` from the Analyse button, the pending `await` keeps the button disabled forever.

Reproduced with a stub `POST /api/install/preview` returning `400` with `"This package is key/password protected. Enter the vendor key and analyse again."` and the real `web/app.js`:

- First Analyse click opened the masked **Vendor key required** modal and set `install-analyze.disabled = true`.
- Clicking **✕** hid the modal, but `install-analyze.disabled` stayed `true` and a second click issued no new preview request (preview call count stayed 1). The promise is still pending; only a page reload recovers.

This directly affects Mathijs's key-protected EXE workflow: pressing Escape or closing the prompt (common) leaves the Install tab unable to analyse anything. **Suggested fix:** resolve `''` when the prompt modal is closed by any route (e.g. have `askKey` register/cleanup a close handler, or pass an `onClose` to `modal`/`shut`, or don't use the shared `shut()` while a prompt is pending). Add a DOM test for ✕ and Escape dismissal as well as Cancel. Also clear `#install-password` when the retry fails so a wrong key does not remain in the field.

## Verification and evidence

- From the **extracted archive** (`TSC-ModManager-0.3.0.zip`) with `PYTHONDONTWRITEBYTECODE=1`: `python3 -m unittest discover -s tests -q` → **Ran 54 tests in 38.171s — OK**.
- Same suite from the working tree: **Ran 54 tests in 56.130s — OK**.
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` from the extracted archive: **passed** — "all nine tabs, root status, settings, nonmutating preview, accented install, masked dummy key and confirmed uninstall. Not a browser rendering test."
- `python3 -m compileall -q app.py tscmod` and `node --check web/app.js`: passed.
- Archive audit: single top-level `tsc-modmanager/`, no traversal or backslash entries, no symlinks; no `__pycache__`, `.pyc`, database, `inspect/` or `dist/` content; no private paths, real keys or secret patterns (only dummy fixtures such as `TEST-KEY`, `TOP-SECRET-KEY`, `NOT-A-REAL-KEY` in tests). Every declared file hash verified against both internal `RELEASE.json` and the working tree; `dist/MANIFEST.sha256` matches all 37 listed files. `agile/SPRINT-03.md` and `agile/REVIEW-04.md` are in the working tree but not in the zip (see non-blocking note).
- Round-3 feature checks beyond the two defects:
  - `test_round3_qa.py` / `test_feedback2.py`: structure preview/adopt, owned uninstall to trash, unowned adoption kept, content mode still requires identical bytes, update of owned adopted mod creates a backup, scenario/route names, aggregate suppression, password forwarding, encrypted ZIP errors, EXE 7-Zip payload plan without key in `plan.json`, 7-Zip password argument and error mapping, Updates tab removal, route row markup, scenario filter markup, prompt markup.
  - Independent live DOM/API probes against the extracted build: adopt quick action (200, structure, 1 path-only found, owned registration), route row whole-row click + keyboard Enter, missing scenario table and route-name labels.
- Scope limits respected: no real executable was run, no personal/vendor key was accessed, no production code was modified, and no native Windows verification is claimed.

## Non-blocking observations

- **Wrong key remains in the masked field after a failed retry.** `preview()` clears `#install-password` only on success and cancel; a failed retry throws while the value stays in the field. It is masked, but clearing on error too matches the README promise and avoids accidental reuse.
- **README drift.** The Library/Routes/Updates section says the manifest Updates tab is "hidden for now" while the UI tab/section is removed (the API remains); the Windows QA checklist still asks to "Check a local update manifest" although there is no longer a UI to do so. Update the wording/checklist when the next doc pass happens.
- **Encrypted ZIPs with AES.** The built-in Python `zipfile` reader supports ZipCrypto, not WinZip AES; an AES-protected vendor ZIP reports the clear "AES encryption not supported by the built-in ZIP reader" error even with a key. Only EXE payloads and non-ZIP containers go through 7-Zip. If vendor payware ZIPs use AES, route `.zip` with a key through 7-Zip when configured, or document the limitation.
- **7-Zip password on the command line.** `-p<key>` is necessarily visible in the local process list while 7-Zip runs (7z.exe does not read passwords from stdin). The plan/log/stderr redaction is good; treat this as a local-pilot limitation and keep keys off shared machines.
- **UI test depth.** Round-3 web tests are mostly static string assertions; they passed while both C4-01 and C4-02 shipped. The nine-tab GUI smoke does not visit the library modal, Settings adopt button, or key prompt. Adding DOM/API smoke for those flows would catch these.
- **Packaging consistency.** The zip includes `agile/SPRINT-01/02.md` and `REVIEW-01..03.md` but not `SPRINT-03.md`/`REVIEW-04.md`; they were evidently written after packaging, same precedent as the earlier review packets. Not an application defect.

## Remaining Windows checks

Perform these on Windows with a fresh local data directory and a separate disposable RailWorks tree; do not use the live game tree for writes or real vendor keys.

1. After C4-01/C4-02 are fixed, click **Settings → Adopt library mods** in a real browser: confirm the review modal opens, switching **Include path-only matches** re-previews, and **Take ownership** registers the files. Repeat with a real payware/freeware folder whose source packages are gone; confirm preview counts and an installed mod row.
2. Owned-adopted uninstall: confirm files move to the manager trash, unowned (reference-only) files stay, and updating an owned adopted mod creates a backup and restores on uninstall.
3. In a real browser, verify long route names no longer clip at narrow widths, whole-row click and Enter/Space open the detail panel, and the Missing tab scenario table/filter/Show assets work with real scan data (the headless probe cannot fully exercise the select).
4. Configure a real 7-Zip executable and preview a key-protected EXE with a dummy key: confirm the prompt appears before any payload is shown, the full file list is scanned after the key, wrong key/cancel errors are clear, the key is absent from plan/activity/error text, and no real vendor installer is run. Also test a ZIP with a ZipCrypto key and note behaviour for an AES-protected sample if one is available.
5. Genuine `serz.exe` scan of a real route/scenario: confirm route display names come from `RouteProperties.xml`, missing scenario attribution is correct, and the route-ID fallback appears when the XML is absent.
6. Carried-over Windows checks: native Browse dialogs, file locks/retry/backup restore, SMB/NAS paths, trash/restore, and real-browser layout/contrast for the new scenario table and route rows.

**Scope reminder:** This is a disposable-folder pilot review based on Linux headless tests, archive inspection, and synthetic DOM/API probes. No native Windows run, real `serz.exe`, real RailWorks content, vendor executable, or personal key was used. No production code was edited; only this verdict file was written.
