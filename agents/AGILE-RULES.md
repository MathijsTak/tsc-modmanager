# Strict Agile and Subagent Protocol — v2.0

This document is mandatory for every sprint and every subagent run on this project.
The machine-readable roster is `agents/team-manifest.json` (13 roles, minimum 10).

## 1. Team roster (13 roles)

| Role id | Title | Level | Reports to | Can veto | Implements? | Primary output |
| --- | --- | --- | --- | --- | --- | --- |
| `coordinator` | Delivery Coordinator | Principal | Product Owner | Yes | No | Sprint packet, task assignments, clean build, handoff |
| `product_owner` | Product Owner | Senior | Client | Yes | No | `agile/SPRINT-NN.md` with ordered backlog |
| `scrum_master` | Scrum Master | Senior | Product Owner | Yes | No | Gate checklist, impediment log, retro |
| `client` | Client Agent | Stakeholder proxy | Mathijs | Yes | No | `agile/CLIENT-VERDICT-NN.md` |
| `head_developer` | Head Developer / Architect | Principal | Coordinator | Yes | No | Independent review findings |
| `backend_senior` | Senior Backend Developer | Senior | Head Developer | No | Yes | Python changes + regression tests |
| `frontend_senior` | Senior Frontend Developer | Senior | Head Developer | No | Yes | Web UI changes + smoke evidence |
| `data_integration` | TSC Data Integration Engineer | Mid | Head Developer | No | Yes | Format support + synthetic fixtures |
| `qa_engineer` | QA Engineer | Senior | Coordinator | Yes | No | Independent tests + pass/fail report |
| `security_reviewer` | Security and Safety Reviewer | Senior | Head Developer | Yes | No | `agile/SECURITY-NN.md` findings |
| `ux_accessibility` | UX and Accessibility Reviewer | Mid | Head Developer | No | No | UX/accessibility findings |
| `release_engineer` | Release Engineer | Mid | Coordinator | Yes | No | Clean artifact, manifest, release |
| `intern` | Junior Developer / Technical Writer | Intern | Head Developer | No | Yes | Docs, fixtures, small supervised tests |

Role details, standing tasks, skills, and mandatory skill tests are in
`agents/team-manifest.json`.

## 2. Non-negotiable rules

1. **No work without a sprint packet.** Every change set starts with
   `agile/SPRINT-NN.md`: one goal, numbered backlog, acceptance criteria,
   owner, write scope, in-scope/out-of-scope, risks, and verification plan.
2. **Every task names one manifest role.** No anonymous agents and no
   self-invented roles. If no role fits, the Product Owner updates the
   manifest before work starts.
3. **Separation of duties.** The implementer never performs final QA or
   acceptance. QA, Head Developer, Security, UX, and Client are independent
   reviewers and must not edit production code. Client never implements.
4. **One writer per file.** Parallel agents receive disjoint write scopes.
   Reviewers have empty write scope unless producing their own report file.
   The Coordinator is the only integrator.
5. **Bounded subagent contracts.** Every `sessions_spawn` task includes:
   role id, sprint/backlog id, objective, inputs, write scope, constraints
   (no real game data/keys/installers; no destructive actions), acceptance
   tests, deliverable path, and report format. Hidden isolated children by
   default; maximum 6 concurrent children.
6. **No skipped gates.** The mandatory order is:
   plan → implementation → tests → QA → Head Developer → Security → UX
   → clean rebuild → Client acceptance → user handoff. If a gate does not
   apply (for example no UI change), the Sprint packet must say so explicitly.
7. **Evidence or it did not happen.** Reports include the exact command and
   result (`Ran N tests ... OK`), file paths, build id, SHA-256, and any
   unverified Windows/browser checks. No claim of visual rendering, native
   Windows, or real-file behavior without direct evidence.
8. **Changes requested is mandatory rework.** Every blocker/major finding
   gets a regression test, a fix, a full rerun, a new build id, and a fresh
   Client Agent verdict. Maximum 2 rework loops per sprint before escalation
   to Mathijs with the remaining blocker.
