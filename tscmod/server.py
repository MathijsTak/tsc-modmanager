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
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, fresh, keys as keys_mod, library, native_scanner, registry, scanner, updates
from .installer import analyze, commit, discard_plan, sha256_file, uninstall, verify_mod
from .store import Store

APP_VERSION = "0.5.0"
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
    settings = store.all_settings()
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
                    ("JSON manifest", "*.json"),
                    ("Text key files", "*.txt *.ini *.cfg *.keys"),
                    ("All files", "*.*"),
                ],
            )
        root.destroy()
        return path or ""
    except Exception as exc:
        raise ApiError(f"Could not open the file dialog: {exc}", 500)


def _job_snapshot(job: dict) -> dict:
    snapshot = dict(job)
    snapshot["progress"] = dict(job.get("progress") or {})
    if snapshot.get("result"):
        snapshot["result"] = dict(snapshot["result"])
    return snapshot


def _start_scan_job(server, root: str, route_ids, include_scenarios: bool) -> str:
    with server.jobs_lock:
        running = [j for j in server.jobs.values() if j.get("state") == "running"]
        if running:
            raise ApiError("A scan is already running. Wait for it to finish.", 409)
        job_id = uuid.uuid4().hex[:12]
        job = {
            "id": job_id,
            "state": "running",
            "progress": {"current": 0, "total": 0, "label": "Starting scanner…"},
            "result": None,
            "error": None,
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
            set_job(state="done", result=result, progress={
                "current": result["routes"] + result["scenarios"],
                "total": result["routes"] + result["scenarios"],
                "label": "Scan complete",
            })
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
                    "fresh_start": fresh.is_fresh(store),
                    "checklist": fresh.checklist(store),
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

    # -- POST -------------------------------------------------------------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/registry/register":
            self._handle_registry_register()
            return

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
                if body.get("password"):
                    overrides["password"] = str(body["password"])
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
                    if key == "library_roots":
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
                        store.set_setting(key, str(value))
                if "railworks_root" in body:
                    status = config.inspect_railworks(store.get_setting("railworks_root", ""))
                    if not status["valid"]:
                        warnings.append(status["message"])
                    scanner.ArchiveIndex.invalidate()
                store.log("settings.update", ", ".join(sorted(k for k in body if k in SETTINGS_KEYS)))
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
                with self.server.jobs_lock:
                    if any(j.get("state") == "running" for j in self.server.jobs.values()):
                        raise ApiError("A scan is running. Wait for it to finish before resetting.", 409)
                return fresh.reset(
                    store, keep_settings=keep_settings, keep_keys=keep_keys,
                )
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
        self.jobs: dict[str, dict] = {}
        self.jobs_lock = threading.RLock()
        self.registry_lock = threading.Lock()
        self.registry_in_flight = False


def serve(port: int = 8765, host: str = "127.0.0.1", db_path: str | None = None) -> ModManagerServer:
    if host != "127.0.0.1":
        raise ValueError("Only the loopback address 127.0.0.1 is supported.")
    db_path = db_path or str(config.db_path())
    Store(db_path).close()
    return ModManagerServer((host, port), db_path)
