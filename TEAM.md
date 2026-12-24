# Team Charter — v2.0 (strict agile and subagent rules)

**Authoritative rules:** [`agents/AGILE-RULES.md`](agents/AGILE-RULES.md)
**Machine-readable roster:** [`agents/team-manifest.json`](agents/team-manifest.json)
**Validator:** `python3 agents/validate_team.py`

The team has **13 roles** (minimum 10): Delivery Coordinator, Product Owner,
Scrum Master, Client Agent, Head Developer / Architect, Senior Backend
Developer, Senior Frontend Developer, TSC Data Integration Engineer, QA
Engineer, Security and Safety Reviewer, UX and Accessibility Reviewer,
Release Engineer, and Junior Developer / Technical Writer (Intern).

Every role has its own standing tasks, required skills, write scope, and
mandatory skill tests in the manifest. Key rules:

1. No work without `agile/SPRINT-NN.md` with goal, ordered backlog,
   acceptance criteria, owner, write scope, and out-of-scope items.
2. Implementers never approve their own work. QA, Head Developer, Security,
   UX, and Client Agent are independent reviewers and do not edit production
   code.
3. One writer per file; parallel subagents receive disjoint write scopes.
   The Delivery Coordinator is the only integrator.
4. Mandatory gate order: plan → implementation → tests → QA → Head Developer
   → Security → UX → clean rebuild → Client acceptance → Mathijs handoff.
5. Every report needs exact commands, test counts, file paths, build id and
   SHA-256 where applicable. Unverified Windows/browser checks are listed,
   never claimed as passed.
6. Every blocker/major finding gets a regression test, a fix, a full rerun,
   a new build id, and a fresh Client Agent verdict. Max two rework loops
   before escalating to Mathijs.
7. All agents use disposable temp folders and synthetic fixtures; no real
   payware installers, keys, live RailWorks files, or personal data.
8. Publish a tag/release only after the Client Agent says `satisfied`.
   Mathijs retains final authority.

Client Agent sign-off uses `agile/CLIENT-VERDICT-NN.md`. The verdict is
either `satisfied` or `changes requested` with evidence and remaining manual
checks. See `agents/AGILE-RULES.md` for the subagent contract template,
reviewer report format, Definition of Ready, Definition of Done, and gate
ownership matrix.
