# Sprint 4 — Fresh Start mode (clean setup for a fresh install / mod database)

**Request (Mathijs):** "Can you do another sprint" — after we offered a **Fresh Start** mode: start with a new data directory, skip the adoption tools, and show a clean setup checklist for a clean reinstall / fresh mod database.
**Owner:** Product Owner · **Plan date:** 2026-12-24 · **Baseline:** v0.3.0, 54 tests passing (Sprint 3 accepted in `agile/CLIENT-VERDICT-05.md`).
**Target version:** v0.4.0.

## Sprint goal

Let a user with a clean RailWorks install start with an empty manager database, never touch or delete existing data, and see a checklist that walks them from "RailWorks folder valid" to "first package installed" — without making legacy adoption tools feel mandatory.

**Demo script:** launch `TSC-ModManager-Fresh.bat` (or `app.py --fresh`) → new `TscModManager-Fresh-YYYYMMDD-HHMMSS` data directory and empty DB → **Fresh Start** tab shows unchecked clean-setup checklist → Settings (valid RailWorks root) → Scanner (baseline scan) → Settings (package library root) → Install package (first install) → checklist ticks complete → reset modal requires typing `FRESH`, archives the old DB/staging/backups/trash into `data/archive-<timestamp>/`, recreates a clean DB, and leaves the game folder untouched.

## Scope

**In scope:** `--fresh` launcher + timestamped data directory; confirmed reset that *archives* (never deletes) current manager data; optional carry-over of settings and license keys; Fresh Start checklist API + tab; README/tests/version.
**Out of scope:** deleting or uninstalling game files, auto-removing old mods/tracked records from RailWorks, removing or hiding the adoption/library features, live Windows validation, cloud/remote sync, deleting archives automatically.

## Capacity and ownership

| Role | Primary items |
|---|---|
| `backend_senior` | S4-01 launcher flag/arg forwarding, S4-02 API/store/config, S4-04 unit tests |
| `intern` | S4-01 `.bat` launchers, S4-04 README section (reviewed) |
| `frontend_senior` | S4-03 Fresh Start tab, checklist, reset modal, `tests/gui-smoke.cjs` |
| `qa_engineer` | S4-04 independent tests `tests/test_*_qa.py`, full-suite pass/fail |
| `head_developer` | architecture/code review, no production edits |
| `security_reviewer` | reset/archive path safety, key retention, scan-job guard review |
| `ux_accessibility` | checklist/modal keyboard, focus, contrast, error text review |
| `release_engineer` | clean v0.4.0 artifact + SHA-256 after acceptance |
| `client` | independent acceptance on the exact build (`agile/CLIENT-VERDICT-NN.md`) |
| `coordinator` | task packet, integration, gate sequence |

Sizes: **S** ≤ ½ day, **M** ≈ 1 day.

## Backlog

### S4-01 — `--fresh` data directory and launcher
**Owner:** `backend_senior` (`app.py`) · **Reviewer:** `head_developer`; launchers by `intern` · **Size:** S · **Priority:** Must

**Acceptance criteria**
- `python app.py --fresh` creates a new data directory named `TscModManager-Fresh-YYYYMMDD-HHMMSS` under the normal data parent (or under an explicitly passed `--data` parent) and points the app at it; the timestamp is UTC and a same-second collision gets a unique suffix instead of reusing/overwriting an existing directory.
- The new directory starts with an empty `modmanager.db`, and `fresh_start=1` is written into its settings; the printed startup banner shows the chosen data directory and database path.
- `--data` still works exactly as before when `--fresh` is not given; combining `--fresh` with `--data` uses that path as the parent, never the target directory itself.
- `TSC-ModManager-Fresh.bat` starts the app with `--fresh`; `TSC-ModManager.bat` forwards any extra arguments (`%*`) to `app.py` so `TSC-ModManager.bat --fresh` works too. Both keep the existing `py` / `python` fallback and error pause.
- A failed directory creation (permission/invalid parent) prints a clear error and exits nonzero; no partial app start.
- Unit test covers: default parent naming pattern, collision suffix, settings flag, `--data` parent behavior, and unchanged `--data`-only behavior.

