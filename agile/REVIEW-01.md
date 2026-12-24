# Sprint 1 review — disposable-folder pilot

**Decision requested:** Is the build ready for Mathijs to test against a disposable RailWorks folder on Windows? This is not approval for use against the live game tree.

| Area | Evidence / status |
| --- | --- |
| GUI | Nine tabs wired and JavaScript syntax checked. Local HTTP route tested by Python suite. Chromium launch failed on this host because `libglib-2.0.so.0` is missing; visual rendering remains unverified. A DOM/API smoke test subsequently exercised all nine tabs, settings, nonmutating preview, an accented install, masked dummy key and confirmed uninstall. |
| Managed copy / verify / remove | Worked on synthetic folder, ZIP, and ZIP-compatible RWP/RDP. Hash tracking, existing-file skip, backup restoration, duplicate install, and keeping local modifications were exercised. |
| Readme / filenames | Tested nested ZIP-compatible packages and accented filenames; optional legacy encoding override. Text readmes are shown for review, not executed. Other layouts need an explicit mapping. |
| Route/scenario scanner | Existing C# tool remains separate. Saved state imports were exercised; exact file matches and ZIP-readable AP membership contribute to dependents; missing references are flagged. Coverage cannot exceed saved scans. |
| Library | Matching source and game contents tested; registered files are references only, not automatically claimed for deletion. |
| Updates | Local manifest and replacement-package checks tested. No remote registry, vendor auto-download, or EXE update reconciliation. |
| Keys and EXEs | Local key listing, masked UI, and vendor workflow implemented; Windows vendor process, clipboard, and original serial-file layout pending. No test used real credentials or executed a vendor installer. |

Verification: `python3 -m unittest discover -s tests -v` — 11 tests passed; `python3 -m compileall -q app.py tscmod` and `node --check web/app.js` passed.

Open Windows checks: native Browse dialog, genuine package dialects, vendor EXE lifecycle and registry, NAS lock behavior, long Windows paths. The shipped package must exclude inspection artifacts and all real game data, installers, and keys.
