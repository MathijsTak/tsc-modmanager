"""Regression coverage for the Manager's tracked-only publishing boundary."""
from __future__ import annotations

import io
import json
import os
import urllib.parse
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from test_hub_client import LocalApiCase, TOKEN, make_zip, sha
from tscmod import server


class TrackedOnlyPublishingTests(LocalApiCase):
    legacy = "/api/hub/upload"
    preview = "/api/hub/upload/tracked/preview"
    confirm = "/api/hub/upload/tracked"

    def test_legacy_path_refused_without_loading_body_opening_path_or_contacting_hub(self):
        source = make_zip(self.temp / "PRIVATE_EXTERNAL_PACKAGE.zip", {"Assets/QA/raw.bin": b"raw"})
        self.configure_hub()
        body = {"path": str(source), "confirm_rights": True, "token": TOKEN}
        route = self.legacy + "?" + urllib.parse.urlencode({"path": str(source), "token": TOKEN})
        before = self.store.recent_activity(100)
        output = io.StringIO()
        with (patch.dict(os.environ, {"TSCMM_VERBOSE": "1"}),
              patch.object(server.Handler, "_read_json", side_effect=AssertionError("legacy body was read")) as parse,
              patch.object(server, "_hub_upload", side_effect=AssertionError("legacy upload was dispatched")) as upload,
              redirect_stderr(output), redirect_stdout(output)):
            result = self.request("POST", route, body, status=400)
            parse.assert_not_called()
            upload.assert_not_called()
        self.assertIs(result["ok"], False)
        self.assertIn("Installed Mods", result["error"])
        self.assertIn("Upload to Hub", result["error"])
        for forbidden in (str(source), source.name, TOKEN):
            self.assertNotIn(forbidden, json.dumps(result) + output.getvalue())
        self.assertIn('"POST /api/hub/upload" 400', output.getvalue())
        self.assertEqual(self.store.recent_activity(100), before)
        self.assertEqual(self.stub.requests, [])

    def test_retired_route_preserves_local_request_guard(self):
        self.configure_hub()
        for headers in ({"X-TSC-Local": "0"}, {"Host": "synthetic.invalid"},
                        {"Origin": "https://synthetic.invalid"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                result = self.request("POST", self.legacy, {"path": "synthetic.zip"}, status=403, headers=headers)
                self.assertEqual(result, {"ok": False, "error": "Use the local app to access the API."})
        self.assertEqual(self.stub.requests, [])

    def test_only_a_review_and_explicit_consent_publish_exact_manifest(self):
        self.configure_hub()
        members = {"Assets/QA/Tracked/a.bin": b"first", "Assets/QA/Tracked/b.bin": b"second"}
        private = make_zip(self.temp / "PRIVATE_EXTERNAL_PACKAGE.zip", members)
        plan = self.request("POST", "/api/install/preview", {"source": str(private)})["plan"]
        installed = self.request("POST", "/api/install/commit", {"token": plan["token"]})["result"]
        mod_id = installed["mod_id"]
        retired = "Assets/QA/Tracked/retired.bin"
        (self.game / retired).write_bytes(b"retired")
        self.store.add_mod_file(mod_id, retired, sha(b"retired"), len(b"retired"), "removed")
        (self.game / "Assets/QA/Tracked/neighbor.bin").write_bytes(b"private neighbor")
        make_zip(private, {"Assets/QA/External/decoy.bin": b"private archive"})
        prior = {path: path.read_bytes() for path in self.game.rglob("*") if path.is_file()}

        result = self.request("POST", self.preview, {"mod_id": mod_id, "path": str(private)}, status=400)
        self.assertNotIn(str(private), json.dumps(result))
        review = self.request("POST", self.preview, {"mod_id": mod_id})["review"]
        self.assertCountEqual(review["files"], members)
        self.assertEqual(review["file_count"], len(members))
        self.assertEqual(review["total_bytes"], sum(map(len, members.values())))
        body = {"review_id": review["review_id"]}
        self.request("POST", self.confirm, body, status=400)
        self.request("POST", self.confirm, {**body, "confirm_rights": "true"}, status=400)
        result = self.request("POST", self.confirm, {**body, "confirm_rights": True, "path": str(private)}, status=400)
        self.assertNotIn(str(private), json.dumps(result))
        self.assertEqual(self.stub.requests, [])

        with patch.object(server, "_hub_upload", wraps=server._hub_upload) as upload:
            result = self.request("POST", self.confirm, {**body, "confirm_rights": True})
        upload.assert_called_once()
        staged = upload.call_args.args[1]["path"]
        self.assertFalse(staged.parent.exists())
        self.assertNotEqual(staged, private)
        self.assertEqual(self.stub.request_paths("POST"), ["/api/mods"])
        hub_id = result["mod"]["id"]
        self.assertEqual(self.stub.request_paths("PUT"), [f"/api/mods/{hub_id}/package"])
        payload = self.stub.uploaded[hub_id]
        metadata = self.stub.created_meta[0]
        self.assertEqual(metadata["sha256"], sha(payload))
        self.assertEqual(metadata["size"], len(payload))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertCountEqual(archive.namelist(), members)
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, members)
        self.assertEqual({path: path.read_bytes() for path in self.game.rglob("*") if path.is_file()}, prior)
        events = [event for event in self.store.recent_activity(100) if event["action"] == "hub.upload"]
        self.assertEqual(len(events), 1)
        activity = json.dumps(events)
        self.assertNotIn(metadata["filename"], activity)
        self.assertNotIn(str(private), activity)
        self.assertNotIn(TOKEN, activity)
        self.request("POST", self.confirm, {**body, "confirm_rights": True}, status=409)
        self.assertEqual(self.stub.request_paths("POST"), ["/api/mods"])
