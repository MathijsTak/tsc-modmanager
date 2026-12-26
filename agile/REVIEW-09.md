# Review 09 — Sprint 7 Head Developer gate

## Verdict

**Changes requested.** The S7-02 rework passes integration review. The focused tracked-publish, reservation and compatibility checks also pass, but a simulated Hub process interruption leaves partial upload bytes indefinitely on the persistent dataset (Major, S7-06). The current tag workflow also does not itself attach the ZIP to a GitHub Release; there is no evidence of a completed matched public pair (S7-05 release blocker). No approval to build a final release, tag, or publish is implied.

## Findings

1. **Major — interrupted upload bytes survive restart and expiry** (S7-06). `hub/server.py:510–558` cleans `.part` files only in the request handler's `finally`; an unclean shutdown cannot run it. `hub/store.py:182–208,372–395,567–577` creates files under persistent `packages/.tmp`, but startup and periodic expiry only reconcile database reservations. **Observed:** seed four synthetic partial bytes using `HubStore.new_upload_temp()` inside a disposable dataset, backdate the reserved row to 25 hours and the part's mtime, and reopen the store. The reserved record disappears and a second sweep returns `0`, but all four bytes remain. This models orphan state without terminating a process or touching a live target. Repeated interruptions can consume NAS dataset capacity even with no ready entry. **Fix:** reconcile abandoned store-owned regular `.part` files, preferably at startup before accepting connections on the documented dedicated single-instance volume; if adding runtime reclamation, track active temp paths under the upload lock and age only inactive files. Never follow links or touch ready packages or arbitrary files. Add a regression for reopen with a seeded orphan and a verified ready package and retain the active-stream test. Rerun QA and independent review.
2. **Release blocker — `push v0.7.0` alone is not a matched public release** (S7-05). `.github/workflows/hub-image.yml:202–251` stages and verifies the ZIP and tested image together, then logs a digest after pushing the image; it never attaches `TSC-ModManager-0.7.0.zip` to a GitHub Release. This is visible statically: the artifact is uploaded to Actions at `:202–207`, and the tag job's only external write is the image push at `:245–251`. **Fix/gate:** use an explicit authorized release step or documented manual procedure: stage the exact CI ZIP on a draft Release for the tested tag, match revision/build ID/hash to the CI metadata, push/verify the exact image and record its registry digest, then make the GitHub Release public only after both counterparts are ready. Do not equate the Actions artifact with the public asset; anonymously verify both before handoff. QA observed the same gap. No tag/push/login was attempted here.

## Integration and regression review

- **S7-02, single-use queue:** The operation lock serializes commit/discard (`tscmod/server.py:985–1009,1698`). Commit pops the preview before dispatch and discards staging even on a failed dispatch (`:1097–1134`); the target must equal the preview-bound update ID. Only an absent token before dispatch produces structured `404/install_plan_unavailable`; a downstream `FileNotFoundError` returns a plain 404. This proves no dispatch for *that request*, not that a different request using the token never ran. The UI consumes its local confirmation synchronously and never automatically retries; exact status/code enables explicit fresh Retry/Skip, while generic 404, lost response or partial result halt the queue (`web/app.js:16–27,1039–1089`). Generation/form binding, old-token discard, and per-item option/key clearing are separate safeguards (`:842–869,899–923,961–1024`). Independent QA verified actual game and SQLite bytes unchanged on preflight refusal, and exercised the converse after real writes.
- **S7-06, tracked publishing:** Review constructs the configured client locally and returns a bounded path list/count, size, and destination; it does not reserve or upload (`tscmod/server.py:614–621,1155–1180`). Explicit redistribution permission and a separate upload action consume a 5-minute/32-entry review bound to the mod, settings, metadata, and local fingerprint (`:33–36,1182–1228`; `web/app.js:398–471`). Changed settings invalidate prior reviews (`tscmod/server.py:1626–1657`). The manifest enumerates recorded active files only, rejects missing integrity data, path aliases/duplicates and original package references, and checks pinned components (`tscmod/tracked_package.py:89–169,172–209,292–368,394–446`). The staged ZIP is capped, private, and checks size/hash on the very bytes sent into the ZIP before yielding; signatures and manifest are rechecked and the temp context is unwound on transfer errors (`:475–562`). Synthetic end-to-end QA verified the ready ZIP bytes, no untracked/inactive neighbors, no publish requests on refusal, one publish on replay, no change to the tracked game tree and no local staging leak.
- **Hub compatibility and expiry:** Raw upload remains distinct (`web/app.js:761–802`; `tscmod/server.py:368–450,1505–1506`) and uses the same checked reservation/PUT flow. Store sweep targets only stale unlinked reserved rows; in-flight uploads are pinned, ready bytes are untouched, slug tombstones prevent rebinding a historical dependency to unrelated bytes, and fresh same-checksum retry still reuses its reservation (`hub/store.py:347–395,464–484,549–565`). A normal disconnect/idle timeout removes its part and never marks the entry ready; abrupt restart is the gap above. Existing dependency install behaviors and Hub's standalone GET-only browse UI passed, including intentional visibility of incomplete entries only when requested in the standalone UI.
- **S7-01/03/04/05 and scope:** Manager/Hub/packager versions and Compose pin align at `0.7.0`; Dockerfile example uses `local-test`. CI uses one exported revision, an explicit image source allowlist, a disposable-volume smoke script, and transfers the exact tested image to the tag job (`.github/workflows/hub-image.yml:24–75,99–186,195–237`). This is static review, not execution. Real synthetic RAR extraction is inherited from QA, not re-run here. This reviewer ran DOM/API checks of explicit/local diagnostics download, prior workflows and read-only Hub browse. No vendor installer, real game data, live host, private files or credentials used. The only file written was `agile/REVIEW-09.md`.

