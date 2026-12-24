# Sprint 2 — Mathijs feedback fixes

**Dates:** Mon 2027-01-04 → Fri 2027-01-08 (planning published 2026-12-24 from Mathijs's Sprint 1 feedback)
**Owner:** Product Owner / Scrum Master
**Review:** Fri 2027-01-08, 12:00 UTC · **Client verdict due:** 16:00 UTC
**Baseline:** Sprint 1 accepted by the Client Agent for a disposable-folder pilot only
(`agile/CLIENT-VERDICT-02.md`). Working tree already contains uncommitted work toward
items 1–3 (`tscmod/native_scanner.py`, scanner job API in `tscmod/server.py`,
`inspect_railworks` in `tscmod/config.py`, Scanner tab in `web/`, preview CSS,
JSON filter in `_browse_dialog`, `tests/test_native_scanner.py`). It is **not yet
reviewed, committed, or verified** and counts as work in progress, not done.

## Sprint goal

Make the manager usable for Mathijs on his own RailWorks tree without a separate
C# scanner: it must recognise his RailWorks folder, scan routes and scenarios
from inside the GUI, and show legible install-preview metadata. Updates manifest
browse must also offer `.json` files.

**Demo script:** fresh data directory → Settings accepts a real RailWorks root
(Assets and/or Content/Routes) and shows why an invalid one fails → Scanner tab
lists routes, runs a scan with progress, results appear in Routes / Missing →
Install preview shows readable name/version/provider/product → Updates → Browse
shows and selects a `.json` manifest.

## Capacity and ownership

| Role | Primary items |
|---|---|
| Head Developer | S2-01 (UI/root), S2-02 (UI), review and merge |
| Senior Developer | S2-02 backend (`native_scanner.py`, jobs API), S2-01 `config.py` |
| Intern | S2-03 regression tests, README updates |
| QA Engineer | S2-04 independent verification, contrast/manual checks |
| PO / Scrum Master | plan, review packet, acceptance paperwork |

Sizes: **S** ≤ ½ day, **M** ≈ 1 day, **L** ≈ 2 days. Only start items whose AC
are confirmed. Code is merged by Head Developer after review by Senior Developer
or QA; authors never accept their own work.

## Backlog

### S2-01 — RailWorks root recognition and diagnostics
**Owner:** Senior Developer (`config.py`, `scanner.py`), Head Developer (UI) · **Size:** M · **Priority:** Must
**Acceptance criteria**
- A root is valid when it is a directory containing `Assets/` **or** `Content/Routes/`; a Steam-detected candidate is accepted on the same test, not merely for existing.
- Settings shows a status line after the field: valid (which folders were found, and whether `serz.exe` is present) or the specific reason it is not (missing, not a directory, inaccessible, neither folder). Save returns the same message as a warning when invalid.
- The dashboard header pill, Scanner tab, Routes and Missing explain an unset/invalid root instead of silently showing empty data. Scanning is disabled with the reason when invalid.
- Changing root while mods/scans exist warns instead of being a hard error at save; existing tracked paths stay relative and the user is told to verify mods.
- `Content/Routes`-only trees (no `Assets/`) are usable for scanning; tests cover valid, assets-only, content-only, wrong folder and missing folder.

### S2-02 — Built-in scanner in the GUI
**Owner:** Senior Developer (backend), Head Developer (UI) · **Size:** L · **Priority:** Must
**Acceptance criteria**
- **Scanner** tab lists routes from `Content/Routes` (route name, ID, scenario count, last scan), with select all / select none and an "include scenarios and all-scenarios aggregate" option.
- **Start scan** runs as a background job with polled progress (current/total/label) and a log; only one scan runs at a time (second request gets a clear conflict message). Controls re-enable on completion or error.
- Results are stored in `scans` / `scan_assets` and appear in **Routes & dependents** and **Missing assets**. Re-scanning replaces the same route's rows without duplicating them; exact route/scenario scope from CV-03 is preserved.
- `.bin` files are converted with `serz.exe` found in the RailWorks folder (case-insensitive); plain XML-text `.bin` files are read directly. A missing `serz.exe` or a conversion failure produces a visible warning and a truthful partial result, never a silent skip.
- Scan is read-only for the game folder. Failure is reported in the tab with the error message, and no "complete" banner appears.
- The legacy **Settings → Import scanner state** (C# `state.json`) still works and is documented as optional; the UI no longer implies it is required. Failure to find/make the temp folder or write the DB is reported.
- Tests cover route listing, job lifecycle, root diagnostics, and settings root change on a synthetic tree (`tests/test_native_scanner.py`), plus API smoke.

### S2-03 — Install preview metadata contrast
**Owner:** Head Developer · **Size:** S · **Priority:** Must
**Acceptance criteria**
- In the **Install package** preview, the labels and values for Name, Version, Provider, Product (and Category / Existing key) are clearly readable in the dark theme — both label text and input text/placeholder, in default, hover and focus states.
- Contrast of label and value text against its background meets WCAG AA (≥ 4.5:1) for the 12.5–13 px text; check computed colours, not only CSS source.
- Change is CSS-only and scoped so no other form regresses; screenshots of the preview on a fresh data directory attached to the review packet.
- Automated check for the preview token colours/contrast ratio (or a documented manual check if a real render is unavailable here).

### S2-04 — Manifest browse shows JSON files
**Owner:** Head Developer · **Size:** S · **Priority:** Must
**Acceptance criteria**
- The Updates manifest **Browse…** dialog offers `.json` files (alongside packages and text/key files) and allows selecting a manifest; choosing one fills the path and **Check** reads it.
- The filter applies to the shared file dialog without hiding package or key-file types; a typed full path still works where the native dialog is unavailable.
- Covered by a check on the dialog filter list (or a documented Windows-only check where Tk is unavailable in CI); README notes Browse works for manifests.

### S2-05 — Tests, README, review packet
**Owner:** Intern (tests/README), QA (verification), PO/SM (packet) · **Size:** M · **Priority:** Must
**Acceptance criteria**
- Regression tests pass (`python -m pytest -q` or the project's `unittest` command — README must name the one that works) with no network and still cover the Sprint 1 install/verify/uninstall and scanner-import flows.
- README reflects the built-in Scanner tab, root diagnostics, optional `state.json` import, and manifest Browse; no claims beyond what was verified.
- `agile/REVIEW-03.md` lists AC status, commands/evidence, open defects by severity, and the unverified Windows items below.
- `agile/CLIENT-ACCEPTANCE.md` carries the Client Agent verdict.

## Test plan

1. **Unit/integration (Linux CI/headless):** synthetic RailWorks trees with `Assets/` only, `Content/Routes/` only, both, wrong folder, missing folder; synthetic `.bin` XML and non-XML files; fake `serz.exe` or mocked conversion to cover found/missing/failing cases; route listing; scan job start → poll → done/error; single-job conflict; re-scan idempotency; settings root change warning; legacy `state.json` import unchanged; preview contrast computation; browse filter includes `*.json`; existing regression suite.
2. **GUI smoke:** DOM/API smoke (`tests/gui-smoke.cjs`) updated for the Scanner tab and root status; not a substitute for a browser render.
3. **Manual run on a fresh data directory:** demo script on a disposable tree; invalid root messages in Settings, Scanner and Routes; scan completes with progress and warnings; routes/missing pages match; preview readable.
4. **Independent QA:** someone other than the author repeats the demo script, checks the failure paths (missing root, missing `serz.exe`, concurrent scan) and records evidence.

## Definition of Done

As `TEAM.md`:

- [ ] Acceptance criteria met and demonstrated, not inferred from code.
- [ ] Reviewed by someone other than the author; merged by Head Developer.
- [ ] Automated tests added/updated and passing; existing install → verify → uninstall and scanner import flows still pass.
- [ ] User path exercised in the running GUI on a fresh data directory.
- [ ] Failures visible and actionable; no silent skip, no silent partial scan.
- [ ] Scan remains read-only for RailWorks; no new runtime dependency; no secrets in logs.
- [ ] README updated.
- [ ] QA evidence in `agile/REVIEW-03.md`; Client Agent verdict **satisfied** (or listed deferrals explicitly accepted).

## Client sign-off

1. PO/SM publishes `agile/REVIEW-03.md` at 10:00 UTC with per-item evidence (commit SHA, test output, manual checklist, screenshot of the preview).
2. Client Agent reviews and, where possible, runs the build on Windows against a fresh data directory and disposable tree.
3. Client Agent records `satisfied` or `changes requested` in `agile/CLIENT-ACCEPTANCE.md`; any open blocker or major defect means `changes requested`. Rework within 48 h or carry to Sprint 3 with the Client Agent informed.
4. Mathijs keeps final authority over requirements and release. `satisfied` closes the sprint; release tagging still needs Head Dev + QA sign-off.

## Windows checks still required (not provable on this host)

- [ ] Run on the real RailWorks folder: root accepted, `serz.exe` found, and a **real route `.bin`** converts and scans; record a route's reference count and missing items. Also test a tree without `serz.exe` to see the warning.
- [ ] Real browser render of the Install preview: Name/Version/Provider/Product legible in the dark theme, including focus/hover; attach screenshot.
- [ ] Native **Browse…** in Updates shows `.json` files and selects the manifest; check the package/key filters are not broken.
- [ ] Windows file-lock and NAS/SMB checks carried over from Sprint 1 remain open (updates, uninstall retry/trash, library offline warnings).
- [ ] Keep the database local; do not point this sprint at the live game tree for write operations or use real vendor keys.

## Risks

| Risk | Mitigation |
|---|---|
| Windows `serz.exe` output differs from synthetic XML | Real-route Windows check above; parse failures are warnings, not silent passes |
| No Windows/browser render in CI | CSS contrast checked by computed ratio; screenshot and click-through assigned to Client Agent/Mathijs |
| Tk unavailable headless blocks Browse test | Unit-check filter configuration; native dialog check listed for Windows |
| Working-tree scanner code unreviewed | Head Developer review before merge; tests must pass from clean checkout |