### S4-02 — Reset API, archiving, and checklist state
**Owner:** `backend_senior` (`tscmod/server.py`, `tscmod/store.py`, `tscmod/config.py`, optional new `tscmod/fresh.py`) · **Reviewer:** `head_developer`, `security_reviewer` · **Size:** M · **Priority:** Must

**Acceptance criteria**
- `POST /api/fresh/reset` requires JSON body `{"confirm": "FRESH", "keep_settings": bool, "keep_keys": bool}` (bools strict). Missing/wrong `confirm` → 400 with a message, nothing archived or changed. Non-local origin/header rules match the existing API boundary.
- While a scan job is running, reset returns 409 with a clear message and changes nothing. A job that finishes before the check does not block.
- On success: the current `modmanager.db`, `staging/`, `backups/` and `trash/` are moved (not deleted) into `data/archive-<timestamp>/` (same UTC timestamp format; unique on collision). Absent staging/backups/trash are skipped without error. File names inside the archive preserve the original layout; nothing under `archive-*` is ever removed by the app.
- A fresh empty database is created at the normal location, with `fresh_start=1`. With `keep_settings=true`, the prior settings are carried over except `fresh_start` (which stays `1`); with `keep_keys=true`, license keys are carried over. With `false`, that data stays only in the archive. Response returns the archive path, the new database path, and what was carried over — never key values.
- If archiving fails partway, the app reports the error and does not leave a half-migrated active database silently; the DB is only swapped after its move/archive succeeds. SQLite connections are closed before move and reopened after.
- `GET /api/state` exposes `fresh_start` (bool from settings) and a `checklist` array/object with stable ids, labels, done flags and target tab: `railworks_root_valid` (root passes existing validity test), `baseline_scan_done` (at least one stored route scan/scan_assets row), `library_root_configured` (at least one library root), `no_legacy_adopted_mods` (no mods flagged adopted/reference from Adopt library), `first_package_installed` (at least one mod installed through the manager, not adopted-only). Checklist is computed from live state, not stored stale.
- Reset never writes to or deletes anything under the RailWorks/game tree; a test with a sentinel file in a synthetic RailWorks tree proves it is untouched.
- Tests cover 400/409 paths, each `keep_*` combination, archive contents, collision suffix, checklist transitions, and API smoke.

### S4-03 — Fresh Start tab and reset modal
**Owner:** `frontend_senior` (`web/index.html`, `web/app.js`, `web/style.css`, `tests/gui-smoke.cjs`) · **Reviewer:** `ux_accessibility` · **Size:** M · **Priority:** Must

**Acceptance criteria**
- A **Fresh Start** tab appears in the main navigation and opens a clean-setup checklist showing the five S4-02 items with done/pending state, each with a working link or button to the relevant tab/action: **Settings** (RailWorks root, library root), **Scanner** (start baseline scan), **Install package** (install first package).
- The tab states plainly that adoption/adopt-library tools are optional and can be skipped for a fresh install, and that the checklist is a guide, not a gate — normal tabs remain usable before it is complete.
- A **Fresh Start reset** button opens a modal that requires typing exactly `FRESH` (case-sensitive), has `Keep settings` and `Keep keys` checkboxes (default off), and displays a warning that reset archives manager data only and **does not uninstall or delete game files**. Submit is disabled until `FRESH` is typed; Cancel/Escape closes without calling the API; error responses (400/409) are shown in the modal.
- After a successful reset the checklist refreshes, `fresh_start` state updates, and the message names the archive folder. The tab also notes when the app was launched with `--fresh`.
- All new controls are keyboard reachable with visible focus, modal traps/returns focus and is labelled; text/background contrast meets WCAG AA; layout does not clip at the supported narrow width. No unescaped server value is inserted into the DOM.
- `tests/gui-smoke.cjs` covers tab presence, checklist rendering from `/api/state`, typed-confirmation gating, and reset request payload/response handling.