## Verification and QA evidence

- `timeout 120s env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests python3 -m unittest -v test_hub_reservations_s7 test_tracked_package_s7 test_sprint7_qa.Sprint7QA.test_tracked_zip_inspection_and_install_untouched test_sprint7_qa.Sprint7QA.test_review_withheld_consent_or_abandonment_has_no_hub_contacts test_sprint7_qa.Sprint7QA.test_destination_changed_after_review_blocks_both_hubs test_sprint7_qa.Sprint7QA.test_missing_or_modified_file_after_review_blocks_initial_reservation test_sprint7_qa.Sprint7QA.test_concurrent_replay_can_only_reserve_and_publish_once test_sprint7_qa.Sprint7QA.test_interrupted_transfer_keeps_existing_package_and_requires_new_review test_support_s7.SupportHTTPTests.test_discarded_and_evicted_previews_signal_no_commit_dispatch test_support_s7.SupportHTTPTests.test_404_after_commit_dispatch_does_not_signal_no_write test_support_s7.SupportHTTPTests.test_duplicate_commit_is_serialized_and_preview_limit_discards_oldest` — **39 collected, 38 passed, 1 native Windows junction skip**, 23.566 s.
- `timeout 60s env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests python3 -m unittest -v test_hub_client.HubProxyTests.test_upload_validates_and_forwards_metadata test_hub_client.HubProxyTests.test_upload_rejections test_hub_client.HubInstallTests test_hub_client.VersionTests` — **9 passed**, 12.793 s.
- `timeout 90s env PYTHONDONTWRITEBYTECODE=1 NODE_PATH=/app/node_modules node tests/gui-smoke.cjs` — **PASS**, 11 manager tabs, queue/credentials, diagnostics, distinct raw/tracked publishing and primary regressions. `timeout 90s env PYTHONDONTWRITEBYTECODE=1 NODE_PATH=/app/node_modules node tests/gui-smoke-hub.cjs` — **PASS**, 16 UI requests, 7 seeded mods, standalone Hub UI emitted GET only. Neither is a native picker or browser rendering test.
- `node --check web/app.js && node --check hub/static/app.js && git diff --check HEAD` — **PASS**. `PYTHONDONTWRITEBYTECODE=1 python3 tools/make_release.py --check` — **PASS**, `0.7.0`, 108/108 required, 110 included, none missing (this report adds one to QA's earlier count; no archive built).
- [QA-07-RECHECK.md](QA-07-RECHECK.md#verification) is the official full rerun: **464 collected, 463 passed, 1 native Windows skip**, full 7-Zip 26.00 in QA, both DOM/API smokes, and independent production-limit eviction/discard, no-write vs. post-write 404, and conservative handling of missing/uncertain responses. Do not treat the earlier count as verification after any fix prompted by this review.
- Orphan-state probe (exit `0` means the finding reproduced; run via stdin, no test file written):

```sh
env PYTHONDONTWRITEBYTECODE=1 python3 - <<'PY'
from contextlib import closing
from datetime import timedelta
import hashlib, os, sqlite3, tempfile
from hub.store import HubStore, _utc_timestamp
with tempfile.TemporaryDirectory(prefix='tsc-s7-review-') as home:
    first = HubStore(home)
    payload = b'synthetic-only'
    record = first.create_mod({'filename': 'sample.zip', 'size': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()})
    fd, part = first.new_upload_temp()
    with os.fdopen(fd, 'wb') as out:
        out.write(payload[:4])
    old = _utc_timestamp(-timedelta(hours=25))
    os.utime(part, (0, 0))
    with closing(sqlite3.connect(first.db_path)) as conn, conn:
        conn.execute('UPDATE mods SET updated_at=? WHERE id=?', (old, record['id']))
    first.close()
    second = HubStore(home)
    assert second.get_mod(record['id']) is None
    assert second.expire_stale_reservations() == 0
    assert os.path.isfile(part) and os.path.getsize(part) == 4
    print('Reproduced: orphan upload .part (4 synthetic bytes) survives startup and reservation sweep after its reservation expires.')
    second.close()
PY
```

## Remaining release checks

- **CI/release:** Docker and actionlint are unavailable here. Run the candidate CI and record exact accepted commit, ZIP CRC/allowlist/build ID/SHA-256, `docker compose config`, image build/allowlist and digest, non-root startup/auth/health and synthetic persistence across restart. After fresh client acceptance and authorization, verify the exact version is anonymously pullable by digest and the public GitHub ZIP downloads with the recorded hash. Do not claim runtime health or release completeness without those receipts.
- **Windows/UX:** Native Windows junction/reparse and private staging ACL behavior, native picker/multi-select and Windows 7-Zip are unverified. Native browser rendering, keyboard and assistive-technology checks are not equivalent to DOM smoke. The independent Security and UX gates remain separate.
- **NAS:** No live TrueNAS/HexOS deploy, dataset ACL or reboot/persistence check was performed. Validate on a dedicated disposable dataset only when separately authorized; keep backup/restore and TLS out of Sprint 7 scope.
