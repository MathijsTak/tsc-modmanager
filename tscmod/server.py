"""Local HTTP server + JSON API for the TSC Mod Manager GUI."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import posixpath
import shutil
import tempfile
import time
import threading
import traceback
import urllib.parse
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, fresh, hub as hub_mod, keys as keys_mod, library, native_scanner, registry, scanner, updates
from .containers import ArchivePreviewError, ArchiveReason
from .diagnostics import Diagnostics, Event, Outcome, Reason, encode_payload
from .installer import analyze, commit, discard_plan, sha256_file, uninstall, verify_mod
from .store import Store

APP_VERSION = "0.8.0"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
BROWSE_MAX_FILES = 100
BROWSE_MAX_PATH_LENGTH = 32768
BROWSE_MAX_RESPONSE_BYTES = 1024 * 1024
DIAGNOSTICS_REQUEST_MAX_BYTES = 4096
TRACKED_REQUEST_MAX_BYTES = 4096
LEGACY_HUB_UPLOAD = "/api/hub/upload"
TRACKED_HUB_PREVIEW = "/api/hub/upload/tracked/preview"
TRACKED_HUB_UPLOAD = "/api/hub/upload/tracked"
TRACKED_HUB_FILES = "/api/hub/upload/tracked/files"
TRACKED_FILES_MAX_OFFSET = 25_000
MAX_INSTALL_PREVIEWS = 100
MAX_TRACKED_REVIEWS = 32
TRACKED_REVIEW_TTL_SECONDS = 300
SCAN_TIMEOUT_SECONDS = 1800
SCAN_STOP_MESSAGES = {
    "cancelled": "Scan cancelled.",
    "timeout": "Scan timed out.",
}
TRACKED_MOD_FIELDS = ("name", "version", "provider", "product", "category")
HUB_MAX_UPLOAD_BYTES = 2048 * 1024 * 1024
LOCALISATION_MAX_BYTES = 64 * 1024
INSTALL_OVERRIDE_KEYS = {
    "name", "version", "provider", "product", "category", "notes",
    "license_required", "overwrite", "key_id", "password",
}
SETTINGS_KEYS = {
    "railworks_root", "library_roots", "max_retries", "retry_delay",
    "sevenzip_path", "keys_file", "scanner_state_path",
    "trash_on_uninstall", "exe_timeout", "overwrite_on_install",
    "hub_url", "hub_token",
}
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, result: dict | None = None):
        super().__init__(message)
        self.status = status
        self.result = result


class _InstallPlanUnavailable(Exception):
    """The local preview token was absent before dispatching an install."""


class InstallStop(Exception):
    """An install run stopped early; the request itself completed with a report."""

    def __init__(self, message: str, result: dict):
        super().__init__(message)
        self.message = str(message)
        self.result = result


@dataclass(frozen=True)
class _InstallPreview:
    update_mod_id: int | None


@dataclass(frozen=True)
class _TrackedReview:
    mod_id: int
    hub_url: str
    auth_digest: bytes
    fingerprint: str
    metadata: tuple[str, ...]
    expires_at: float


def _summary(store, overview: dict | None = None) -> dict:
    root = store.get_setting("railworks_root", "")
    overview = overview or scanner.build_overview(store, root)
    active_mods = [m for m in overview["mods"] if m["status"] not in ("removed", "uninstalled")]
    updates_list = store.list_updates()
    root_status = config.inspect_railworks(root)
    return {
        "mods": len(active_mods),
        "mods_partial": sum(1 for m in active_mods if m["status"] == "partial"),
        "tracked_files": sum(m["tracked_files"] for m in active_mods),
        "routes": len(overview["routes"]),
        "routes_broken": sum(1 for r in overview["routes"] if not r["runnable"]),
        "missing_assets": len(overview["missing"]),
        "updates_available": len(updates_list),
        "scanner_scans": overview["scans"],
        "asset_references": overview["asset_count"],
        "archive_warnings": overview["archive_warnings"],
        "root": root,
        "root_available": root_status["valid"],
        "root_status": root_status,
        "launched_with_fresh": os.environ.get("TSCMM_FRESH_LAUNCH") == "1",
    }


def _settings_public(store) -> dict:
    settings = _public_settings(store)
    sevenzip = config.find_sevenzip(store)
    root_status = config.inspect_railworks(settings.get("railworks_root", ""))
    scanner_path = settings.get("scanner_state_path") or config.default_scanner_state_path()
    return {
        "settings": settings,
        "root_status": root_status,
        "resolved": {
            "sevenzip": sevenzip or "",
            "scanner_state_path": scanner_path,
            "scanner_state_exists": Path(scanner_path).is_file(),
            "default_railworks": config.DEFAULT_RAILWORKS,
            "suggested_railworks": config.detect_railworks(store)[0],
            "data_dir": str(config.data_dir()),
            "db_path": str(store.path),
            "app_version": APP_VERSION,
            "key_count": len(store.list_keys()),
        },
    }


def _mod_detail(store, mod_id: int) -> dict:
    mod = store.get_mod(mod_id)
    if mod is None:
        raise ApiError("Mod not found", 404)
    overview = scanner.build_overview(store, store.get_setting("railworks_root", ""))
    row = next((m for m in overview["mods"] if m["id"] == mod_id), None)
    dependents = row["dependents"] if row else []
    routes_by_id = {r["route_id"]: r for r in overview["routes"]}
    dep_public = []
    for dep in dependents:
        route = routes_by_id.get(dep["route_id"], {})
        dep_public.append({
            **dep,
            "route_name": route.get("name", dep["route_id"]),
            "missing_count": route.get("missing_count", 0),
        })
    all_keys = store.list_keys()
    matched = keys_mod.match_keys(all_keys, mod)
    return {
        "mod": mod,
        "files": store.mod_files(mod_id, include_removed=False),
        "backups": store.backups(mod_id),
        "dependents": dep_public,
        "missing_refs": row["missing_refs"] if row else 0,
        "present_files": row["present_files"] if row else 0,
        "keys": [{"id": k["id"], "label": k["label"]} for k in matched],
        "readme_preview": (mod.get("readme") or "")[:20000],
    }


def _export(store, include_keys: bool) -> dict:
    payload = {
        "app": "TscModManager",
        "version": APP_VERSION,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "settings": _public_settings(store),
        "mods": [],
        "scans": [],
    }
    for mod in store.list_mods(include_removed=True):
        payload["mods"].append({
            **mod,
            "files": store.mod_files(mod["id"], include_removed=True),
            "backups": store.backups(mod["id"]),
        })
    for scan in store.list_scans():
        payload["scans"].append({**scan, "assets": store.scan_assets(scan["id"])})
    if include_keys:
        payload["keys"] = store.list_keys()
    return payload


def _browse_dialog(kind: str) -> str | list[str]:
    try:
        import tkinter
        from tkinter import filedialog
    except Exception:  # tkinter not installed or not usable (headless host)
        raise ApiError("Native file dialog is unavailable on this host. Type the path instead.", 501) from None
    root = None
    try:
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "dir":
            return filedialog.askdirectory(parent=root, title="Select folder", mustexist=True) or ""
        filters = [
            ("TSC packages", "*.zip *.rwp *.rdp *.rpk *.exe *.7z *.rar"),
            ("JSON manifest", "*.json"),
            ("Text key files", "*.txt *.ini *.cfg *.keys"),
            ("All files", "*.*"),
        ]
        if kind != "files":
            return filedialog.askopenfilename(parent=root, title="Select mod package", filetypes=filters) or ""
        selection = filedialog.askopenfilenames(parent=root, title="Select mod packages", filetypes=filters)
        if not selection:
            return []
        if isinstance(selection, str):
            selection = root.tk.splitlist(selection)
        if len(selection) > BROWSE_MAX_FILES:
            raise ApiError(f"Choose at most {BROWSE_MAX_FILES} packages at a time.", 413)
        if any(not isinstance(path, str) or not path or len(path) > BROWSE_MAX_PATH_LENGTH for path in selection):
            raise ApiError("The file dialog returned an invalid or excessively long path.")
        paths = list(selection)
        if len(encode_payload({"ok": True, "paths": paths})) > BROWSE_MAX_RESPONSE_BYTES:
            raise ApiError("The selected paths are too large. Choose fewer packages at a time.", 413)
        return paths
    except ApiError:
        raise
    except Exception:
        raise ApiError("Could not open the native file dialog. Type the path instead.", 500) from None
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                # Tcl can already be shutting down after a native dialog error.
                pass


def _job_snapshot(job: dict) -> dict:
    snapshot = dict(job)
    snapshot["progress"] = dict(job.get("progress") or {})
    if snapshot.get("result"):
        snapshot["result"] = dict(snapshot["result"])
    return snapshot


def _public_settings(store) -> dict:
    """Settings safe for the browser: the hub token itself is never included."""
    settings = store.all_settings()
    token = settings.pop("hub_token", "")
    settings["hub_token_set"] = bool(token)
    return settings


def _positive_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ApiError(f"{name} must be a positive integer.")
    return value


def _positive_int_from_path(text: str) -> int:
    if not str(text).isdigit():
        raise ApiError("Mod id must be a positive integer.")
    value = int(text)
    if value <= 0:
        raise ApiError("Mod id must be a positive integer.")
    return value


def _hub_client(store) -> hub_mod.HubClient:
    url = store.get_setting("hub_url", "").strip()
    token = store.get_setting("hub_token", "")
    if not url:
        raise ApiError("No hub URL is configured. Save the hub URL first.")
    if not token:
        raise ApiError("No hub token is stored. Save a hub token first.")
    try:
        return hub_mod.HubClient(url, token)
    except ValueError as exc:
        raise ApiError(str(exc)) from None


def _hub_error(exc: hub_mod.HubError, *, test: bool = False) -> ApiError:
    message = exc.message or "The hub request failed."
    status = exc.status
    if test and status in (401, 403):
        return ApiError(message, 401)
    if status == 400:
        return ApiError(message, 400)
    if status == 404:
        return ApiError(message, 404)
    if status == 409:
        return ApiError(message, 409)
    if status == 413:
        return ApiError(message, 413)
    return ApiError(message, 502)


def _hub_list(store) -> list:
    client = _hub_client(store)
    try:
        return client.list_mods()
    except hub_mod.HubError as exc:
        raise _hub_error(exc) from None


def _hub_test(store) -> dict:
    client = _hub_client(store)
    try:
        health = client.health()
    except hub_mod.HubError as exc:
        raise _hub_error(exc, test=True) from None
    except ValueError as exc:
        raise ApiError(str(exc)) from None
    if not isinstance(health, dict) or health.get("ok") is not True:
        raise ApiError("The hub health check did not report ok.", 502)
    return {"ok": True, "version": str(health.get("version") or "")}


def _hub_plan(store, mod_id: int) -> dict:
    client = _hub_client(store)
    try:
        plan = client.plan(mod_id)
    except hub_mod.HubError as exc:
        raise _hub_error(exc) from None
    if not isinstance(plan, dict):
        raise ApiError("The hub returned an invalid install plan.", 502)
    return plan


def _installed_shas(store) -> set[str]:
    return {
        str(mod.get("source_sha256") or "").lower()
        for mod in store.list_mods()
        if mod.get("status") == "installed" and mod.get("source_sha256")
    }


def _annotate_plan(store, plan: dict) -> dict:
    """Mark planned packages that already match an installed mod's SHA-256."""
    known = _installed_shas(store)
    for item in plan.get("mods") or []:
        if isinstance(item, dict) and "installed" not in item:
            item["installed"] = str(item.get("sha256") or "").lower() in known
    return plan


