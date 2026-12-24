# Sprint 4 — Gate Checklist and Status

**Sprint:** 4 — Fresh Start mode
**Packet:** [`agile/SPRINT-04.md`](SPRINT-04.md)
**Facilitator:** `scrum_master`
**Date:** 2026-12-24
**Target version:** v0.4.0
**Baseline:** v0.3.0, 54 tests passing (Sprint 3 accepted in `agile/CLIENT-VERDICT-05.md`)

**Status legend:** `DONE` = evidence recorded; `IN PROGRESS` = partially prepared but not independently verified; `PENDING` = gate not started or no evidence; `BLOCKED` = cannot proceed.

**Decision:** Sprint 4 is **not ready for user handoff**. Plan and implementation candidate are in place; every independent gate (QA, Head Developer, Security, UX, Release, Client) is still open. No gate has been skipped.

---

## 1. Team and manifest verification

Command run:

```text
python3 agents/validate_team.py
```

Result: `Team: Mathijs Delivery Team — 13 roles` … `VALID` (exit 0).

- Team size: **13 roles**, above the required minimum of 10.
- Manifest: `agents/team-manifest.json`; charter: `TEAM.md`.
- Every Sprint 4 task is assigned to a named manifest role. The Sprint 4 packet does not use anonymous agents or self-invented roles.
- `data_integration` is on the roster but has no Sprint 4 backlog item; this is acceptable because the sprint changes no format parsing.

---

## 2. Definition of Ready (Sprint 4)

| # | Ready criterion | Status | Evidence / note |
|---|---|---|---|
| R1 | Sprint packet exists with goal, ordered backlog, and acceptance criteria for every item | **MET** | `agile/SPRINT-04.md`: goal, demo script, S4-01…S4-04, AC per item |
| R2 | Role assignments and disjoint write scopes are filled | **MET** | Packet capacity table + per-item owners; backend (`app.py`, `tscmod/*`), frontend (`web/*`, `tests/gui-smoke.cjs`), intern (`.bat`, README), QA (`tests/test_fresh_qa.py`) |
| R3 | Test plan and disposable fixtures are identified | **MET** | Packet test plan §§1–4; temp directories and synthetic RailWorks trees required; no real keys/game data |
| R4 | Required gates and independent reviewers are named | **MET** | Packet gate plan + `agents/AGILE-RULES.md` §7; QA, Head Developer, Security, UX, Release, Client named |
| R5 | Out-of-scope items are explicit | **MET** | Packet scope: no game-file deletion/uninstall, no adoption removal, no live Windows validation, no cloud sync, no automatic archive deletion |
| R6 | Risks and escalation path are recorded | **MET** | Packet risks; max 2 rework loops then escalation to Mathijs |

**DoR verdict:** satisfied. Implementation was authorized to start.

---

## 3. Gate assignments, independence, and status

| Gate | Owner (manifest role) | Independent of implementation? | Writes production code? | Status | Evidence / next action |
|---|---|---|---|---|---|
| Plan / backlog | `product_owner` + `scrum_master` | Yes | No | **DONE** | `agile/SPRINT-04.md` approved; this checklist records DoR |
| Implementation | `backend_senior`, `frontend_senior`, `intern` | — (implementers) | Yes | **DONE (candidate)** | Working tree: 11 modified files, 4 new paths; v0.4.0 strings present in `tscmod/__init__.py` and `tscmod/server.py`; see §4 |
| Unit / integration tests authored with implementation | `backend_senior`, `frontend_senior` | — (implementers) | Yes (tests) | **IN PROGRESS** | `tests/test_fresh.py` and updated `tests/gui-smoke.cjs` exist; no recorded full-suite result yet |
| Independent QA | `qa_engineer` | **Yes** | No | **PENDING** | `tests/test_fresh_qa.py` does not exist yet; need independent tests plus full-suite pass/fail with exact counts |
| Architecture / code review | `head_developer` | **Yes** | No | **PENDING** | No `agile/REVIEW-05.md` (or next free review) yet; must confirm no open Critical/High findings |
| Security review | `security_reviewer` | **Yes** | No | **PENDING** | No `agile/SECURITY-NN.md` yet; must cover archive path safety, `--fresh`/`--data` traversal, no deletion, scan-job guard, key handling, no key values in responses/logs |
| UX / accessibility review | `ux_accessibility` | **Yes** | No | **PENDING** | UI change applies (Fresh Start tab + reset modal); need keyboard/focus-trap/contrast/error-state/layout findings |
| Clean build / release audit | `release_engineer` | **Yes** | No | **PENDING** | No clean v0.4.0 build id or SHA-256 yet; must build from explicit allowlist and audit archive |
| Client acceptance | `client` | **Yes** | No | **PENDING** | No `agile/CLIENT-VERDICT-06.md`; must review the exact candidate hash, not the working tree |
| Final authority / handoff | Mathijs | — | — | **PENDING** | Requires all prior gates plus remaining Windows/manual checks listed |

