# Sprint 3 client re-review round 3 — C4-01 and C4-02 fixes

**Verdict: satisfied** for the two changes requested in `CLIENT-VERDICT-04.md`. Both blockers are fixed in the packaged `web/app.js` and were verified independently against the extracted build with headless DOM probes. The full test suite now passes 55 tests and the GUI smoke passes from the archive. No production code was edited and no real executable or personal/vendor key was used; this file is the only repository write.

**Reviewed build:** `dist/TSC-ModManager-0.3.0.zip`
- Build id: `1e0bb7534dffaf87`
- Archive SHA-256: `63b316afd742971ec97f442daf79d764b4e0edc9a163b09690bfa7aca99ff1cf` (recomputed and matched)
- Contents: 41 zip entries = the 40 files declared in the internal `RELEASE.json` plus `RELEASE.json` itself. All 40 declared hashes and sizes match both `RELEASE.json` and the working tree byte-for-byte; `dist/MANIFEST.sha256` matches all 40 listed files.
- Archive hygiene: single `tsc-modmanager/` top level, no path traversal or backslash entries, no symlinks, no `__pycache__`, `.pyc`, database, `inspect/` or `dist/` content, and no private-path or secret patterns found.
- Working tree state: HEAD `63f7029` with uncommitted edits in `web/app.js` and `tests/test_feedback2.py`; the archive matches these edited files byte-for-byte.

## Blockers from CLIENT-VERDICT-04

### C4-01 — Settings "Adopt library mods" click handler — **fixed**

`web/app.js` now binds `click('settings-library',()=>reviewLibrary())`, so the DOM `MouseEvent` is no longer passed as `match_mode`; `reviewLibrary` defaults to `structure`.

Independent probe against the extracted archive with a real server and a synthetic payware library containing one installed path-only match:

- Clicking **Settings → Adopt library mods** sent `POST /api/library/scan` with `{"adopt":false,"match_mode":"structure"}`, received `200`, opened **Review existing library matches**, listed `Old Payware`, and showed no error toast.
- Ticking **Take ownership** and clicking **Register matching mods** sent `{"adopt":true,"match_mode":"structure","owned":true}`, received `200`, showed the "matching mods registered" toast, closed the modal, and left no error toast.
- The dashboard quick action remains wired through `reviewLibrary()` and is unaffected.

### C4-02 — Dismissing the vendor key prompt — **fixed**

`web/app.js` now has `closeModal()` and a shared `modalCancel` hook. `askKey` registers `modalCancel=()=>finish('')`; `✕`, Escape, and backdrop all call `shut()` → `closeModal()`, which invokes the pending cancel callback so the promise resolves to `''`. `finish` is guarded by `done` so the cancel callback cannot resolve twice or recurse indefinitely.

Independent probe against the extracted archive with a stub `POST /api/install/preview` returning `400` with the key/password message:

- For each of **✕**, **Escape**, and **backdrop** dismissal: the masked **Vendor key required** prompt opened, **Analyse** became disabled, dismissal hid the modal and re-enabled **Analyse**, and the original error toast was shown. Immediately clicking **Analyse** again issued a new preview request and reopened the prompt, proving the first attempt's promise had resolved rather than remaining pending.
- The prompt's own **Cancel** button also hid the modal and re-enabled **Analyse**.
- Entering a dummy key (`TEST-DUMMY-KEY`) and clicking **Use key** closed the prompt and sent the retry with `password:"TEST-DUMMY-KEY"` in the request body.

## Test and smoke evidence (from the extracted archive)

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -q` → **Ran 55 tests in 53.106s — OK**.
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` → **passed**: "all nine tabs, root status, settings, nonmutating preview, accented install, masked dummy key and confirmed uninstall. Not a browser rendering test."
- `python3 -m compileall -q app.py tscmod` and `node --check web/app.js` → passed.
- The added test `test_ui_settings_adopt_handler_and_modal_cancel` raises the suite from 54 to 55; it is a source-string assertion, so the DOM probes above are the behavioral evidence for both fixes.

## Remaining Windows checks

These remain unverified here and should be performed on Windows with a fresh local data directory and a separate disposable RailWorks tree; do not use the live game tree for writes or real vendor keys.

1. Real browser: **Settings → Adopt library mods** opens the review modal, switching **Include path-only matches** re-previews, and **Take ownership** registers the files. Repeat with a real payware/freeware folder whose source packages are gone.
2. Owned-adopted uninstall moves files to the manager trash, keeps unowned/reference-only files, and updating an owned adopted mod backs up existing bytes and restores on uninstall.
3. Real browser: long route names do not clip at narrow widths, whole-row click and Enter/Space open the detail panel, and the Missing tab scenario table/filter/**Show assets** work with real scan data.
4. Configure a real 7-Zip executable and preview a key-protected EXE with a dummy key: prompt appears before payload details, full file list is scanned after the key, wrong-key/cancel errors are clear, the key is absent from plan/activity/error text, dismissal by ✕/Escape/backdrop/cancel re-enables Analyse, and no real vendor installer is run. Also test a ZipCrypto ZIP and note behaviour for an AES-protected sample.
5. Genuine `serz.exe` scan: route display names from `RouteProperties.xml`, missing scenario attribution, and route-ID fallback when the XML is absent.
6. Carried-over checks: native Browse dialogs, file locks/retry/backup restore, SMB/NAS paths, trash/restore, and real-browser layout/contrast for the new scenario table and route rows.

## Non-blocking observations

- **Wrong key remains in the masked field after a failed retry.** `preview()` still clears `#install-password` only on success/cancel, not when the retry request fails. It is masked, but clearing on error would better match the README promise.
- **Fix edits are uncommitted.** `web/app.js` and `tests/test_feedback2.py` differ from HEAD `63f7029` in the working tree. The reviewed archive contains these edits, but commit them before handoff so the source history matches the released build.
- **README drift persists.** The Updates section still says the tab is "hidden for now" although the tab/section is removed (API retained), and the Windows checklist still references a local update manifest UI.
- **AES ZIP limitation and 7-Zip `-p` process-list visibility** remain as described in `CLIENT-VERDICT-04.md`; unchanged in this round.

**Scope reminder:** This review used Linux headless tests, extracted-archive inspection, and synthetic DOM/API probes against the packaged build. No native Windows run, real `serz.exe`, real RailWorks content, vendor executable, or personal key was used. No production code was edited; only this verdict file was written.
