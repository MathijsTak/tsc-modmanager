"""S8-04 scan cancellation and timeout contracts.

Synthetic scans only: `native_scanner.scan_routes` is monkeypatched, no game
data, no real RailWorks tree. Loopback HTTP for the job API.
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tscmod import server
from tscmod.store import Store


def _scan_record(route_id: str, asset: str) -> dict:
    return {
        "scan_key": f"0|{route_id.casefold()}|",
        "kind": 0,
        "route_id": route_id,
        "scenario_id": "",
        "scope_name": f"Route: {route_id}",
        "scanned_at": "2026-01-01T00:00:00",
        "files_inspected": 1,
        "references_found": 1,
        "assets": [{
            "asset_path": asset,
            "provider": "P",
            "product": "X",
            "is_missing": False,
            "ref_count": 1,
            "referenced_by": "fixture.xml",
        }],
    }


class ScanCancelTimeoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="tscmm-s8-cancel-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "SYNTHETIC_ROOT"
        (self.root / "Assets").mkdir(parents=True)
        self.store = Store(self.base / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.store.set_setting("railworks_root", str(self.root))
        self.httpd = server.serve(port=0, db_path=str(self.store.path))
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True,
        )
        self.thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.httpd.shutdown)

    # -- helpers ---------------------------------------------------------
    def request(self, method, path, payload=None, *, status=200, headers=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request_headers = {"Content-Type": "application/json", "X-TSC-Local": "1", **(headers or {})}
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        try:
            conn.request(method, path, data, request_headers)
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw.decode(errors="replace"))
            return json.loads(raw)
        finally:
            conn.close()

    def get_job(self, job_id):
        return self.request("GET", f"/api/scanner/jobs/{job_id}")["job"]

    def post_cancel(self, job_id, *, status=200, headers=None):
        return self.request("POST", f"/api/scanner/jobs/{job_id}/cancel", {}, status=status, headers=headers)

    def start(self):
        return self.request("POST", "/api/scanner/run", {})["job_id"]

    def wait_terminal(self, job_id, timeout=5.0):
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            job = self.get_job(job_id)
            if job["state"] != "running":
                return job
            time.sleep(0.01)
        self.fail("Scan job did not reach a terminal state")

    def scan_rows(self):
        return [
            (row["route_id"], [asset["asset_path"] for asset in self.store.scan_assets(row["id"])])
            for row in self.store.list_scans()
        ]

    def running_jobs(self):
        with self.httpd.jobs_lock:
            return [j["id"] for j in self.httpd.jobs.values() if j.get("state") == "running"]

    # -- tests -----------------------------------------------------------
    def test_job_exposes_deadline_and_cancel_field_and_keeps_done_contract(self):
        def fake(store, root, route_ids, *, include_scenarios=True, progress=None):
            progress(0, 1, "Route: Synthetic A")
            progress(1, 1, "Scanned route: Synthetic A")
            return {"partial": False, "routes": 1, "scenarios": 0}

        with patch.object(server.native_scanner, "scan_routes", fake):
            job_id = self.start()
            job = self.wait_terminal(job_id)

        self.assertEqual(server.SCAN_TIMEOUT_SECONDS, 1800)
        self.assertEqual(job["state"], "done")
        self.assertIsNone(job["error"])
        self.assertFalse(job["cancel_requested"])
        self.assertEqual(job["result"]["routes"], 1)
        self.assertEqual(job["progress"], {"current": 1, "total": 1, "label": "Scan complete"})
        self.assertGreater(job["deadline"] - time.time(), 1700)
        self.assertLessEqual(job["deadline"] - time.time(), 1800)
        self.assertEqual(self.running_jobs(), [])

        # Cancelling a terminal job is a no-op that returns the same snapshot.
        again = self.post_cancel(job_id)["job"]
        self.assertEqual(again["state"], "done")
        self.assertFalse(again["cancel_requested"])
        self.assertEqual(again["result"], job["result"])

        self.post_cancel("doesnotexist", status=404)

    def test_cancel_running_scan_keeps_completed_route_and_skips_interrupted_route(self):
        first_route_done = threading.Event()
        release = threading.Event()

        def fake(store, root, route_ids, *, include_scenarios=True, progress=None):
            progress(0, 2, "Route: Synthetic A")
            store.replace_route_scans("SYN-A", [_scan_record("SYN-A", "Assets/Synthetic/a.bin")])
            first_route_done.set()
            if not release.wait(5):
                raise RuntimeError("Synthetic scan was not released")
            progress(1, 2, "Route: Synthetic B")  # raises after the cancel request
            store.replace_route_scans("SYN-B", [_scan_record("SYN-B", "Assets/Synthetic/b.bin")])
            return {"partial": False, "routes": 2, "scenarios": 0}

        with patch.object(server.native_scanner, "scan_routes", fake):
            job_id = self.start()
            self.assertTrue(first_route_done.wait(5), "Synthetic scan did not commit its first route")
            running = self.get_job(job_id)
            self.assertEqual(running["state"], "running")
            self.assertFalse(running["cancel_requested"])
            self.assertEqual(self.scan_rows(), [("SYN-A", ["Assets/Synthetic/a.bin"])])

            # Local-only guard still applies to the cancel endpoint.
            self.post_cancel(job_id, headers={"X-TSC-Local": "0"}, status=403)
            self.assertFalse(self.get_job(job_id)["cancel_requested"])

            requested = self.post_cancel(job_id)["job"]
            self.assertEqual(requested["state"], "running")
            self.assertTrue(requested["cancel_requested"])
            self.assertEqual(self.scan_rows(), [("SYN-A", ["Assets/Synthetic/a.bin"])])

            release.set()
            job = self.wait_terminal(job_id)

        self.assertEqual(job["state"], "cancelled")
        self.assertEqual(job["error"], "Scan cancelled.")
        self.assertIsNone(job["result"])
        self.assertTrue(job["cancel_requested"])
        self.assertEqual(job["progress"], {"current": 0, "total": 0, "label": "Scan cancelled"})
        # The committed route snapshot survives; the interrupted route never commits.
        self.assertEqual(self.scan_rows(), [("SYN-A", ["Assets/Synthetic/a.bin"])])
        self.assertEqual(self.running_jobs(), [])

        # Repeated cancel on the terminal job is an idempotent no-op.
        again = self.post_cancel(job_id)["job"]
        self.assertEqual(again["state"], "cancelled")
        self.assertEqual(again["error"], "Scan cancelled.")
        self.assertIsNone(again["result"])

        # A terminal cancelled job never blocks the next scan.
        def quick(store, root, route_ids, *, include_scenarios=True, progress=None):
            return {"partial": False, "routes": 0, "scenarios": 0}

        with patch.object(server.native_scanner, "scan_routes", quick):
            next_job = self.wait_terminal(self.start())
        self.assertEqual(next_job["state"], "done")
        self.assertEqual(self.running_jobs(), [])

    def test_timeout_marks_job_timeout_and_skips_interrupted_route(self):
        def fake(store, root, route_ids, *, include_scenarios=True, progress=None):
            progress(0, 2, "Route: Synthetic A")
            store.replace_route_scans("SYN-A", [_scan_record("SYN-A", "Assets/Synthetic/a.bin")])
            give_up = time.time() + 5
            while time.time() < give_up:
                time.sleep(0.02)
                progress(1, 2, "Route: Synthetic B")  # raises once the deadline passes
            store.replace_route_scans("SYN-B", [_scan_record("SYN-B", "Assets/Synthetic/b.bin")])
            return {"partial": False, "routes": 2, "scenarios": 0}

        with patch.object(server, "SCAN_TIMEOUT_SECONDS", 0.2), \
                patch.object(server.native_scanner, "scan_routes", fake):
            started = time.time()
            job_id = self.start()
            job = self.wait_terminal(job_id, timeout=8)
            elapsed = time.time() - started

        self.assertEqual(job["state"], "timeout")
        self.assertEqual(job["error"], "Scan timed out.")
        self.assertIsNone(job["result"])
        self.assertFalse(job["cancel_requested"])
        self.assertEqual(job["progress"], {"current": 0, "total": 0, "label": "Scan timed out"})
        self.assertLess(job["deadline"] - started, 2)
        self.assertGreaterEqual(elapsed, 0.2)
        self.assertEqual(self.scan_rows(), [("SYN-A", ["Assets/Synthetic/a.bin"])])
        self.assertEqual(self.running_jobs(), [])

    def test_unexpected_scan_failure_keeps_error_contract(self):
        def fake(store, root, route_ids, *, include_scenarios=True, progress=None):
            progress(0, 1, "Route: Synthetic A")
            raise RuntimeError("synthetic scan failure")

        with patch.object(server.native_scanner, "scan_routes", fake), \
                contextlib.redirect_stderr(io.StringIO()):
            job_id = self.start()
            job = self.wait_terminal(job_id)

        self.assertEqual(job["state"], "error")
        self.assertEqual(job["error"], "synthetic scan failure")
        self.assertIsNone(job["result"])
        self.assertFalse(job["cancel_requested"])
        self.assertEqual(self.running_jobs(), [])

    def test_cancel_unknown_job_returns_404(self):
        payload = self.post_cancel("nope", status=404)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "Scan job not found")


if __name__ == "__main__":
    unittest.main()
