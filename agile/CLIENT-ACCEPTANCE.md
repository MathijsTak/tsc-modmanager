# Client Acceptance — Sprint NN

Template. The Client Agent fills this in after reviewing the sprint review
packet and, where possible, running the build. Copy it to
`agile/CLIENT-ACCEPTANCE-NN.md` and keep this file as the template.

**Sprint:** NN — <name>
**Review date:** YYYY-MM-DD
**Review packet:** `agile/REVIEW-NN.md`
**Commit reviewed:** `<sha>`
**Client Agent:** <name>

## How to fill this in

- Tick exactly one verdict. Any open **blocker** or **major** finding means
  `changes requested`.
- Every finding needs an ID, severity, the item it belongs to, and evidence
  (command output, screenshot, log line, or a reproducible step).
- Evidence reviewed means you actually looked at it — do not accept "tests
  pass" without the output.
- Minor/nit findings may be accepted as deferrals if they are listed in the
  verdict notes and scheduled by the PO/SM.
- Sign-off is the Client Agent's; Mathijs can override any verdict.

## Verdict

- [ ] **Satisfied** — sprint accepted; release tag may be cut.
- [ ] **Changes requested** — findings below must be reworked and resubmitted.

**Conditions / deferrals accepted:** <none, or list finding IDs with target
sprint>

## Item-by-item acceptance

| Item | Owner | AC met? | Evidence checked | Notes |
|---|---|---|---|---|
| S1-NN | | yes / no / partial | | |
| S1-NN | | yes / no / partial | | |

## Evidence reviewed

| Evidence | Location / reference | Checked |
|---|---|---|
| Test run (`python -m pytest -q`) | output pasted in review packet, line count, pass/fail | yes / no |
| Demo run on fresh data directory | steps and result, screenshots | yes / no |
| Install → verify → uninstall | folder / `.zip` / `.rwp` results | yes / no |
| Hard file names (unicode, spaces, brackets, legacy zip) | fixture results | yes / no |
| Scanner state import, routes, missing assets | screenshot / API output | yes / no |
| Key import and mod association | screenshot, key masked in list | yes / no |
| Library adoption and provider lookup | scan output | yes / no |
| Update check and apply | manifest result, backup present | yes / no |
| README accuracy | read against running app | yes / no |
| Windows-only checks (file locks, NAS retry) | run by <who> on <date> | yes / no / not done |

## Findings

| ID | Severity | Item | Finding | Evidence | Disposition |
|---|---|---|---|---|---|
| F1 | blocker / major / minor / nit | S1-NN | | | fix now / next sprint / accept |

Severity guide:

- **Blocker** — data loss or corruption, unsafe delete/overwrite, the app
  cannot start or the sprint demo fails on a core path.
- **Major** — a client requirement missing or incorrect in a normal use path;
  no acceptable workaround.
- **Minor** — wrong behavior in an edge case or degraded usability, workaround
  exists.
- **Nit** — cosmetic or wording.

## Requirements check (Mathijs's brief)

| Requirement | Demonstrated? | Evidence / finding |
|---|---|---|
| Install `.zip`, `.rwp`/`.rdp`, `.exe`, plain folder | | |
| Track every installed file; locate, verify, uninstall, update | | |
| Key file import and association with mods | | |
| Route/scenario dependency graph; flag missing files/assets | | |
| Unicode, accents, spaces, brackets, legacy zip encodings | | |
| Integrate `TscRouteScanner` `state.json` | | |
| Integrate payware/freeware library folders from `installer.py` | | |
| Safe copy with retries for locked files; backup/restore on overwrite | | |

## Client Agent statement

> I reviewed the items and evidence above against the sprint goal and the
> client requirements. My verdict is **<satisfied / changes requested>**.

**Signature:** ____________________  **Date:** __________
**Mathijs override (optional):** ____________________  **Date:** __________

## Next steps

- **If satisfied:** PO/SM closes the sprint, Head Developer tags the release,
  deferred findings are scheduled, retro notes are filed.
- **If changes requested:** PO/SM reopens the listed items, owners respond with
  a fix or a dated plan within one checkpoint (48 h for blocker/major), and a
  new acceptance form is issued after rework.
