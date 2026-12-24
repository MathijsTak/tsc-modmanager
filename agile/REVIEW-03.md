# Sprint 2 review packet — Mathijs feedback fixes

**Build:** `TSC-ModManager-0.2.0.zip` · build id `62f3ec4d584dfade` · 33 files
**Archive SHA-256:** `86a429af166003c480c9bfdc13a5131d19ba6638d7865a9daf15611d7bb37c56`

## Items

| Feedback / finding | Change | Evidence |
| --- | --- | --- |
| RailWorks set but not recognised | New `inspect_railworks` diagnostics (exists, is dir, Assets, Content/Routes, serz.exe, exact reason). Settings accepts a parent folder containing `RailWorks`. Root changes are allowed with a warning instead of being blocked; root pill and Settings show the diagnostic. Root validation is cheap (no directory listing per asset). | `test_root_diagnostics_and_recognition`, `test_scanner_api_job_and_settings_root_change`, QA `test_sprint2_qa` root cases |
| Scanner in GUI | New **Scanner** tab: route list, select all/none, include-scenarios option, background scan job with progress/log/result, job polling API, single-job guard. Built-in scanner ports TscRouteScanner logic: `serz.exe` conversion, plain XML fallback, loose + `.ap` routes/scenarios, route/scenario/all-scenarios scans, atomic per-route replacement. Legacy state.json import remains. | `test_native_scanner.py` (3), QA 13 tests incl. packed `.ap` and mocked serz |
| Preview Name/Version/Provider/Product invisible | `color-scheme: dark`, explicit bright label/input colors and dark input backgrounds under `.preview-meta`; preview metadata grid uses that class. QA computed WCAG AA contrast. | QA contrast test, `web/style.css` |
| Manifest Browse cannot select JSON | Native dialog now has a **JSON manifest** filter plus package/key filters. | QA mocked Tk dialog test |
| Head developer findings | Atomic route scans; scan job store inside try/finally; root change rejected during active scan; empty route list rejected; route-ID trimming; boolean validation; job errors shown in the tab; quick action opens Scanner; invalid-root banners cleared/explained; zip/permission errors handled; BOM-less UTF-16 and `.xml` handling; ntpath path extension + NFC/fold keys; scoped preview CSS. | full suite + code inspection |

## Verification

- `python3 -m unittest discover -s tests -q` — **35 passed**
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` — passed (10 tabs, root status, preview, install, key, uninstall)
- `python3 -m compileall -q app.py tscmod` — passed
- `node --check web/app.js` — passed

Note: packed `.ap` route ID derivation mirrors the C# tool (`archive.parent.name`), so top-level archives under `Content/Routes` share the `Routes` id; real route archives normally live in `Content/Routes/<route>/`. Windows validation with genuine `serz.exe` and route `.bin` files is still required.
