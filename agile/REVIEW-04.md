# Sprint 3 review packet — existing installs, scenario gaps, UI and EXE keys

**Build:** `TSC-ModManager-0.3.0.zip` · build id `50bd668a2d6859c8` · 37 files
**Archive SHA-256:** `544cd36f555200d27aab6b50c23f4c3e2003fa25de8f725128babaa67624e3a2`

## Scope

- **Existing installs without archives:** Library adoption now previews both byte-identical (`content_files`) and path-only (`path_only_files`) matches. `match_mode=structure` adopts files that exist at the same RailWorks path even when bytes differ. Ownership is an explicit opt-in; unowned adoptions stay reference-only. Owned ad versions back up existing bytes before update.
- **Missing assets by scenario:** Each missing asset carries `scopes` with route id/name, scenario id, scan scope name and aggregate flag. The Missing tab adds a scenario summary table, scenario filter and route/scenario names; route rows are clickable and show full names.
- **Referenced by names:** Missing asset scope labels use `RouteProperties.xml` display names when available, else route IDs.
- **Updates tab removed** from the UI; local update from Installed mods remains. Manifest API stays for later rework.
- **Key-protected packages:** Install preview accepts a vendor key/password; encrypted ZIP and 7-Zip-readable EXE payloads are scanned before install and the key is prompted (masked modal) when required. Key is not written to plan/logs and is cleared from the field after preview. 7-Zip failures do not leak command lines; stdin is isolated.
- **Head developer round-3 fixes:** adopted-owned update backup; 7-Zip exit handling; AES mapping; keyboard-accessible route rows; library preview/adopt mode consistency; removed dead Updates UI code; clearer ownership wording.

## Verification

- `python3 -m unittest discover -s tests -q` — **54 passed**
- `NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` — passed (nine tabs)
- `python3 -m compileall -q app.py tscmod` — passed
- `node --check web/app.js` — passed

Remaining Windows checks: real 7-Zip EXE/encrypted package, genuine `serz.exe` scan, native Browse, real-browser layout/contrast, SMB/NAS locks.