### S4-04 — Documentation, tests, version 0.4.0
**Owner:** `intern` (README), `backend_senior` (unit tests), `qa_engineer` (independent tests) · **Reviewer:** `head_developer` · **Size:** S · **Priority:** Must

**Acceptance criteria**
- README gains a **Fresh Start** section: when to use it (clean reinstall / new mod database), `TSC-ModManager-Fresh.bat` and `--fresh` behavior, what reset archives and what it never touches, optional keep-settings/keep-keys, the checklist items, and that adoption tools are optional. Only implemented behavior is documented.
- New tests: `tests/test_fresh.py` (backend) and `tests/test_fresh_qa.py` (QA, independent, disposable temp dirs and synthetic fixtures, no real keys/game data). Full suite passes and the README names the exact command.
- Version strings updated to `0.4.0` in `tscmod/__init__.py` and `APP_VERSION` in `tscmod/server.py`; `/api/health` reports it.
- `agile/REVIEW-05.md` (or next free number) records AC status, exact commands/test counts, and unverified Windows/browser checks.

## Test plan

1. **Unit/integration (headless):** `--fresh` naming/collision; reset body validation and scan-job conflict; archive move semantics for each of DB/staging/backups/trash present/absent; keep-settings/keys combinations; checklist computation before/after steps; sentinel game file untouched; API smoke.
2. **GUI smoke:** `node --check web/app.js` and `tests/gui-smoke.cjs` for the tab, checklist, modal gating and payload.
3. **Independent QA:** `tests/test_fresh_qa.py` using only temp directories and dummy keys; full suite green.
4. **Windows/manual (unverified here):** run both `.bat` files on Windows with real paths; confirm timestamped `%LOCALAPPDATA%\TscModManager-Fresh-*`, browser render/focus of tab and modal, and that a real RailWorks tree is untouched by reset. Record as unverified until directly tested.

## Risks

- **Data-loss perception / archive growth:** reset only moves data into `archive-<timestamp>/`; docs must say archives are kept until the user removes them. Mitigation: response/modal name the archive path.
- **SQLite or open-file locks on Windows** could make moving the DB fail; mitigation: close store and scan job first, fail visibly and leave the original active.
- **Keep-keys carry-over** could leak key material into responses/logs; mitigation: never return key values, security review gate.
- **`--fresh` called twice** could stack data dirs; mitigation: timestamped unique directory and clear banner printout, no reuse.
- **Scope creep to deletion/adoption changes** is explicitly out of scope; Client Agent rejects such additions mid-sprint.

## Gate plan

1. Plan/backlog approved (PO + Scrum Master): `agile/SPRINT-04.md` (this file).
2. Implementation: S4-01/S4-02 create a blank DB; S4-03 implements UI; S4-04 documents and tests. Disjoint write scopes per item; Coordinator integrates.
3. Independent QA (`qa_engineer`): tests + full suite with exact counts.
4. `head_developer` review: no open Critical/High findings.
5. `security_reviewer`: path safety of archive naming/move, no traversal via `--fresh`/`--data`, no deletion, scan-job guard, key handling; findings in `agile/SECURITY-NN.md`.
6. `ux_accessibility`: keyboard, focus trap, contrast, error/empty states, layout; findings reported (UI change, gate applies).
7. `release_engineer`: clean v0.4.0 artifact from allowlist, build id + SHA-256, archive audit.
8. `client`: independent acceptance against exact build hash → `agile/CLIENT-VERDICT-NN.md`; blockers/major findings return to the owning implementer with regression tests and a full rerun (max 2 rework loops, then escalate to Mathijs).
9. Mathijs handoff with evidence and remaining Windows checks.
