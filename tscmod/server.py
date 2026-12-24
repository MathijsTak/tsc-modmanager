"""Local HTTP server + JSON API for the TSC Mod Manager GUI."""
from __future__ import annotations

import json
import mimetypes
import os
import posixpath
import time
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, keys as keys_mod, library, scanner, updates
from .installer import analyze, commit, discard_plan, sha256_file, uninstall, verify_mod
from .store import Store

APP_VERSION = "0.1.0"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
SETTINGS_KEYS = {
    "railworks_root", "library_roots", "max_retries", "retry_delay",
    "sevenzip_path", "keys_file", "scanner_state_path",
    "trash_on_uninstall", "exe_timeout", "overwrite_on_install",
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
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _summary(store, overview: dict | None = None) -> dict:
    root = store.get_setting("railworks_root", "")
    overview = overview or scanner.build_overview(store, root)
    active_mods = [m for m in overview["mods"] if m["status"] not in ("removed", "uninstalled")]
    updates_list = store.list_updates()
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
        "root_available": overview["root_available"],
    }


def _settings_public(store) -> dict:
    settings = store.all_settings()
    sevenzip = config.find_sevenzip(store)
    scanner_path = settings.get("scanner_state_path") or config.default_scanner_state_path()
    return {
        "settings": settings,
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
        "settings": store.all_settings(),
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


def _browse_dialog(kind: str) -> str:
    try:
        import tkinter
        from tkinter import filedialog
    except Exception as exc:  # tkinter not installed (headless host)
        raise ApiError(f"Native file dialog is unavailable on this host ({exc}). Type the path instead.", 501)
    try:
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "dir":
            path = filedialog.askdirectory(title="Select folder", mustexist=True)
        else:
            path = filedialog.askopenfilename(
                title="Select mod package",
                filetypes=[
                    ("TSC packages", "*.zip *.rwp *.rdp *.rpk *.exe *.7z *.rar"),
                    ("All files", "*.*"),
                ],
            )
        root.destroy()
        return path or ""
    except Exception as exc:
        raise ApiError(f"Could not open the file dialog: {exc}", 500)


class Handler(BaseHTTPRequestHandler):
    server_version = "TscModManager/" + APP_VERSION

    def log_message(self, fmt, *args):  # quieter console
        if os.environ.get("TSCMM_VERBOSE"):
            super().log_message(fmt, *args)

    # -- helpers ----------------------------------------------------------
    @property
    def store(self) -> Store:
        store = Store(self.server.db_path)
        return store

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise ApiError("Expected application/json", 415)
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0:
            raise ApiError("Invalid Content-Length")
        if length > 20 * 1024 * 1024:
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

    def _with_store(self, callback):
        expected = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != expected or self.headers.get("X-TSC-Local") != "1"
            or self.headers.get("Origin") not in (None, f"http://{expected}")
            or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self._send_json({"ok": False, "error": "Use the local app to access the API."}, 403)
            return
        with self.server.operation_lock:
            self._run_with_store(callback)

    def _run_with_store(self, callback):
        store = self.store
        try:
            result = callback(store)
            self._send_json(result if isinstance(result, dict) else {"ok": True, "data": result})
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

        def handle(store: Store):
            if path == "/api/state":
                overview = scanner.build_overview(store)
                return {
                    "ok": True,
                    "summary": _summary(store, overview),
                    "config": _settings_public(store),
                    "activity": store.recent_activity(25),
                    "mods": [
                        {k: m[k] for k in ("id", "name", "provider", "product", "version", "status",
                                           "category", "tracked_files", "dependents_count", "missing_refs")}
                        for m in overview["mods"]
                    ],
                }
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
            if path == "/api/health":
                return {"ok": True, "version": APP_VERSION, "db": str(store.path)}
            raise ApiError("Unknown API endpoint", 404)

        self._with_store(handle)

    # -- POST -------------------------------------------------------------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        def handle(store: Store):
            body = self._read_json()
            if path == "/api/install/preview":
                source = str(body.get("source") or "").strip().strip('"')
                if not source:
                    raise ApiError("No source path given")
                expected_hash = str(body.get("expected_sha256") or "").lower()
                overrides = dict(body.get("overrides") or {})
                if body.get("update_mod_id"):
                    overrides["update_mod_id"] = int(body["update_mod_id"])
                plan = analyze(store, source, overrides=overrides)
                if expected_hash and plan["source_sha256"].lower() != expected_hash:
                    discard_plan(plan["token"])
                    raise ApiError("Selected package does not match the manifest checksum.")
                return {"ok": True, "plan": plan}
            if path == "/api/install/commit":
                token = str(body.get("token") or "")
                if not token:
                    raise ApiError("Missing plan token")
                result = commit(store, token, body)
                return {"ok": True, "result": result}
            if path == "/api/install/discard":
                discard_plan(str(body.get("token") or ""))
                return {"ok": True}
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
                return {"ok": True, "result": library.discover(store, adopt=bool(body.get("adopt", True)))}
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
            if path == "/api/scanner/import":
                path_value = str(body.get("path") or store.get_setting("scanner_state_path", "") or config.default_scanner_state_path())
                result = scanner.import_scanner_state(store, path_value)
                return {"ok": True, **result}
            if path == "/api/settings":
                warnings: list[str] = []
                if "railworks_root" in body:
                    new = str(body["railworks_root"]).strip().strip('"')
                    old = store.get_setting("railworks_root", "")
                    if old and os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(new)):
                        if store.list_mods() or store.list_scans():
                            raise ApiError("This database is tied to the current RailWorks folder. Use --data for another installation.")
                    body["railworks_root"] = new
                for key, value in body.items():
                    if key not in SETTINGS_KEYS:
                        continue
                    if key == "library_roots":
                        roots = config.parse_library_roots(value)
                        for root in roots:
                            if not Path(root).is_dir():
                                warnings.append(f"Library root does not exist: {root}")
                        store.set_setting(key, json.dumps(roots, ensure_ascii=False))
                    else:
                        store.set_setting(key, str(value))
                if "railworks_root" in body:
                    new_root = str(body["railworks_root"]).strip().strip('"')
                    if new_root and not (Path(new_root) / "Assets").is_dir():
                        warnings.append("The RailWorks root has no Assets folder — is it the right path?")
                    scanner.ArchiveIndex.invalidate()
                store.log("settings.update", ", ".join(sorted(k for k in body if k in SETTINGS_KEYS)))
                return {"ok": True, "warnings": warnings, "config": _settings_public(store)}
            if path == "/api/updates/check":
                result = updates.check(store, str(body.get("manifest_path") or ""))
                return {"ok": True, **result}
            if path == "/api/browse":
                path_value = _browse_dialog(str(body.get("kind") or "file"))
                return {"ok": True, "path": path_value}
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


def serve(port: int = 8765, host: str = "127.0.0.1", db_path: str | None = None) -> ModManagerServer:
    if host != "127.0.0.1":
        raise ValueError("Only the loopback address 127.0.0.1 is supported.")
    db_path = db_path or str(config.db_path())
    Store(db_path).close()
    return ModManagerServer((host, port), db_path)