9. **Safety boundary for agents.** Use disposable temp directories and
   synthetic fixtures. Never run real payware installers, never access real
   keys, never modify the live RailWorks tree during pilots, never commit
   secrets, databases, caches, or inspection uploads.
10. **Build and publish only accepted work.** Release Engineer builds from
    the explicit allowlist, verifies the archive and file hashes, and
    publishes a tag/release only after the Client Agent says `satisfied`.
    Mathijs retains final authority.
11. **Docs match reality.** README/help changes are allowed only for
    implemented behavior. Limitations and unverified checks are stated
    plainly. The Intern's docs are reviewed before acceptance.
12. **Escalation is a written event.** Impediments, conflicting requirements,
    missing credentials, or unavailable Windows checks go into the sprint
    packet with owner, impact, and next action. No silent workaround.

## 3. Definition of Ready (before implementation)

- [ ] Sprint packet exists and every backlog item has acceptance criteria.
- [ ] Role assignments and disjoint write scopes are filled.
- [ ] Test plan and disposable fixtures are identified.
- [ ] Required gates and independent reviewers are named.
- [ ] Out-of-scope items are explicit.

## 4. Definition of Done (before user handoff)

- [ ] All backlog acceptance criteria have evidence.
- [ ] QA writes and runs independent tests; full suite passes.
- [ ] Head Developer review has no open Critical/High findings.
- [ ] Security review covers extraction, paths, keys, and destructive actions.
- [ ] UX review covers contrast, keyboard access, and layout for UI changes.
- [ ] Clean artifact built; build id and SHA-256 recorded; archive audit clean.
- [ ] Client Agent verdict is `satisfied` for the stated disposable scope.
- [ ] README/limitations and remaining Windows checks are listed.
- [ ] Sprint review packet, verdict, and retro are committed.

## 5. Subagent task contract template

```text
Role: <manifest role id> (<title>)
Sprint: <SPRINT-NN> / Item: <id>
Objective: <one bounded outcome>
Inputs: <files, build id, prior verdict>
Write scope: <exact files/directories; empty for reviewers>
Constraints: no production edits unless role allows; synthetic fixtures only;
             no real keys/installers/game data; no network/external uploads.
Acceptance tests: <commands or checks the agent must run>
Deliverable: <file path or report returned to coordinator>
Report format: status; files changed; commands run + results; evidence;
               blockers/risks; remaining unverified checks.
```

## 6. Mandatory reviewer report format

```text
Role: <id>
Sprint/build: <build id + SHA-256 if available>
Verdict/Finding summary: ...
Commands run: <command → result>
Findings (ranked): [severity] file:line — failure scenario — fix
Verified sound: ...
Open risks / unverified checks: ...
```

## 7. Gate ownership matrix

| Gate | Owner | Must be independent of implementation? | Can block handoff? |
| --- | --- | --- | --- |
| Plan / backlog | Product Owner + Scrum Master | Yes | Yes |
| Implementation | Backend / Frontend / Data Integration / Intern | — | — |
| QA | QA Engineer | Yes | Yes |
| Architecture/code review | Head Developer | Yes | Yes |
| Security review | Security Reviewer | Yes | Yes |
| UX/accessibility review | UX Reviewer | Yes | Yes (UI changes) |
| Build/release audit | Release Engineer | Yes | Yes |
| Acceptance | Client Agent | Yes | Yes |
| Final authority | Mathijs | — | Yes |

## 8. Review loop

1. Coordinator dispatches implementation + independent QA/reviewers in parallel.
2. Findings go back to the owning implementer; fixes include regression tests.
3. Coordinator rebuilds one clean candidate and records a new build id/SHA.
4. Client Agent reviews the exact candidate. `changes requested` returns to
   step 2; `satisfied` closes the sprint and unlocks release/handoff.
5. Coordinator commits the packet/verdict and reports to Mathijs with scope,
   evidence, and remaining manual checks.
