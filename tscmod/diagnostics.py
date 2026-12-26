"""In-memory, allowlisted manager diagnostics; never mirrors activity or logs."""
from __future__ import annotations

import json
import threading
from collections import deque
from datetime import datetime, timezone
from enum import Enum

MAX_EVENTS = 200
MAX_BYTES = 64 * 1024


class Event(Enum):
    PREVIEW = "preview"
    COMMIT = "commit"
    DISCARD = "discard"
    QUEUE_SKIP = "queue_skip"
    QUEUE_CANCEL = "queue_cancel"


class Outcome(Enum):
    OK = "ok"
    FAILED = "failed"
    PARTIAL = "partial"


class Reason(Enum):
    NONE = "none"
    INVALID_REQUEST = "invalid_request"
    SOURCE_MISSING = "source_missing"
    PREVIEW_FAILED = "preview_failed"
    RAR_TOOL_MISSING = "rar_tool_missing"
    ARCHIVE_PASSWORD_REQUIRED = "archive_password_required"
    ARCHIVE_PASSWORD_INVALID = "archive_password_invalid"
    ARCHIVE_TIMEOUT = "archive_timeout"
    ARCHIVE_INVALID = "archive_invalid"
    ARCHIVE_UNSAFE = "archive_unsafe"
    ARCHIVE_LIMIT = "archive_limit"
    ARCHIVE_STAGING_FAILED = "archive_staging_failed"
    RAR_READ = "rar_read"
    CHECKSUM_MISMATCH = "checksum_mismatch"
    PLAN_UNAVAILABLE = "plan_unavailable"
    COMMIT_FAILED = "commit_failed"
    FILES_FAILED = "files_failed"
    DISCARD_FAILED = "discard_failed"
    USER_ACTION = "user_action"


def encode_payload(payload: dict) -> bytes:
    """Use the same serializer for the byte cap and the local HTTP API."""
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class Diagnostics:
    def __init__(self) -> None:
        self._events = deque(maxlen=MAX_EVENTS)
        self._lock = threading.Lock()

    def record(self, event: Event, outcome: Outcome, reason: Reason = Reason.NONE) -> None:
        # Even callers with a dynamic value must explicitly map it to a member.
        if not (isinstance(event, Event) and isinstance(outcome, Outcome) and isinstance(reason, Reason)):
            return
        with self._lock:
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            self._events.append((now, event, outcome, reason))

    def snapshot(self, version: str) -> dict:
        # The HTTP caller supplies only the compile-time app version.
        with self._lock:
            events = list(self._events)
        payload = {
            "ok": True,
            "version": version,
            "events": [
                {"time": time, "event": event.value, "outcome": outcome.value, "reason": reason.value}
                for time, event, outcome, reason in events
            ],
        }
        # The fixed event schema fits comfortably at 200; independently enforce
        # the wire cap should the schema grow. Keep the newest events.
        while payload["events"] and len(encode_payload(payload)) > MAX_BYTES:
            del payload["events"][0]
        return payload