def _optional_text(body: dict, name: str, *, limit: int = 512) -> str:
    if name not in body or body[name] is None:
        return ""
    value = body[name]
    if not isinstance(value, str):
        raise ApiError(f"{name} must be text.")
    if len(value) > limit:
        raise ApiError(f"{name} is too long.")
    return value.strip()


def _sha256_stream(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hub_upload(store, staged: dict, *, client: hub_mod.HubClient) -> dict:
    """Send the server-staged ZIP, never an HTTP request body or a user path."""
    package = staged["path"]
    if not isinstance(package, Path) or package.suffix != ".zip" or package.is_symlink() or not package.is_file():
        raise ApiError("The staged tracked ZIP is unavailable.", 409)
    size = package.stat().st_size
    if size <= 0:
        raise ApiError("Package file is empty.")
    if size > HUB_MAX_UPLOAD_BYTES:
        raise ApiError("Package is larger than the 2048 MB upload limit.")
    digest = _sha256_stream(package)
    meta: dict = {"filename": package.name, "size": size, "sha256": digest}
    for field, limit in (("name", 512), ("version", 128), ("provider", 256),
                         ("product", 256), ("category", 128)):
        value = _optional_text(staged, field, limit=limit)
        if value:
            meta[field] = value
    if package.stat().st_size != size:
        raise ApiError("The staged tracked ZIP changed before upload.", 409)
    try:
        created = client.create_mod(meta)
    except hub_mod.HubError as exc:
        raise _hub_error(exc) from None
    try:
        hub_id = _positive_int(created.get("id"), "hub id")
    except ApiError:
        raise ApiError("The hub returned an invalid mod id.", 502) from None
    try:
        client.upload_package(hub_id, package, expected_sha256=digest, expected_size=size)
    except hub_mod.HubError as exc:
        if exc.status == 409:
            raise ApiError(exc.message, 409) from None
        if exc.status == 413:
            raise ApiError(exc.message, 413) from None
        raise ApiError(exc.message, 502) from None
    store.log("hub.upload", f"Tracked package ({size} bytes) -> hub mod {hub_id}")
    mod = None
    try:
        mod = client.get_mod(hub_id)
    except hub_mod.HubError:
        mod = None
    if not isinstance(mod, dict):
        mod = dict(created)
        mod.update({"filename": package.name, "size_bytes": size, "sha256": digest})
    mod.setdefault("id", hub_id)
    return {"ok": True, "mod": mod}


def _localisation_parse(body: dict) -> dict:
    text = body.get("text")
    fragments = body.get("fragments")
    if text is not None and fragments is not None:
        raise ApiError("Provide either text or fragments, not both.")
    if text is None and fragments is None:
        raise ApiError("Provide text or fragments.")
    source = text if text is not None else fragments
    if text is not None and not isinstance(text, str):
        raise ApiError("text must be text.")
    if fragments is not None and not isinstance(fragments, (dict, list)):
        raise ApiError("fragments must be an object or a list.")
    try:
        if text is not None:
            raw_size = len(text.encode("utf-8"))
        else:
            raw_size = len(json.dumps(fragments, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        raise ApiError("fragments are not valid JSON values.") from None
    if raw_size > LOCALISATION_MAX_BYTES:
        raise ApiError("Localisation input is too large (64 KiB maximum).", 413)
    try:
        from . import localisation
    except ImportError:
        raise ApiError("The localisation parser is not available.", 503) from None
    try:
        parsed = localisation.parse_fragment(source)
    except Exception:
        raise ApiError("Could not parse the localisation text.") from None
    if not isinstance(parsed, dict):
        raise ApiError("The localisation parser returned an unexpected result.", 500)
    return {"ok": True, **parsed}


def _validate_install_overrides(raw) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ApiError("overrides must be an object.")
    out: dict = {}
    for key, value in raw.items():
        if key not in INSTALL_OVERRIDE_KEYS:
            raise ApiError(f"Unsupported install override: {key}")
        if key in ("name", "version", "provider", "product", "category", "notes"):
            if not isinstance(value, str):
                raise ApiError(f"{key} must be text.")
            if len(value) > 1024:
                raise ApiError(f"{key} is too long.")
            out[key] = value.strip()
        elif key in ("license_required", "overwrite"):
            if type(value) is not bool:
                raise ApiError(f"{key} must be true or false.")
            out[key] = value
        elif key == "password":
            if not isinstance(value, str):
                raise ApiError("password must be text.")
            if value:
                out[key] = value
        elif key == "key_id":
            if value is None or value == "":
                continue
            out[key] = _positive_int(value, "key_id")
    return out


def _preview_key(store, body: dict, overrides: dict) -> int | None:
    """Resolve preview key options without ever logging or returning the value."""
    raw_key = body.get("key_id")
    key_id = None
    if raw_key is not None and raw_key != "":
        key_id = _positive_int(raw_key, "key_id")
    password = body.get("password")
    if password is None:
        password = ""
    if not isinstance(password, str):
        raise ApiError("password must be text.")
    if "password" in overrides:
        legacy = overrides.pop("password")
        if not isinstance(legacy, str):
            raise ApiError("password must be text.")
        if not password:
            password = legacy
    if password and key_id is not None:
        raise ApiError("Choose either a stored license key or a typed key/password, not both.")
    if key_id is not None:
        row = store.get_key(key_id)
        if not row or not str(row.get("value") or ""):
            raise ApiError("Stored license key not found.")
        overrides["password"] = str(row["value"])
    elif password:
        overrides["password"] = password
    return key_id


def _redact_secret(text: str, secret: str) -> str:
    message = str(text or "")
    if secret:
        message = message.replace(secret, "[redacted]")
    return message


_SAFE_PREVIEW_MESSAGES = frozenset({
    "Choose a direct package or directory, not a link.",
    "Format not verified. Extract it using the vendor’s instructions, then choose the extracted folder. For a native RWP, use RailWorks Utilities if direct preview fails.",
    "Nested package format not verified; extract it separately using the vendor instructions.",
    "Could not locate the executable to run.",
    "Explicit destinations must start with Assets, Content, Manuals or PackageInfo.",
    "Cannot stage ZIP-compatible package: Archive exceeds staging limits or available disk space.",
    "Cannot stage ZIP-compatible package: ZIP contains a non-regular file.",
})
_PREVIEW_PASSWORD_REASONS = {
    "This package is key/password protected. Enter the vendor key and analyse again.": Reason.ARCHIVE_PASSWORD_REQUIRED,
    "Incorrect key/password for this package.": Reason.ARCHIVE_PASSWORD_INVALID,
    "Incorrect key/password, or the archive uses AES encryption not supported by the built-in ZIP reader.": Reason.ARCHIVE_PASSWORD_INVALID,
}
_RAR_REASONS = {
    ArchiveReason.RAR_TOOL_MISSING: Reason.RAR_TOOL_MISSING,
    ArchiveReason.PASSWORD_REQUIRED: Reason.ARCHIVE_PASSWORD_REQUIRED,
    ArchiveReason.PASSWORD_INVALID: Reason.ARCHIVE_PASSWORD_INVALID,
    ArchiveReason.TIMEOUT: Reason.ARCHIVE_TIMEOUT,
    ArchiveReason.INVALID: Reason.ARCHIVE_INVALID,
    ArchiveReason.UNSAFE: Reason.ARCHIVE_UNSAFE,
    ArchiveReason.LIMIT: Reason.ARCHIVE_LIMIT,
    ArchiveReason.STAGING_FAILED: Reason.ARCHIVE_STAGING_FAILED,
}


def _public_preview_error(exc: Exception) -> tuple[ApiError, Reason]:
    if type(exc) is ArchivePreviewError and type(getattr(exc, "reason", None)) is str:
        try:
            archive_reason = ArchiveReason(exc.reason)
        except ValueError:
            pass
        else:
            reason = _RAR_REASONS.get(archive_reason)
            if reason is not None:
                return ApiError(str(ArchivePreviewError(archive_reason))), reason
    if isinstance(exc, FileNotFoundError):
        return ApiError("The package or one of its files was not found. Check the path and preview again.", 404), Reason.SOURCE_MISSING
    if type(exc) is ValueError and exc.args and type(exc.args[0]) is str:
        message = exc.args[0]
        if message in _SAFE_PREVIEW_MESSAGES:
            return ApiError(message), Reason.PREVIEW_FAILED
        password_reason = _PREVIEW_PASSWORD_REASONS.get(message.removeprefix("Cannot stage ZIP-compatible package: "))
        if password_reason is not None:
            return ApiError(message), password_reason
    if isinstance(exc, PermissionError):
        return ApiError("The package or staging files could not be read. Check file permissions and preview again.", 403), Reason.PREVIEW_FAILED
    if isinstance(exc, (ValueError, OSError)):
        return ApiError("The package could not be read. Verify its format and that the download is complete."), Reason.PREVIEW_FAILED
    return ApiError("Preview failed unexpectedly. No install was started.", 500), Reason.PREVIEW_FAILED


def _install_update_id(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    return _positive_int(value, "update_mod_id")


def _tracked_hub_scope(store) -> tuple[str, bytes, str, hub_mod.HubClient]:
    # Constructing the client validates the configuration without contacting the Hub.
    try:
        client = _hub_client(store)
    except ApiError:
        raise ApiError("Configure a valid Hub URL and token in Settings before reviewing an upload.") from None
    return client.base_url, hashlib.sha256(client.token.encode("ascii")).digest(), client.base_url, client


def _dependency_label(item) -> str:
    if isinstance(item, dict):
        label = item.get("slug") or item.get("name") or item.get("id") or ""
    else:
        label = item
    return str(label).strip()[:200] or "(unknown)"


def _plan_entry(entry, index: int) -> dict:
    if not isinstance(entry, dict):
        raise ApiError("The hub install plan contains an invalid entry.", 502)
    try:
        hub_id = _positive_int(entry.get("id"), "plan mod id")
    except ApiError:
        raise ApiError("The hub install plan contains an invalid mod id.", 502) from None
    sha = str(entry.get("sha256") or "").strip().lower()
    if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
        raise ApiError(f"The hub install plan has no valid checksum for mod {hub_id}.", 502)
    raw_size = entry.get("size") if entry.get("size") is not None else entry.get("size_bytes")
    try:
        size = int(raw_size)
    except (TypeError, ValueError):
        raise ApiError(f"The hub install plan has no valid size for mod {hub_id}.", 502) from None
    if size <= 0:
        raise ApiError(f"The hub install plan has no valid size for mod {hub_id}.", 502)
    filename = str(entry.get("filename") or "")
    suffix = Path(filename).suffix.casefold()
    if suffix not in hub_mod.PACKAGE_EXTS:
        raise ApiError(f"The hub install plan has an unsupported package type for mod {hub_id}.", 502)
    name = entry.get("name") or entry.get("parsed_name") or entry.get("slug") or f"hub-{hub_id}"
    version = entry.get("version")
    if version is None:
        version = entry.get("parsed_version") or ""

    def text_of(key: str) -> str:
        value = entry.get(key)
        return str(value).strip()[:256] if isinstance(value, str) else ""

    return {
        "id": hub_id,
        "slug": str(entry.get("slug") or "").strip()[:200],
        "name": str(name).strip()[:512] or f"hub-{hub_id}",
        "version": str(version).strip()[:128],
        "provider": text_of("provider"),
        "product": text_of("product"),
        "category": text_of("category"),
        "sha256": sha,
        "size": size,
        "suffix": suffix,
    }


def _hub_install_summary(records: list[dict]) -> dict:
    mods = [dict(record) for record in records]
    return {
        "mods": mods,
        "results": mods,
        "installed": sum(1 for record in mods if record["status"] == "installed"),
        "skipped": sum(1 for record in mods if record["status"] == "skipped"),
        "failed": sum(1 for record in mods if record["status"] == "failed"),
    }


def _log_hub_install(store, record: dict) -> None:
    detail = f"{record['name']} v{record['version']}: {record['status']} (hub mod {record['id']})"
    if record["status"] == "installed" and record.get("local_mod_id") is not None:
        detail += f", local mod {record['local_mod_id']}"
    store.log("hub.install", detail, "warning" if record["status"] == "failed" else "info")


def _hub_install(store, mod_id: int, raw_overrides) -> dict:
    overrides = _validate_install_overrides(raw_overrides)
    key_id = overrides.get("key_id")
    password = str(overrides.get("password") or "")
    if password and key_id is not None:
        raise ApiError("Choose either a stored license key or a typed key/password, not both.")
    secret = ""
    if key_id is not None:
        row = store.get_key(key_id)
        if not row or not str(row.get("value") or ""):
            raise ApiError("Stored license key not found.")
        secret = str(row["value"])
    elif password:
        secret = password
    user_values = {k: v for k, v in overrides.items() if k not in ("key_id", "password")}
    client = _hub_client(store)
    try:
        plan = client.plan(mod_id)
    except hub_mod.HubError as exc:
        raise _hub_error(exc) from None
    if not isinstance(plan, dict):
        raise ApiError("The hub returned an invalid install plan.", 502)
    missing = plan.get("missing") or []
    cycle = plan.get("cycle") or []
    if plan.get("installable") is not True or missing or cycle:
        parts = []
        if isinstance(missing, list) and missing:
            parts.append("missing dependencies: " + ", ".join(_dependency_label(m) for m in missing))
        if isinstance(cycle, list) and cycle:
            parts.append("dependency cycle: " + " -> ".join(_dependency_label(c) for c in cycle))
        message = "The hub cannot install this mod" + (": " + "; ".join(parts) if parts else ".")
        raise ApiError(message, 409)
    raw_mods = plan.get("mods")
    if not isinstance(raw_mods, list) or not raw_mods:
        raise ApiError("The hub returned an empty install plan.", 502)
    entries = [_plan_entry(item, index) for index, item in enumerate(raw_mods)]
    ids = [entry["id"] for entry in entries]
    if len(set(ids)) != len(ids):
        raise ApiError("The hub install plan lists a mod more than once.", 502)
    if entries[-1]["id"] != mod_id:
        raise ApiError("The hub install plan does not end with the selected mod.", 502)
    installed_shas = _installed_shas(store)
    records = [
        {"id": entry["id"], "slug": entry["slug"], "name": entry["name"],
         "version": entry["version"], "sha256": entry["sha256"], "status": "pending"}
        for entry in entries
    ]
    tmp_dir = tempfile.mkdtemp(prefix="tscmm-hub-")
    try:
        try:
            os.chmod(tmp_dir, 0o700)
        except OSError:
            pass
        tmp_path = Path(tmp_dir)
        downloads: dict[int, Path] = {}
        # Download and verify every package before anything is installed. A
        # failure here stops the whole install with nothing committed.
        for index, (entry, record) in enumerate(zip(entries, records)):
            if entry["sha256"] in installed_shas:
                record["status"] = "skipped"
                record["reason"] = "Already installed"
                continue
            destination = tmp_path / f"{index:02d}{entry['suffix']}"
            try:
                info = client.download_package(
                    entry["id"], destination,
                    expected_sha256=entry["sha256"], max_bytes=entry["size"],
                )
            except hub_mod.HubError as exc:
                record["status"] = "failed"
                record["error"] = _redact_secret(exc.message, secret)
                raise InstallStop(
                    f"Could not download {entry['name']}: {record['error']}",
                    _hub_install_summary(records),
                ) from None
            if (int(info.get("size", -1)) != entry["size"]
                    or str(info.get("sha256", "")).lower() != entry["sha256"]):
                record["status"] = "failed"
                record["error"] = "Package size or checksum did not match the hub plan."
                raise InstallStop(
                    f"Could not verify {entry['name']}: package size or checksum did not match.",
                    _hub_install_summary(records),
                )
            downloads[entry["id"]] = destination
        # Analyse and commit in dependency-first order; stop at the first failure.
        for entry, record in zip(entries, records):
            if record["status"] == "skipped":
                continue
            local_package = downloads.get(entry["id"])
            if local_package is None:
                record["status"] = "failed"
                record["error"] = "Package was not downloaded."
                raise InstallStop(
                    f"Could not install {entry['name']}: package was not downloaded.",
                    _hub_install_summary(records),
                )
            selected = entry["id"] == mod_id
            base_overrides: dict = {}
            if entry["name"]:
                base_overrides["name"] = entry["name"]
            if entry["version"]:
                base_overrides["version"] = entry["version"]
            if entry["provider"]:
                base_overrides["provider"] = entry["provider"]
            if entry["product"]:
                base_overrides["product"] = entry["product"]
            if entry["category"]:
                base_overrides["category"] = entry["category"]
            if selected:
                base_overrides.update(user_values)
            analyze_overrides = dict(base_overrides)
            commit_overrides = dict(base_overrides)
            if selected and secret:
                analyze_overrides["password"] = secret
            if selected and key_id is not None:
                commit_overrides["key_id"] = key_id
            token = None
            try:
                local_plan = analyze(store, str(local_package), overrides=analyze_overrides)
                token = local_plan.get("token")
                commit_result = commit(store, token, commit_overrides)
            except Exception as exc:
                if token:
                    try:
                        discard_plan(token)
                    except Exception:
                        pass
                record["status"] = "failed"
                record["error"] = (_redact_secret(str(exc), secret)
                                   or "The installer could not install this package.")
                _log_hub_install(store, record)
                raise InstallStop(
                    f"Installing {entry['name']} failed: {record['error']}",
                    _hub_install_summary(records),
                ) from None
            if commit_result.get("failed") or commit_result.get("status") != "installed":
                record["status"] = "failed"
                record["local_mod_id"] = commit_result.get("mod_id")
                failed_files = commit_result.get("failed") or []
                record["error"] = f"Installer reported {len(failed_files)} failed file(s)."
                _log_hub_install(store, record)
                raise InstallStop(
                    f"Installing {entry['name']} was incomplete: {record['error']}",
                    _hub_install_summary(records),
                )
            record["status"] = "installed"
            record["local_mod_id"] = commit_result.get("mod_id")
            installed_shas.add(entry["sha256"])
            _log_hub_install(store, record)
        return _hub_install_summary(records)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class _ScanInterrupted(Exception):
    """Internal stop signal raised by a scan progress callback.

    The worker turns this into a terminal `cancelled`/`timeout` job state with a
    fixed message; callers never see this exception.
    """

    def __init__(self, state: str):
        super().__init__(state)
        self.state = state


def _start_scan_job(server, root: str, route_ids, include_scenarios: bool) -> str:
    with server.jobs_lock:
        running = [j for j in server.jobs.values() if j.get("state") == "running"]
        if running:
            raise ApiError("A scan is already running. Wait for it to finish.", 409)
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        job = {
            "id": job_id,
            "state": "running",
            "progress": {"current": 0, "total": 0, "label": "Starting scanner…"},
            "result": None,
            "error": None,
            "cancel_requested": False,
            "deadline": now + float(SCAN_TIMEOUT_SECONDS),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        server.jobs[job_id] = job
        # Keep only recent completed jobs.
        finished = sorted(
            (j for j in server.jobs.values() if j.get("state") != "running"),
            key=lambda j: j.get("started_at", ""),
        )
        for old in finished[:-20]:
            server.jobs.pop(old["id"], None)

    def set_job(**values):
        with server.jobs_lock:
            job.update(values)
            job["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    def progress(current, total, label):
        with server.jobs_lock:
            # Stop at the next checked step. A route snapshot is only committed
            # after its progress calls return, so the route in flight is never
            # committed once the job is asked to stop.
            if job.get("cancel_requested"):
                raise _ScanInterrupted("cancelled")
            if time.time() >= job.get("deadline", float("inf")):
                raise _ScanInterrupted("timeout")
            job["progress"] = {"current": current, "total": total, "label": label}
            job["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    def worker():
        store = None
        try:
            store = Store(server.db_path)
            try:
                result = native_scanner.scan_routes(
                    store, root, route_ids, include_scenarios=include_scenarios, progress=progress,
                )
            finally:
                store.close()
                store = None
            partial = result.get("partial", False)
            saved_steps = result["routes"] + result["scenarios"]
            # A partial job is terminal but never has a verified denominator.
            set_job(state="partial" if partial else "done", result=result, progress={
                "current": saved_steps,
                "total": 0 if partial else saved_steps,
                "label": "Scan incomplete" if partial else "Scan complete",
            })
        except _ScanInterrupted as stop:
            # Already-scanned route snapshots stay committed; the interrupted
            # route was never written. Keep the terminal payload minimal.
            state = stop.state if stop.state in SCAN_STOP_MESSAGES else "cancelled"
            if store is not None:
                try:
                    store.close()
                except Exception:
                    pass
            set_job(
                state=state,
                result=None,
                error=SCAN_STOP_MESSAGES[state],
                progress={
                    "current": 0, "total": 0,
                    "label": "Scan cancelled" if state == "cancelled" else "Scan timed out",
                },
            )
        except Exception as exc:  # report to the UI instead of killing the server thread
            traceback.print_exc()
            if store is not None:
                try:
                    store.close()
                except Exception:
                    pass
            set_job(state="error", error=str(exc))

    threading.Thread(target=worker, name=f"tsc-scan-{job_id}", daemon=True).start()
    return job_id


class Handler(BaseHTTPRequestHandler):
    server_version = "TscModManager/" + APP_VERSION

    def log_message(self, fmt, *args):  # quieter console
        if os.environ.get("TSCMM_VERBOSE"):
            super().log_message(fmt, *args)

    def log_request(self, code="-", size="-"):
        if self.command == "POST":
            path = urllib.parse.urlparse(self.path).path
            if path in (LEGACY_HUB_UPLOAD, TRACKED_HUB_PREVIEW, TRACKED_HUB_UPLOAD, TRACKED_HUB_FILES):
                # Never put ignored query values or headers in a publish log.
                self.log_message('"POST %s" %s %s', path, str(code), str(size))
                return
        super().log_request(code, size)

    # -- helpers ----------------------------------------------------------
    @property
    def store(self) -> Store:
        store = Store(self.server.db_path)
        return store

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = encode_payload(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, *, max_bytes: int = 20 * 1024 * 1024) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise ApiError("Expected application/json", 415)
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0:
            raise ApiError("Invalid Content-Length")
        if length > max_bytes:
            raise ApiError("Request body too large", 413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(f"Invalid JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise ApiError("JSON body must be an object")
        return data

    def _static(self, rel_path: str) -> None:
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return
        rel_path = posixpath.normpath("/" + rel_path).lstrip("/")
        candidate = (WEB_DIR / rel_path).resolve()
        try:
            candidate.relative_to(WEB_DIR.resolve())
        except ValueError:
            self.send_error(404)
            return
        if not candidate.is_file():
            self.send_error(404)
            return
        data = candidate.read_bytes()
        mime = MIME.get(candidate.suffix.casefold()) or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _local_allowed(self) -> bool:
        expected = f"127.0.0.1:{self.server.server_port}"
        return not (
            self.headers.get("Host") != expected or self.headers.get("X-TSC-Local") != "1"
            or self.headers.get("Origin") not in (None, f"http://{expected}")
            or self.headers.get("Sec-Fetch-Site") == "cross-site"
        )

    def _with_store(self, callback, *, serialize: bool = True):
        if not self._local_allowed():
            self._send_json({"ok": False, "error": "Use the local app to access the API."}, 403)
            return
        if serialize:
            with self.server.operation_lock:
                self._run_with_store(callback)
        else:
            # Elevation waits on a UAC prompt; holding the global operation lock
            # would freeze every other view, so this endpoint serialises itself.
            self._run_with_store(callback)

    def _run_with_store(self, callback):
        store = self.store
        try:
            result = callback(store)
            self._send_json(result if isinstance(result, dict) else {"ok": True, "data": result})
        except _InstallPlanUnavailable:
            self._send_json({
                "ok": False,
                "error": "Install plan expired or not found; analyse the package again.",
                "code": "install_plan_unavailable",
            }, 404)
        except ApiError as exc:
            self._send_json({"ok": False, "error": str(exc)}, exc.status)
        except FileNotFoundError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 404)
        except (ValueError, KeyError) as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({"ok": False, "error": f"Internal error: {exc}"}, 500)
        finally:
            store.close()

    def _handle_diagnostics(self) -> None:
        if not self._local_allowed():
            self._send_json({"ok": False, "error": "Use the local app to access the API."}, 403)
            return
        diagnostics = self.server.diagnostics
        if self.command == "GET":
            self._send_json(diagnostics.snapshot(APP_VERSION))
            return
        try:
            body = self._read_json(max_bytes=DIAGNOSTICS_REQUEST_MAX_BYTES)
        except (ApiError, ValueError, RecursionError) as exc:
            status = exc.status if isinstance(exc, ApiError) else 400
            self._send_json({"ok": False, "error": "Invalid diagnostic event request."}, status)
            return
        if body.get("event") == "queue_skip":
            event = Event.QUEUE_SKIP
        elif body.get("event") == "queue_cancel":
            event = Event.QUEUE_CANCEL
        else:
            self._send_json({"ok": False, "error": "Unknown diagnostic event."}, 400)
            return
        diagnostics.record(event, Outcome.OK, Reason.USER_ACTION)
        self._send_json({"ok": True})

    def _preview_install(self, store, body: dict) -> dict:
        diagnostics = self.server.diagnostics
        try:
            source = body.get("source")
            if not isinstance(source, str) or not (source := source.strip().strip('"')):
                raise ApiError("No source path given.")
            expected_hash = str(body.get("expected_sha256") or "").lower()
            raw_overrides = body.get("overrides")
            if raw_overrides is not None and not isinstance(raw_overrides, dict):
                raise ApiError("overrides must be an object.")
            overrides = dict(raw_overrides or {})
            update_mod_id = _install_update_id(body.get("update_mod_id", overrides.pop("update_mod_id", None)))
            # Older manifest-update clients supplied the expected checksum at
            # preview and the target ID only at commit. Bind an unambiguous
            # target now rather than letting commit select a different mod.
            if update_mod_id is None and expected_hash:
                matching = {row["mod_id"] for row in store.list_updates() if row["sha256"].lower() == expected_hash}
                if len(matching) == 1:
                    update_mod_id = matching.pop()
            if update_mod_id is not None:
                overrides["update_mod_id"] = update_mod_id
            key_id = _preview_key(store, body, overrides)
        except (ApiError, ValueError, OverflowError):
            diagnostics.record(Event.PREVIEW, Outcome.FAILED, Reason.INVALID_REQUEST)
            raise
        try:
            plan = analyze(store, source, overrides=overrides)
        except Exception as exc:
            public_error, reason = _public_preview_error(exc)
            diagnostics.record(Event.PREVIEW, Outcome.FAILED, reason)
            raise public_error from None
        token = plan["token"]
        if expected_hash and plan["source_sha256"].lower() != expected_hash:
            discard_plan(token)
            diagnostics.record(Event.PREVIEW, Outcome.FAILED, Reason.CHECKSUM_MISMATCH)
            raise ApiError("Selected package does not match the manifest checksum.")
        if update_mod_id is not None and (plan.get("update") or {}).get("mod_id") != update_mod_id:
            discard_plan(token)
            diagnostics.record(Event.PREVIEW, Outcome.FAILED, Reason.INVALID_REQUEST)
            raise ApiError("The mod selected for update is no longer available.")
        previews = self.server.install_previews
        if len(previews) >= MAX_INSTALL_PREVIEWS:
            oldest = next(iter(previews))
            previews.pop(oldest)
            discard_plan(oldest)
        previews[token] = _InstallPreview(update_mod_id)
        reason = Reason.RAR_READ if plan.get("source_type") == "rar" else Reason.NONE
        diagnostics.record(Event.PREVIEW, Outcome.OK, reason)
        response = {"ok": True, "plan": plan}
        if key_id is not None:
            response["key_id"] = key_id
        return response

    def _commit_install(self, store, body: dict) -> dict:
        diagnostics = self.server.diagnostics
        token = body.get("token")
        if not isinstance(token, str) or not token:
            diagnostics.record(Event.COMMIT, Outcome.FAILED, Reason.INVALID_REQUEST)
            raise ApiError("Missing plan token.")
        preview = self.server.install_previews.pop(token, None)
        if preview is None:
            diagnostics.record(Event.COMMIT, Outcome.FAILED, Reason.PLAN_UNAVAILABLE)
            # Only this definitive pre-dispatch refusal permits a fresh review
            # without first checking for changes from this commit attempt.
            raise _InstallPlanUnavailable
        try:
            # The confirmation form can explicitly link a stored key as mod
            # metadata. Unlike a preview key, this never decrypts any source.
            requested_key = body.get("key_id")
            if requested_key not in (None, "") and not store.get_key(_positive_int(requested_key, "key_id")):
                raise ApiError("The selected license key no longer exists. Preview the package again.")
            update_mod_id = _install_update_id(body.get("update_mod_id"))
            if update_mod_id != preview.update_mod_id:
                raise ApiError("The update target changed. Preview the package again.")
            body["update_mod_id"] = update_mod_id
            result = commit(store, token, body)
        except ApiError:
            diagnostics.record(Event.COMMIT, Outcome.FAILED, Reason.INVALID_REQUEST)
            raise
        except FileNotFoundError:
            diagnostics.record(Event.COMMIT, Outcome.FAILED, Reason.PLAN_UNAVAILABLE)
            raise ApiError("The install plan or a file became unavailable. Check Installed Mods before trying again.", 404) from None
        except (ValueError, KeyError):
            diagnostics.record(Event.COMMIT, Outcome.FAILED, Reason.COMMIT_FAILED)
            raise
        except Exception:
            diagnostics.record(Event.COMMIT, Outcome.FAILED, Reason.COMMIT_FAILED)
            raise ApiError("Install failed unexpectedly and may have made changes. Check Installed Mods before trying again.", 500) from None
        finally:
            # A failed/uncertain commit also needs a new preview and confirmation.
            discard_plan(token)
        if result.get("failed"):
            diagnostics.record(Event.COMMIT, Outcome.PARTIAL, Reason.FILES_FAILED)
        elif result.get("status") == "partial":
            diagnostics.record(Event.COMMIT, Outcome.PARTIAL)
        else:
            diagnostics.record(Event.COMMIT, Outcome.OK)
        return {"ok": True, "result": result}

    def _discard_install(self, body: dict) -> dict:
        diagnostics = self.server.diagnostics
        token = str(body.get("token") or "")
        try:
            discard_plan(token)
        except (ValueError, OSError):
            diagnostics.record(Event.DISCARD, Outcome.FAILED, Reason.DISCARD_FAILED)
            raise
        self.server.install_previews.pop(token, None)
        diagnostics.record(Event.DISCARD, Outcome.OK)
        return {"ok": True}

    def _tracked_upload_preview(self, store, body: dict) -> dict:
        try:
            from .tracked_package import TrackedPackageError, review_tracked
        except (ImportError, SyntaxError):
            raise ApiError("Tracked publishing is not available in this build.", 503) from None

        mod_id = _positive_int(body.get("mod_id"), "mod_id")
        url, auth_digest, destination, _ = _tracked_hub_scope(store)
        try:
            result = review_tracked(store, mod_id, HUB_MAX_UPLOAD_BYTES)
        except TrackedPackageError as exc:
            # The tracked-package contract guarantees a fixed, displayable error.
            raise ApiError(str(exc), 409) from None
        except Exception:
            raise ApiError("The tracked files could not be verified. Check Installed Mods before reviewing again.", 500) from None
        reviews = self.server.tracked_reviews
        now = time.monotonic()
        for review_id in [key for key, review in reviews.items() if review.expires_at <= now]:
            reviews.pop(review_id)
        if len(reviews) >= MAX_TRACKED_REVIEWS:
            reviews.pop(next(iter(reviews)))
        review_id = uuid.uuid4().hex
        metadata = tuple(result[field] for field in TRACKED_MOD_FIELDS)
        reviews[review_id] = _TrackedReview(mod_id, url, auth_digest, result["fingerprint"], metadata, now + TRACKED_REVIEW_TTL_SECONDS)
        fields = ("id", *TRACKED_MOD_FIELDS, "file_count", "total_bytes", "files", "files_truncated")
        return {"ok": True, "review": {**{key: result[key] for key in fields}, "destination": destination, "review_id": review_id}}

    def _tracked_upload(self, store, body: dict) -> dict:
        try:
            from .tracked_package import TrackedPackageError, stage_tracked
        except (ImportError, SyntaxError):
            raise ApiError("Tracked publishing is not available in this build.", 503) from None

        if body.get("confirm_rights") is not True:
            raise ApiError("Confirm that you are permitted to redistribute these files before uploading.")
        review_id = body.get("review_id")
        if not isinstance(review_id, str) or len(review_id) != 32:
            raise ApiError("Review the tracked package before uploading.")
        review = self.server.tracked_reviews.pop(review_id, None)
        if review is None or review.expires_at <= time.monotonic():
            raise ApiError("That upload review expired or was already used. Review the mod again.", 409)

        def checked_client() -> hub_mod.HubClient:
            try:
                url, auth_digest, _, client = _tracked_hub_scope(store)
            except ApiError:
                raise ApiError("The Hub settings changed. Review the destination again before uploading.", 409) from None
            if url != review.hub_url or auth_digest != review.auth_digest:
                raise ApiError("The Hub settings changed. Review the destination again before uploading.", 409)
            return client

        checked_client()
        try:
            with stage_tracked(store, review.mod_id, HUB_MAX_UPLOAD_BYTES, review.fingerprint) as package:
                mod = store.get_mod(review.mod_id)
                if not mod or mod["status"] != "installed" or tuple(mod[field] for field in TRACKED_MOD_FIELDS) != review.metadata:
                    raise ApiError("The tracked mod changed. Review it again before uploading.", 409)
                metadata = dict(zip(TRACKED_MOD_FIELDS, review.metadata))
                client = checked_client()
                try:
                    return _hub_upload(store, {"path": package, **metadata}, client=client)
                except ApiError as exc:
                    if exc.status == 413:
                        raise ApiError("The Hub upload limit was exceeded. No retry was started.", 413) from None
                    raise ApiError("The Hub upload did not complete successfully. Check Publish before reviewing or uploading again.",
                                   exc.status) from None
        except TrackedPackageError as exc:
            raise ApiError(str(exc), 409) from None
        except ApiError:
            raise
        except OSError:
            raise ApiError("The tracked files changed, are unsafe, or could not be read. Review the mod again.", 409) from None
        except Exception:
            raise ApiError("The Hub upload outcome could not be confirmed. Check Publish before reviewing or uploading again.", 500) from None

    def _tracked_upload_files(self, store, body: dict) -> dict:
        try:
            from .tracked_package import TrackedPackageError, review_tracked_page
        except (ImportError, SyntaxError):
            raise ApiError("Tracked publishing is not available in this build.", 503) from None

        review_id = body.get("review_id")
        if not isinstance(review_id, str) or len(review_id) != 32:
            raise ApiError("Review the tracked package before listing its files.", 400)
        offset = body.get("offset")
        if type(offset) is not int or offset < 0 or offset > TRACKED_FILES_MAX_OFFSET:
            raise ApiError("The tracked file page offset is invalid. Review the mod again.", 400)
        reviews = self.server.tracked_reviews
        review = reviews.get(review_id)
        now = time.monotonic()
        if review is None or review.expires_at <= now:
            if review is not None:
                reviews.pop(review_id, None)
            raise ApiError("That upload review expired or was already used. Review the mod again.", 409)
        try:
            url, auth_digest, _, _ = _tracked_hub_scope(store)
        except ApiError:
            raise ApiError("The Hub settings changed. Review the destination again before uploading.", 409) from None
        if url != review.hub_url or auth_digest != review.auth_digest:
            raise ApiError("The Hub settings changed. Review the destination again before uploading.", 409)
        try:
            result = review_tracked_page(store, review.mod_id, HUB_MAX_UPLOAD_BYTES, review.fingerprint, offset)
        except TrackedPackageError as exc:
            raise ApiError(str(exc), 409) from None
        except Exception:
            raise ApiError("The tracked files could not be verified. Check Installed Mods before reviewing again.", 500) from None
        if review.expires_at <= time.monotonic():
            reviews.pop(review_id, None)
            raise ApiError("That upload review expired or was already used. Review the mod again.", 409)
        return {"ok": True, "review_id": review_id, "files": result["files"], "offset": result["offset"],
                "next_offset": result["next_offset"], "file_count": result["file_count"]}

    def _handle_registry_register(self) -> None:
        """Register the RailWorks path without holding a DB handle over the UAC wait.

        The store is closed before ``registry.register`` may block on the UAC
        prompt; a fresh store is opened only to record the activity afterwards.
        """
        if not self._local_allowed():
            self._send_json({"ok": False, "error": "Use the local app to access the API."}, 403)
            return
        try:
            body = self._read_json()
            root = str(body.get("root") or "").strip()
            if not root:
                raise ApiError("No RailWorks folder was given.")
            elevate = body.get("elevate", True)
            if type(elevate) is not bool:
                raise ApiError("elevate must be true or false.")
        except ApiError as exc:
            self._send_json({"ok": False, "error": str(exc)}, exc.status)
            return
        if not self.server.registry_lock.acquire(blocking=False):
            self._send_json({
                "ok": False,
                "error": "A registry update is already waiting for Windows. Finish that prompt first.",
            }, 409)
            return
        try:
            self.server.registry_in_flight = True
            try:
                result = registry.register(root, elevate=elevate)
            except registry.RegistryUnsupported as exc:
                self._send_json({"ok": False, "error": str(exc)}, 501)
                return
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
                return
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"Internal error: {exc}"}, 500)
                return
            try:
                store = Store(self.server.db_path)
                try:
                    if result.get("ok"):
                        store.log("registry.register", root)
                    else:
                        store.log("registry.register", root, level="warning")
                finally:
                    store.close()
            except Exception:
                # The registry outcome is still reported even if logging fails.
                traceback.print_exc()
            payload = {
                "ok": bool(result.get("ok")),
                "install_path": str(result.get("install_path") or ""),
                "exe_path": str(result.get("exe_path") or ""),
                "views": result.get("views") or {},
                "already_correct": bool(result.get("already_correct")),
            }
            if not payload["ok"]:
                payload["error"] = str(result.get("error") or "The registry could not be updated.")
            self._send_json(payload)
        finally:
            self.server.registry_in_flight = False
            self.server.registry_lock.release()

    def _handle_hub_install(self) -> None:
        """Install a hub mod and its dependency chain.

        This is deliberately not serialised under the global operation lock:
        it runs on its own single-flight lock so a second request gets an
        immediate 409 instead of queueing behind a long install.
        """
        if not self._local_allowed():
            self._send_json({"ok": False, "error": "Use the local app to access the API."}, 403)
            return
        try:
            body = self._read_json()
            mod_id = _positive_int(body.get("id"), "id")
            overrides = body.get("overrides")
            if overrides is not None and not isinstance(overrides, dict):
                raise ApiError("overrides must be an object.")
        except ApiError as exc:
            self._send_json({"ok": False, "error": str(exc)}, exc.status)
            return
        if not self.server.hub_install_lock.acquire(blocking=False):
            self._send_json({
                "ok": False,
                "error": "A hub install is already running. Wait for it to finish.",
            }, 409)
            return
        store = None
        payload = None
        status = 200
        try:
            self.server.hub_install_in_flight = True
            store = Store(self.server.db_path)
            try:
                result = _hub_install(store, mod_id, overrides)
                payload = {"ok": True, "result": result}
            except InstallStop as exc:
                payload = {"ok": True, "result": exc.result, "message": exc.message}
                status = 200
            except ApiError as exc:
                payload = {"ok": False, "error": str(exc)}
                if exc.result is not None:
                    payload["result"] = exc.result
                status = exc.status
            except (ValueError, KeyError) as exc:
                payload = {"ok": False, "error": str(exc)}
                status = 400
            except Exception:
                traceback.print_exc()
                payload = {"ok": False, "error": "Hub install failed unexpectedly."}
                status = 500
        finally:
            if store is not None:
                store.close()
            self.server.hub_install_in_flight = False
            self.server.hub_install_lock.release()
        if payload is None:
            payload = {"ok": False, "error": "Hub install failed unexpectedly."}
            status = 500
        self._send_json(payload, status)

    # -- GET --------------------------------------------------------------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if not path.startswith("/api/"):
            if path == "/":
                self._static("index.html")
            else:
                self._static(path.lstrip("/"))
            return
        if path == "/api/diagnostics":
            self._handle_diagnostics()
            return

        def handle(store: Store):
            if path == "/api/state":
                overview = scanner.build_overview(store)
                return {
                    "ok": True,
                    "summary": _summary(store, overview),
                    "config": _settings_public(store),
                    "fresh_start": fresh.is_fresh(store),
                    "checklist": fresh.checklist(store),
                    "activity": store.recent_activity(25),
                    "mods": [
                        {k: m[k] for k in ("id", "name", "provider", "product", "version", "status",
                                           "category", "tracked_files", "dependents_count", "missing_refs")}
                        for m in overview["mods"]
                    ],
                }
            if path == "/api/settings":
                return {"ok": True, "warnings": [], "config": _settings_public(store)}
            if path == "/api/hub/mods":
                return {"ok": True, "mods": _hub_list(store)}
            if path.startswith("/api/hub/mods/") and path.endswith("/plan"):
                parts = path.strip("/").split("/")
                if len(parts) == 5:
                    hub_id = _positive_int_from_path(parts[3])
                    plan = _annotate_plan(store, _hub_plan(store, hub_id))
                    return {"ok": True, **plan, "plan": plan}
                raise ApiError("Unknown API endpoint", 404)
            if path.startswith("/api/hub/mods/"):
                parts = path.strip("/").split("/")
                if len(parts) == 4:
                    hub_id = _positive_int_from_path(parts[3])
                    client = _hub_client(store)
                    try:
                        mod = client.get_mod(hub_id)
                    except hub_mod.HubError as exc:
                        raise _hub_error(exc) from None
                    return {"ok": True, "mod": mod}
                raise ApiError("Unknown API endpoint", 404)
            if path == "/api/mods":
                mods = scanner.build_overview(store)["mods"]
                if query.get("removed") == ["1"]:
                    mods.extend(m for m in store.list_mods(include_removed=True) if m["status"] in ("removed", "uninstalled"))
                return {"ok": True, "mods": mods}
            if path.startswith("/api/mods/"):
                parts = path.strip("/").split("/")
                mod_id = int(parts[2])
                if len(parts) == 3:
                    return {"ok": True, **_mod_detail(store, mod_id)}
            if path == "/api/routes":
                return {"ok": True, "routes": scanner.build_overview(store)["routes"]}
            if path.startswith("/api/routes/"):
                route_id = urllib.parse.unquote(path[len("/api/routes/"):])
                return {"ok": True, **scanner.route_detail(store, route_id)}
            if path == "/api/missing":
                return {"ok": True, "missing": scanner.build_overview(store)["missing"]}
            if path == "/api/scanner/routes":
                root = store.get_setting("railworks_root", "")
                status = config.inspect_railworks(root)
                routes_out = []
                if status["valid"]:
                    scans = store.list_scans()
                    for route in native_scanner.list_routes(root):
                        route_scans = [s for s in scans if s["route_id"].casefold() == route.route_id.casefold()]
                        routes_out.append({
                            "route_id": route.route_id,
                            "name": route.name,
                            "scenarios": route.scenarios,
                            "scanned": bool(route_scans),
                            "scan_count": len(route_scans),
                            "last_scan": max((s["scanned_at"] for s in route_scans), default=""),
                        })
                return {
                    "ok": True, "root_status": status, "routes": routes_out,
                    "serz_available": bool(native_scanner.find_serz(root)) if status["valid"] else False,
                }
            if path.startswith("/api/scanner/jobs/"):
                job_id = path.rsplit("/", 1)[1]
                with self.server.jobs_lock:
                    job = self.server.jobs.get(job_id)
                    if job is None:
                        raise ApiError("Scan job not found", 404)
                    return {"ok": True, "job": _job_snapshot(job)}
            if path == "/api/keys":
                return {"ok": True, "keys": [{k: v for k, v in row.items() if k != "value"} for row in store.list_keys()]}
            if path.startswith("/api/keys/"):
                row = store.get_key(int(path.rsplit("/", 1)[1]))
                if row is None:
                    raise ApiError("Key not found", 404)
                return {"ok": True, "value": row["value"]}
            if path == "/api/updates":
                return {"ok": True, "updates": store.list_updates()}
            if path == "/api/activity":
                return {"ok": True, "activity": store.recent_activity(200)}
            if path == "/api/export":
                return {"ok": True, "export": _export(store, False)}
            if path == "/api/registry/status":
                root = (query.get("root") or [""])[0].strip()
                if not root:
                    root = store.get_setting("railworks_root", "")
                return {"ok": True, **registry.status(root)}
            if path == "/api/health":
                return {"ok": True, "version": APP_VERSION, "db": str(store.path)}
            raise ApiError("Unknown API endpoint", 404)

        self._with_store(handle)

    def _cancel_scan_job(self, job_id: str) -> dict:
        """Request cancellation of a running scan; no-op for terminal jobs."""
        with self.server.jobs_lock:
            job = self.server.jobs.get(job_id)
            if job is None:
                raise ApiError("Scan job not found", 404)
            if job.get("state") == "running":
                job["cancel_requested"] = True
                job["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            return {"ok": True, "job": _job_snapshot(job)}

    # -- POST -------------------------------------------------------------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == LEGACY_HUB_UPLOAD:
            # Preserve a useful response for old local clients without reading
            # their body or touching a file, database, or remote Hub.
            self.close_connection = True
            if not self._local_allowed():
                self._send_json({"ok": False, "error": "Use the local app to access the API."}, 403)
                return
            self._send_json({
                "ok": False,
                "error": "Uploading package files by path is no longer supported. "
                         "Open Installed Mods, select a tracked mod, and use Upload to Hub to review and confirm.",
            }, 400)
            return
        if path == "/api/registry/register":
            self._handle_registry_register()
            return
        if path == "/api/hub/install":
            self._handle_hub_install()
            return
        if path == "/api/diagnostics":
            self._handle_diagnostics()
            return

        def handle(store: Store):
            if path in (TRACKED_HUB_PREVIEW, TRACKED_HUB_UPLOAD, TRACKED_HUB_FILES):
                try:
                    body = self._read_json(max_bytes=TRACKED_REQUEST_MAX_BYTES)
                except (ApiError, ValueError, RecursionError) as exc:
                    status = exc.status if isinstance(exc, ApiError) else 400
                    raise ApiError("Invalid tracked publishing request.", status) from None
                if path == TRACKED_HUB_PREVIEW:
                    if body.keys() - {"mod_id"}:
                        raise ApiError("Tracked upload review accepts only an Installed Mods selection.")
                    return self._tracked_upload_preview(store, body)
                if path == TRACKED_HUB_FILES:
                    if body.keys() - {"review_id", "offset"}:
                        raise ApiError("Tracked file paging accepts only a review and offset. Review the mod again.")
                    return self._tracked_upload_files(store, body)
                if body.keys() - {"review_id", "confirm_rights"}:
                    raise ApiError("Review a tracked mod in Installed Mods and confirm redistribution to upload.")
                return self._tracked_upload(store, body)
            body = self._read_json()
            if path == "/api/install/preview":
                return self._preview_install(store, body)
            if path == "/api/hub/test":
                return _hub_test(store)
            if path == "/api/localisation/parse":
                return _localisation_parse(body)
            if path == "/api/install/commit":
                return self._commit_install(store, body)
            if path == "/api/install/discard":
                return self._discard_install(body)
            if path.startswith("/api/mods/") and path.endswith("/uninstall"):
                mod_id = int(path.strip("/").split("/")[2])
                result = uninstall(store, mod_id, force=bool(body.get("force")))
                return {"ok": True, "result": result}
            if path.startswith("/api/mods/") and path.endswith("/verify"):
                mod_id = int(path.strip("/").split("/")[2])
                result = verify_mod(store, mod_id)
                if result["missing"] or result["modified"]:
                    store.update_mod(mod_id, status="partial")
                store.log("verify", f"mod {mod_id}: {result['ok']} ok, {result['missing']} missing, {result['modified']} modified")
                return {"ok": True, "result": result}
            if path.startswith("/api/mods/") and path.endswith("/key"):
                mod_id = int(path.strip("/").split("/")[2])
                key_id = body.get("key_id")
                store.update_mod(mod_id, key_id=int(key_id) if key_id else None)
                return {"ok": True}
            if path.startswith("/api/mods/") and path.endswith("/notes"):
                mod_id = int(path.strip("/").split("/")[2])
                store.update_mod(mod_id, notes=str(body.get("notes") or ""))
                return {"ok": True}
            if path == "/api/library/scan":
                match_mode = str(body.get("match_mode") or "content")
                if match_mode not in ("content", "structure"):
                    raise ApiError("match_mode must be content or structure")
                return {"ok": True, "result": library.discover(
                    store, adopt=bool(body.get("adopt", True)),
                    match_mode=match_mode, owned=bool(body.get("owned", False)),
                )}
            if path == "/api/library/provide":
                asset = str(body.get("asset_path") or "")
                if not asset:
                    raise ApiError("Missing asset_path")
                roots = config.parse_library_roots(store.get_setting("library_roots", "[]"))
                warnings = [f"Library root unavailable: {root}" for root in roots if not Path(root).expanduser().is_dir()]
                return {"ok": True, "providers": scanner.find_library_providers(store, asset), "warnings": warnings}
            if path == "/api/keys":
                label = str(body.get("label") or "").strip()
                value = str(body.get("value") or "").strip()
                if not value:
                    raise ApiError("Key value is required")
                key_id = store.add_key(label or "key", value, str(body.get("section") or ""), str(body.get("note") or ""))
                store.log("keys.add", f"Added key entry '{label or 'key'}'")
                return {"ok": True, "key_id": key_id}
            if path == "/api/keys/import":
                result = keys_mod.import_key_file(store, str(body.get("path") or ""))
                return {"ok": True, **result}
            if path.startswith("/api/scanner/jobs/"):
                parts = [part for part in path.split("/") if part]
                if len(parts) == 5 and parts[:3] == ["api", "scanner", "jobs"] and parts[4] == "cancel":
                    return self._cancel_scan_job(parts[3])
                raise ApiError("Unknown API endpoint", 404)
            if path == "/api/scanner/run":
                root = store.get_setting("railworks_root", "")
                status = config.inspect_railworks(root)
                if not status["valid"]:
                    raise ApiError("RailWorks folder is not valid yet: " + status["message"])
                route_ids = body.get("route_ids")
                if route_ids is not None:
                    if not isinstance(route_ids, list):
                        raise ApiError("route_ids must be a list")
                    route_ids = [str(r).strip() for r in route_ids if str(r).strip()]
                    if not route_ids:
                        raise ApiError("Select at least one route, or omit route_ids to scan all routes.")
                raw_include = body.get("include_scenarios", True)
                if not isinstance(raw_include, bool):
                    raise ApiError("include_scenarios must be true or false")
                job_id = _start_scan_job(self.server, root, route_ids, raw_include)
                return {"ok": True, "job_id": job_id}
            if path == "/api/scanner/import":
                path_value = str(body.get("path") or store.get_setting("scanner_state_path", "") or config.default_scanner_state_path())
                result = scanner.import_scanner_state(store, path_value)
                return {"ok": True, **result}
            if path == "/api/settings":
                warnings: list[str] = []
                hub_clear = False
                if "hub_token_clear" in body:
                    if type(body.get("hub_token_clear")) is not bool:
                        raise ApiError("hub_token_clear must be true or false.")
                    hub_clear = bool(body["hub_token_clear"])
                new_hub_token = ""
                if "hub_token" in body:
                    raw_token = body["hub_token"]
                    if raw_token is None:
                        raw_token = ""
                    if not isinstance(raw_token, str):
                        raise ApiError("hub_token must be text.")
                    new_hub_token = raw_token.strip()
                    if len(new_hub_token) > 4096 or any(
                        ord(ch) < 0x21 or ord(ch) > 0x7E for ch in new_hub_token
                    ):
                        raise ApiError("hub_token contains invalid characters.")
                if hub_clear and new_hub_token:
                    raise ApiError("Provide either a new hub token or hub_token_clear, not both.")
                if "hub_url" in body:
                    raw_url = body["hub_url"]
                    if raw_url is None:
                        raw_url = ""
                    if not isinstance(raw_url, str):
                        raise ApiError("hub_url must be text.")
                    body["hub_url"] = raw_url.strip()
                if "railworks_root" in body:
                    with self.server.jobs_lock:
                        if any(j.get("state") == "running" for j in self.server.jobs.values()):
                            raise ApiError("A scan is running. Wait for it to finish before changing RailWorks.", 409)
                    new = config.resolve_railworks_root(str(body["railworks_root"]))
                    old = store.get_setting("railworks_root", "")
                    if old and os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(new)):
                        if store.list_mods() or store.list_scans():
                            warnings.append(
                                "RailWorks folder changed while mods/scans are recorded. "
                                "Tracked paths are relative to the new folder; verify each mod."
                            )
                    body["railworks_root"] = str(Path(new)) if new else ""
                for key, value in body.items():
                    if key not in SETTINGS_KEYS:
                        continue
                    if key == "hub_token":
                        continue
                    if key == "hub_url":
                        if value:
                            try:
                                value = hub_mod.validate_base_url(value)
                            except ValueError as exc:
                                raise ApiError(str(exc))
                        if value != store.get_setting("hub_url", ""):
                            self.server.tracked_reviews.clear()
                        store.set_setting(key, value)
                    elif key == "library_roots":
                        roots = config.parse_library_roots(value)
                        for root in roots:
                            if not Path(root).is_dir():
                                warnings.append(f"Library root does not exist: {root}")
                        store.set_setting(key, json.dumps(roots, ensure_ascii=False))
                    elif key in ("max_retries", "retry_delay", "exe_timeout"):
                        try:
                            number = int(value)
                        except (TypeError, ValueError):
                            raise ApiError(f"{key} must be a whole number")
                        store.set_setting(key, str(number))
                    else:
                        if key == "railworks_root" and value != store.get_setting("railworks_root", ""):
                            self.server.tracked_reviews.clear()
                        store.set_setting(key, str(value))
                if new_hub_token:
                    if new_hub_token != store.get_setting("hub_token", ""):
                        self.server.tracked_reviews.clear()
                    store.set_setting("hub_token", new_hub_token)
                elif hub_clear:
                    self.server.tracked_reviews.clear()
                    store.set_setting("hub_token", "")
                if "railworks_root" in body:
                    status = config.inspect_railworks(store.get_setting("railworks_root", ""))
                    if not status["valid"]:
                        warnings.append(status["message"])
                    scanner.ArchiveIndex.invalidate()
                store.log("settings.update", ", ".join(sorted(
                    k for k in body if k in SETTINGS_KEYS or k == "hub_token_clear"
                )))
                return {"ok": True, "warnings": warnings, "config": _settings_public(store)}
            if path == "/api/updates/check":
                result = updates.check(store, str(body.get("manifest_path") or ""))
                return {"ok": True, **result}
            if path == "/api/fresh/reset":
                confirm = body.get("confirm")
                if not isinstance(confirm, str) or confirm != "FRESH":
                    raise ApiError("Type FRESH exactly to confirm the reset.")
                keep_settings = body.get("keep_settings")
                keep_keys = body.get("keep_keys")
                if type(keep_settings) is not bool or type(keep_keys) is not bool:
                    raise ApiError("keep_settings and keep_keys must be true or false.")
                if self.server.registry_in_flight:
                    raise ApiError(
                        "A registry update is waiting for Windows. Finish that prompt before resetting.", 409,
                    )
                if self.server.hub_install_in_flight:
                    raise ApiError(
                        "A hub install is running. Wait for it to finish before resetting.", 409,
                    )
                with self.server.jobs_lock:
                    if any(j.get("state") == "running" for j in self.server.jobs.values()):
                        raise ApiError("A scan is running. Wait for it to finish before resetting.", 409)
                result = fresh.reset(store, keep_settings=keep_settings, keep_keys=keep_keys)
                self.server.install_previews.clear()
                self.server.tracked_reviews.clear()
                return result
            if path == "/api/browse":
                kind = str(body.get("kind") or "file")
                return {"ok": True, ("paths" if kind == "files" else "path"): _browse_dialog(kind)}
            raise ApiError("Unknown API endpoint", 404)

        self._with_store(handle)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        def handle(store: Store):
            if path.startswith("/api/keys/"):
                key_id = int(path.strip("/").split("/")[2])
                store.delete_key(key_id)
                return {"ok": True}
            raise ApiError("Unknown API endpoint", 404)

        self._with_store(handle)


class ModManagerServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, db_path: str):
        super().__init__(address, Handler)
        self.db_path = db_path
        self.operation_lock = threading.RLock()
        self.diagnostics = Diagnostics()
        # Preview mutations are serialized by the local API's operation lock.
        self.install_previews: dict[str, _InstallPreview] = {}
        self.tracked_reviews: dict[str, _TrackedReview] = {}
        self.jobs: dict[str, dict] = {}
        self.jobs_lock = threading.RLock()
        self.registry_lock = threading.Lock()
        self.registry_in_flight = False
        self.hub_install_lock = threading.Lock()
        self.hub_install_in_flight = False


def serve(port: int = 8765, host: str = "127.0.0.1", db_path: str | None = None) -> ModManagerServer:
    if host != "127.0.0.1":
        raise ValueError("Only the loopback address 127.0.0.1 is supported.")
    db_path = db_path or str(config.db_path())
    Store(db_path).close()
    return ModManagerServer((host, port), db_path)
