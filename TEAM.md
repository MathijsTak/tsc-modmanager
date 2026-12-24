# Team Charter — TSC Mod Manager

Working document for the virtual team building the Train Simulator Classic mod
manager in this repository. Keep it short; change it only by agreement at a
sprint review.

## Product in one line

A local, Windows-first GUI mod manager for Train Simulator Classic: install
`.zip` / `.rwp` / `.rdp` / `.exe` / plain folders, track every installed file,
verify, uninstall, update, store payware keys, and show which routes and
scenarios depend on which files — integrating with Mathijs's existing
`TscRouteScanner` state and payware/freeware library folders.

## Roles

| Role | Owns | Does not |
|---|---|---|
| **Client Agent** | Mathijs's requirements in team discussions; independent acceptance of each sprint; the verdict in `agile/CLIENT-ACCEPTANCE.md` | Implement, merge, or set internal estimates |
| **Product Owner / Scrum Master** | Backlog and priorities, acceptance criteria, sprint plans, review packets, blockers, retro notes, decision log | Write or merge code |
| **Head Developer** | Architecture, `app.py`, HTTP API in `tscmod/server.py`, integration of the GUI (`web/app.js`, `web/style.css`), final code review, merge and release decision | Accept its own work; waive DoD alone |
| **Senior Developer** | Backend correctness: `installer`, `containers`, `naming`, `scanner`, `keys`, `library`, `updates`, `store`; hard cases and bug fixes | Merge without review |
| **Intern** | Tests, fixtures, README and user guide, small well-scoped fixes | Merge anything alone, or own a release-critical fix without review |
| **QA Engineer** | Test plan, independent verification, defect reproduction and severity, DoD gate, evidence quality | Fix the defects it finds in the same sprint |

One agent may hold several roles. Rules: nobody reviews or accepts their own
code, and QA never verifies a change they wrote.

## Decision rights

| Decision | Decides | Consulted |
|---|---|---|
| Requirement changes and final acceptance | Client Agent (Mathijs may override) | PO/SM |
| Sprint scope, order, priority | PO/SM within signed requirements | Client Agent, Head Dev |
| Technical design, file layout, dependencies | Head Dev | Senior Dev |
| API contract changes | Head Dev | PO/SM; Client Agent if user-visible behavior changes |
| Merge | Head Dev after a review from Senior Dev or QA | Author |
| Defect severity | QA | PO/SM |
| DoD waiver | PO/SM **and** Client Agent, recorded in the acceptance document | Head Dev, QA |
| Release tag / version | Head Dev with QA's sign-off | PO/SM |

## Definition of Done

Applies to every backlog item unless a waiver is recorded.

- [ ] Acceptance criteria met, and demonstrated — not inferred from code.
- [ ] Change reviewed by someone other than the author.
- [ ] Automated tests added or updated and passing (`python -m pytest -q`), or a
      written reason why the item is not testable this sprint.
- [ ] User path exercised in the running GUI on a fresh data directory, not
      only through the API.
- [ ] Failures are visible and actionable: clear UI message, entry in activity
      log, no silent partial install or delete.
- [ ] Destructive paths confirmed and reversible: backups/trash behave as
      specified; untracked files are never removed.
- [ ] No secrets (license keys) printed to logs or included in default export.
- [ ] Existing install → verify → uninstall and scanner import flows still pass.
- [ ] README / user-facing docs updated when behavior or setup changes.
- [ ] QA evidence attached to the review packet.
- [ ] Client Agent verdict: **satisfied**.

## Sprint cadence

- One-week sprints; Sprint 1 runs Thu 24 – Wed 30 Dec 2026, then Mon–Fri.
- **Day 1:** planning — PO/SM publishes `agile/SPRINT-NN.md`; owners confirm
  items are ready (AC written, fixture available, dependencies known).
- **Daily:** one async checkpoint (done / next / blocked). PO/SM updates the
  plan and clears blockers.
- **Feature freeze:** noon UTC on the day before review. After that, only
  blocker/major fixes land; Head Dev gates them.
- **Final day:** review packet published 10:00 UTC, review/demo 12:00 UTC,
  Client Agent verdict by 16:00 UTC, retro notes afterwards.
- **Mid-sprint change:** only a blocker from the Client Agent enters the
  sprint; everything else goes to the backlog.
- **Changes requested:** blocker/major items are reworked and resubmitted
  within 48 h or carried into the next sprint with the Client Agent informed.
  Minor items go to the next sprint. A sprint closes when the verdict is
  `satisfied`, or when the Client Agent explicitly accepts listed deferrals.

## Escalation path

1. Any team member → **Head Developer** for technical blockers, or
   **PO/SM** for scope, priority, and requirements questions.
2. Unresolved after one checkpoint, or no workable path: PO/SM →
   **Client Agent**.
3. Requirement conflict or acceptance dispute: Client Agent decides and the
   rationale is written into the acceptance document.
4. Blocker (P0) affecting the sprint goal: raise to Client Agent
   immediately; do not wait for the checkpoint.
5. Client Agent → **Mathijs** for anything that changes agreed requirements,
   cost, or risk.

Do not bypass the PO/SM on scope, and do not bypass the Head Developer on
technical decisions. Every escalation and decision gets one line in the
sprint document.

## Client sign-off each sprint

1. PO/SM publishes the review packet: sprint goal vs. outcome, each item with
   its acceptance status and evidence (commit SHA, test output, manual
   checklist, screenshots), open defects by severity, and anything deferred.
2. The Client Agent reviews the evidence and, where possible, runs the build
   against a fresh data directory on Windows.
3. The Client Agent fills in `agile/CLIENT-ACCEPTANCE.md` with one verdict:
   `satisfied` or `changes requested`, plus findings and evidence references.
   Any open blocker or major defect means `changes requested`.
4. `satisfied` closes the sprint and allows the release tag. `changes
   requested` sends the listed findings back to the PO/SM for scheduling and
   the acceptance form is re-issued after rework.
5. Mathijs retains final authority over requirements and release.

## Working agreements

- Acceptance criteria are written before work starts; if they are wrong, say
  so in the thread, don't guess silently.
- Bug fixes include a regression test. Changes to shared files are announced.
- Don't rewrite a teammate's module without a note in the sprint document.
- Report real status: "done" means DoD, "verified" means someone other than
  the author ran it.
- Decisions, assumptions, and client feedback go in the sprint document or
  daily note — chat is not storage.
