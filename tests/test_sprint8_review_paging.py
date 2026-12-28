"""Sprint 8 SECURITY-12 finding 2: full destination and bounded review paging."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from test_hub_client import LocalApiCase, TOKEN, make_zip
from tscmod import server


class ReviewPagingTests(LocalApiCase):
    preview = "/api/hub/upload/tracked/preview"
    confirm = "/api/hub/upload/tracked"
    files = "/api/hub/upload/tracked/files"

    def make_tracked(self, members):
        source = make_zip(self.temp / "synthetic-review.zip", members)
        plan = self.request("POST", "/api/install/preview", {"source": str(source)})["plan"]
        return self.request("POST", "/api/install/commit", {"token": plan["token"]})["result"]["mod_id"]

    def review(self, mod_id):
        return self.request("POST", self.preview, {"mod_id": mod_id})["review"]

    def page(self, review_id, offset, *, status=200, extra=None):
        body = {"review_id": review_id, "offset": offset}
        if extra is not None:
            body.update(extra)
        return self.request("POST", self.files, body, status=status)

    def test_preview_destination_is_full_normalized_url_and_keeps_fields(self):
        self.configure_hub()
        mod_id = self.make_tracked({"Assets/QA/Destination/a.bin": b"a"})
        for suffix, expected in (("", self.stub.base_url),
                                 ("/deployment/hub/", self.stub.base_url + "/deployment/hub")):
            with self.subTest(suffix=suffix):
                self.store.set_setting("hub_url", self.stub.base_url + suffix)
                review = self.review(mod_id)
                self.assertEqual(set(review), {
                    "id", "name", "version", "provider", "product", "category",
                    "file_count", "total_bytes", "files", "files_truncated",
                    "destination", "review_id",
                })
                self.assertEqual(review["destination"], expected)
                self.assertNotIn(TOKEN, json.dumps(review))
                self.assertNotIn("?", review["destination"])
                self.assertNotIn("#", review["destination"])

    def test_201_file_review_pages_cover_remainder_and_upload_consumes_review(self):
        self.configure_hub()
        members = {f"Assets/QA/Page/{index:03d}.bin": f"body-{index}".encode()
                   for index in range(201)}
        mod_id = self.make_tracked(members)
        review = self.review(mod_id)
        ordered = sorted(members)
        self.assertEqual(review["file_count"], 201)
        self.assertEqual(len(review["files"]), 200)
        self.assertTrue(review["files_truncated"])
        self.assertEqual(review["files"], ordered[:200])

        first = self.page(review["review_id"], 0)
        self.assertEqual(set(first), {"ok", "review_id", "files", "offset", "next_offset", "file_count"})
        self.assertIs(first["ok"], True)
        self.assertEqual(first["review_id"], review["review_id"])
        self.assertEqual(first["files"], ordered[:200])
        self.assertEqual(first["offset"], 0)
        self.assertEqual(first["next_offset"], 200)
        self.assertEqual(first["file_count"], 201)

        second = self.page(review["review_id"], first["next_offset"])
        self.assertEqual(second["files"], ordered[200:])
        self.assertEqual(second["offset"], 200)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(second["file_count"], 201)
        self.assertEqual(first["files"] + second["files"], ordered)
        self.page(review["review_id"], 201, status=409)
        self.assertEqual(self.stub.requests, [])

        self.request("POST", self.confirm, {"review_id": review["review_id"], "confirm_rights": True})
        self.page(review["review_id"], 0, status=409)

    def test_changed_file_and_expired_review_refuse_every_page(self):
        self.configure_hub()
        members = {f"Assets/QA/Changed/{index:03d}.bin": f"body-{index}".encode()
                   for index in range(201)}
        mod_id = self.make_tracked(members)
        review = self.review(mod_id)
        changed = sorted(members)[150]
        original = (self.game / changed).read_bytes()
        (self.game / changed).write_bytes(b"changed after review")

        for offset in (0, 200):
            with self.subTest(offset=offset):
                error = self.page(review["review_id"], offset, status=409)
                self.assertIn("review again", error["error"])
                self.assertNotIn(changed, json.dumps(error))
        self.assertEqual(self.stub.requests, [])

        (self.game / changed).write_bytes(original)
        restored = self.review(mod_id)
        self.page(restored["review_id"], 0, status=200)
        with patch.object(server, "TRACKED_REVIEW_TTL_SECONDS", 0):
            expired = self.review(mod_id)
        error = self.page(expired["review_id"], 0, status=409)
        self.assertIn("expired", error["error"])
        self.assertIn("review the mod again", error["error"].lower())

    def test_invalid_requests_rejected_without_listing_files(self):
        self.configure_hub()
        mod_id = self.make_tracked({"Assets/QA/Invalid/a.bin": b"a"})
        review = self.review(mod_id)
        for offset in (-1, "0", True, 1.5, 25001, None):
            with self.subTest(offset=offset):
                error = self.page(review["review_id"], offset, status=400)
                self.assertIn("Review", error["error"])
                self.assertNotIn("files", error)
        self.request("POST", self.files, {"review_id": review["review_id"]}, status=400)
        self.request("POST", self.files, {"review_id": "0" * 32, "offset": 0}, status=409)
        self.request("POST", self.files, {"review_id": "short", "offset": 0}, status=400)
        self.request("POST", self.files, {
            "review_id": review["review_id"], "offset": 0, "path": "private.bin",
        }, status=400)
        self.assertEqual(self.stub.requests, [])

    def test_changed_hub_settings_invalidate_paging(self):
        self.configure_hub()
        mod_id = self.make_tracked({"Assets/QA/Settings/a.bin": b"a"})
        review = self.review(mod_id)
        self.store.set_setting("hub_url", self.stub.base_url + "/different")
        error = self.page(review["review_id"], 0, status=409)
        self.assertIn("Review", error["error"])
        self.assertEqual(self.stub.requests, [])


if __name__ == "__main__":
    unittest.main()