### Independence statement

- Implementers for Sprint 4: `backend_senior`, `frontend_senior`, `intern`. None of them may issue final QA, acceptance, security, UX, or release approval for their own work.
- Independent reviewers: `qa_engineer`, `head_developer`, `security_reviewer`, `ux_accessibility`, `release_engineer`, and `client`. They have report-only write scope (`agile/*` findings), not production-code write scope.
- `coordinator` integrates and dispatches but is not a substitute for any independent gate.
- `product_owner` and `scrum_master` own the plan gate and are independent of implementation.
- `client` never implements and must accept the exact built candidate, not an uncommitted tree.

---

## 4. Implementation candidate evidence

`git status --short` shows an uncommitted candidate:

- Modified: `README.md`, `TSC-ModManager.bat`, `app.py`, `tests/gui-smoke.cjs`, `tscmod/__init__.py`, `tscmod/config.py`, `tscmod/server.py`, `tscmod/store.py`, `web/app.js`, `web/index.html`, `web/style.css`
- New: `TSC-ModManager-Fresh.bat`, `tests/test_fresh.py`, `tscmod/fresh.py`
- `git diff --stat`: 11 files changed, 358 insertions(+), 23 deletions(-) before counting the new untracked files.

Version check:

- `tscmod/__init__.py`: `__version__ = "0.4.0"`
- `tscmod/server.py`: `APP_VERSION = "0.4.0"`; exposed through `/api/health`

This is **candidate evidence only**. It is not a release build and not accepted work. The release gate must hash a committed, clean artifact.

---

## 5. Definition of Done (Sprint 4)

| # | Done criterion | Status | Evidence still required |
|---|---|---|---|
| D1 | All backlog acceptance criteria have evidence | **PENDING** | Per-item AC matrix with commands/results, not just code presence |
| D2 | QA wrote and ran independent tests; full suite passes | **PENDING** | `tests/test_fresh_qa.py`, exact `Ran N tests … OK` output, full-suite count |
| D3 | Head Developer review has no open Critical/High findings | **PENDING** | Review report with ranked findings and verified-sound list |
| D4 | Security review covers extraction, paths, keys, destructive actions | **PENDING** | Security report covering archive naming/move, traversal, scan-job 409, key retention/no leakage, game-tree sentinel |
| D5 | UX review covers contrast, keyboard access, focus trap, error states, layout | **PENDING** | UX report; UI change makes this gate mandatory |
| D6 | Clean artifact built; build id + SHA-256 recorded; archive audit clean | **PENDING** | Release Engineer output from allowlist; no dirty-tree build |
| D7 | Client verdict is `satisfied` for the disposable scope | **PENDING** | `agile/CLIENT-VERDICT-06.md` against the exact build hash |
| D8 | README/limitations and remaining Windows checks listed | **IN PROGRESS** | README Fresh Start section exists in diff; must be Intern-reviewed and match implemented behavior; unverified Windows/browser checks must be explicit |
| D9 | Sprint review packet, verdict, and retro are committed | **PENDING** | Final commit(s) incl. `GATE-04.md`, review reports, verdict, retro |

**DoD verdict:** not met. Handoff is blocked until D1–D9 close or an explicit, documented scope decision is recorded by Mathijs.

---

## 6. Gate sequence and next actions

Mandatory order from `agents/AGILE-RULES.md` §2.6: plan → implementation → tests → QA → Head Developer → Security → UX → clean rebuild → Client acceptance → user handoff.

1. **Coordinator:** freeze the candidate and commit/integrate the disjoint implementation scopes so reviewers have a stable tree; do not rebuild yet.
2. **QA Engineer:** add `tests/test_fresh_qa.py`, run the independent tests and the full suite, and report exact commands, test counts, and any failures. Owner: `qa_engineer`.
3. **Head Developer:** review S4-01…S4-04 code and tests; report Critical/High findings first. Owner: `head_developer`.
4. **Security Reviewer:** review reset/archive path handling, `--fresh`/`--data`, scan-job guard, and key retention/leakage. Owner: `security_reviewer`.
5. **UX/Accessibility Reviewer:** review the Fresh Start tab, checklist, reset modal, focus handling, contrast, and narrow-width layout. Owner: `ux_accessibility`.
6. **Release Engineer:** after fixes and a green full suite, build one clean v0.4.0 artifact from the allowlist, record build id + SHA-256, audit the archive. Owner: `release_engineer`.
7. **Client Agent:** accept or reject that exact artifact in `agile/CLIENT-VERDICT-06.md`. Owner: `client`.
8. **Coordinator → Mathijs:** handoff with evidence, scope, and remaining Windows/manual checks.

If QA or any reviewer raises a blocker/major finding: regression test → fix by owning implementer → full rerun → new build id → fresh Client verdict. Maximum 2 rework loops, then escalate to Mathijs with the remaining blocker.

---

## 7. Impediments and risks

| ID | Impediment / risk | Impact | Owner | Next action |
|---|---|---|---|---|
| I1 | Implementation is uncommitted in a dirty working tree | Reviewers cannot pin a stable candidate; release build would be non-reproducible | `coordinator` | Integrate and commit the candidate before QA/review evidence is collected |
| I2 | No independent QA test file or recorded suite result | QA gate is `PENDING`; cannot claim the full suite is green | `qa_engineer` | Add `tests/test_fresh_qa.py`; run full suite; report exact counts |
| I3 | No Head Developer, Security, or UX report exists | Three independent gates are open; handoff blocked | `head_developer`, `security_reviewer`, `ux_accessibility` | Produce reports in `agile/` using the mandatory format |
| I4 | No clean build id or SHA-256 | Release and Client gates cannot start meaningfully | `release_engineer` | Build after fixes; record hash and archive audit |
| I5 | No Client verdict for v0.4.0 | Sprint cannot close or publish | `client` | Review the exact candidate hash in `agile/CLIENT-VERDICT-06.md` |
| I6 | Reset/archive handling is inherently destructive-looking; archive growth is unbounded by design | Data-loss perception and disk growth | `security_reviewer` + `intern` | Security gate verifies move-not-delete and path containment; README states archives are kept until the user removes them |
| I7 | SQLite/open-file locks on Windows may block moving the DB | Reset could fail partway on real Windows | `backend_senior` | Verify close-before-move and fail-visible behavior in tests; record Windows check as unverified until run |
| I8 | `keep_keys` carry-over could leak key material | Security/privacy exposure | `security_reviewer` | Verify no key values appear in API responses, logs, or errors; test key retention only with dummy keys |
| I9 | Live Windows `.bat` launch, browser focus/render, and real-tree immutability are unverified here | Cannot claim native Windows/browser behavior | `coordinator` | List as unverified checks in the handoff; run on Windows before claiming them |
| I10 | Scope creep toward deleting/uninstalling game files or changing adoption features | Violates Sprint 4 out-of-scope and safety boundary | `scrum_master` / `client` | Reject mid-sprint additions; require a new sprint packet |

---

## 8. Scrum Master gate ruling

- **Plan gate:** passed; DoR satisfied.
- **Implementation gate:** candidate complete enough to review; not yet frozen or committed.
- **Tests/QA gate:** not passed; independent QA missing.
- **Review gates:** not passed; Head Developer, Security, and UX reports missing.
- **Release gate:** not passed; no clean artifact/hash.
- **Client gate:** not passed; no verdict.
- **Handoff:** blocked.

No code was edited by the Scrum Master. This file is the only Scrum Master deliverable for Sprint 4.
