"""Standalone HTTP server for the TSC Mod Manager central hub.

Run with ``python -m hub.server``. Configuration comes from the environment:

``TSCMM_HUB_TOKEN``         required bearer secret, at least 16 characters
``TSCMM_HUB_DATA_DIR``      data directory (default ``/data``)
``TSCMM_HUB_MAX_UPLOAD_MB`` upload cap in MB (default ``2048``)
``TSCMM_HUB_HOST``          bind address (default ``0.0.0.0``)
``TSCMM_HUB_PORT``          bind port (default ``8080``)

Only the standard library, :mod:`hub.store` and the shared localisation parser
are used. The token is accepted only in the ``Authorization`` header and is
never written to responses, logs or error messages.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import DEFAULT_DATA_DIR, DEFAULT_MAX_UPLOAD_MB, HUB_VERSION, MIN_TOKEN_LENGTH
from .store import HubError, HubStore

LOGGER = logging.getLogger("tscmod.hub")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_JSON_BYTES = 1024 * 1024
STREAM_CHUNK = 1024 * 1024
MAX_PATH_LENGTH = 4096
RESERVATION_SWEEP_SECONDS = 60 * 60
UPLOAD_IDLE_TIMEOUT_SECONDS = 5 * 60

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


class ConfigError(Exception):
    """Plain startup configuration error that never contains a secret."""


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, headers: dict | None = None, close: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.headers = headers or {}
        self.close = close


def _validate_token(token) -> str:
    if not isinstance(token, str) or not token:
        raise ConfigError("TSCMM_HUB_TOKEN is required and must be at least 16 characters")
    if token.strip().lower().startswith("replace-with"):
        raise ConfigError(
            "TSCMM_HUB_TOKEN is still the placeholder from hub/.env.example; "
            "generate a real token with openssl rand -hex 32"
        )
    if len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError("TSCMM_HUB_TOKEN must be at least 16 characters")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in token):
        raise ConfigError("TSCMM_HUB_TOKEN must not contain whitespace or control characters")
    return token


def _resolve_max_upload_mb(value) -> int:
    if value is None:
        raw = os.environ.get("TSCMM_HUB_MAX_UPLOAD_MB")
        if raw is None or raw.strip() == "":
            value = DEFAULT_MAX_UPLOAD_MB
        else:
            try:
                value = int(raw.strip())
            except ValueError as exc:
                raise ConfigError("TSCMM_HUB_MAX_UPLOAD_MB must be a positive integer") from exc
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError("TSCMM_HUB_MAX_UPLOAD_MB must be a positive integer")
    return value


def _resolve_port(value) -> int:
    if value is None:
        raw = os.environ.get("TSCMM_HUB_PORT")
        if raw is None or raw.strip() == "":
            value = 8080
        else:
            try:
                value = int(raw.strip())
            except ValueError as exc:
                raise ConfigError("TSCMM_HUB_PORT must be an integer between 0 and 65535") from exc
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 65535):
        raise ConfigError("TSCMM_HUB_PORT must be an integer between 0 and 65535")
    return value


class HubServer(ThreadingHTTPServer):
    """Threaded HTTP server bound to a :class:`HubStore`."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, token: str, store: HubStore, max_upload_bytes: int | None = None):
        self.token = token
        self.store = store
        self.max_upload_bytes = int(max_upload_bytes or store.max_upload_bytes)
        self.version = HUB_VERSION
        self._closed = False
        super().__init__(server_address, HubHandler)
        self._next_reservation_sweep = time.monotonic() + RESERVATION_SWEEP_SECONDS

    def service_actions(self) -> None:
        """Sweep hourly from the server loop, including when no requests arrive."""
        now = time.monotonic()
        if now >= self._next_reservation_sweep:
            self._next_reservation_sweep = now + RESERVATION_SWEEP_SECONDS
            try:
                self.store.expire_stale_reservations()
            except Exception as exc:
                LOGGER.error("reservation cleanup failed: %s", type(exc).__name__)

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            if not self._closed:
                self._closed = True
                self.store.close()


def create_server(
    host: str | None = None,
    port: int | None = None,
    data_dir: str | None = None,
    token: str | None = None,
    max_upload_mb: int | None = None,
) -> HubServer:
    """Validate configuration and return a bound (not yet serving) hub server.

    Passing ``port=0`` binds an ephemeral port, which tests use. ``token=None``
    reads ``TSCMM_HUB_TOKEN``; an empty token from either source is refused.
    """
    host = host if host is not None else (os.environ.get("TSCMM_HUB_HOST") or "0.0.0.0")
    if not isinstance(host, str) or not host.strip():
        raise ConfigError("Bind host must be a non-empty string")
    if port is None:
        port = _resolve_port(None)
    if isinstance(port, bool) or not isinstance(port, int) or not (0 <= port <= 65535):
        raise ConfigError("Bind port must be an integer between 0 and 65535")
    if data_dir is None:
        data_dir = os.environ.get("TSCMM_HUB_DATA_DIR") or DEFAULT_DATA_DIR
    if token is None:
        token = os.environ.get("TSCMM_HUB_TOKEN", "")
    token = _validate_token(token)
    max_mb = _resolve_max_upload_mb(max_upload_mb)

    try:
        store = HubStore(data_dir, max_upload_mb=max_mb)
    except HubError as exc:
        raise ConfigError(exc.message) from exc

    try:
        server = HubServer((host, port), token, store, max_upload_bytes=store.max_upload_bytes)
    except OSError as exc:
        store.close()
        raise ConfigError(f"Could not bind the hub server: {exc.strerror or 'bind failed'}") from exc
    return server


# Friendly aliases for callers that use the local server's naming.
make_server = create_server


def serve(
    host: str | None = None,
    port: int | None = None,
    data_dir: str | None = None,
    token: str | None = None,
    max_upload_mb: int | None = None,
) -> HubServer:
    """Create and return a bound hub server (call ``serve_forever`` yourself)."""
    return create_server(
        host=host, port=port, data_dir=data_dir, token=token, max_upload_mb=max_upload_mb
    )


def _has_bad_path(path: str) -> bool:
    if not path or len(path) > MAX_PATH_LENGTH:
        return True
    for ch in path:
        if ch == "\\" or ord(ch) < 0x20 or ord(ch) == 0x7F:
            return True
    for segment in path.split("/"):
        if segment in ("..", "."):
            return True
    return False


def _safe_disposition(filename: str) -> str:
    ascii_name = "".join(ch for ch in filename if 0x20 <= ord(ch) < 0x7F and ch not in '"\\;')
    ascii_name = ascii_name.strip() or "package"
    value = f'attachment; filename="{ascii_name}"'
    if ascii_name != filename:
        value += f"; filename*=UTF-8''{urllib.parse.quote(filename, safe='')}"
    return value


class HubHandler(BaseHTTPRequestHandler):
    server_version = f"TSCModHub/{HUB_VERSION}"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    server: HubServer  # type: ignore[assignment]

    # -- logging -----------------------------------------------------------

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        """Never log headers, query strings or handler arguments (which may hold secrets)."""
        if not LOGGER.isEnabledFor(logging.INFO):
            return
        method = getattr(self, "command", None) or "-"
        raw_path = getattr(self, "path", None) or "/"
        path_only = raw_path.split("?", 1)[0][:200]
        path_only = "".join(ch for ch in path_only if ch.isprintable())
        try:
            LOGGER.info("%s %s", method, path_only)
        except Exception:
            pass

    def log_error(self, format, *args):  # noqa: A002 - stdlib signature
        # Deliberately drop format/args: they can include request lines or paths.
        self.log_message(format, *args)

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # -- response helpers --------------------------------------------------

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.send_header("Strict-Transport-Security", "max-age=31536000")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_response(self, code, message=None):
        self._response_started = True
        super().send_response(code, message)

    def _send_json(self, payload: dict, status: int = 200, headers: dict | None = None):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _send_error_json(self, message: str, status: int, headers: dict | None = None):
        if getattr(self, "_response_started", False):
            self.close_connection = True
            return
        self._send_json({"ok": False, "error": message}, status, headers)

    # -- entry points ------------------------------------------------------

    def do_GET(self):  # noqa: N802 - stdlib naming
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self):  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self):  # noqa: N802
        self._dispatch("DELETE")

    def do_PATCH(self):  # noqa: N802
        self._dispatch("PATCH")

    def do_OPTIONS(self):  # noqa: N802
        self._dispatch("OPTIONS")

    def _dispatch(self, method: str):
        self._response_started = False
        self._body_consumed = False
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path or "/"
            if _has_bad_path(path):
                raise ApiError("Not found", 404)
            if path == "/healthz":
                if method != "GET":
                    raise ApiError("Method not allowed", 405, {"Allow": "GET"})
                self._send_json({"ok": True}, 200)
                return
            if path == "/api" or path.startswith("/api/"):
                self._require_auth()
                self._route_api(method, path)
                return
            self._route_static(method, path)
        except ApiError as exc:
            self._send_api_error(exc)
        except HubError as exc:
            self._send_api_error(ApiError(exc.message, exc.status))
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:  # never leak paths, tokens or tracebacks
            LOGGER.error("request failed: %s", type(exc).__name__)
            self.close_connection = True
            self._send_error_json("Internal server error", 500)
        finally:
            # A client or proxy that reuses this connection must not have to
            # parse an unread request body as the next request line.
            if self._has_unread_body():
                self.close_connection = True

    # -- request body / early error hygiene ---------------------------------

    def _has_unread_body(self) -> bool:
        if getattr(self, "_body_consumed", False):
            return False
        if self.headers.get("Transfer-Encoding"):
            return True
        header = self.headers.get("Content-Length")
        if header is None:
            return False
        try:
            return int(header) > 0
        except (TypeError, ValueError):
            return True

    def _send_api_error(self, exc: ApiError) -> None:
        close = bool(exc.close) or self._has_unread_body()
        headers = dict(exc.headers or {})
        if close:
            self.close_connection = True
            headers["Connection"] = "close"
        self._send_error_json(exc.message, exc.status, headers)

    # -- auth --------------------------------------------------------------

    def _require_auth(self) -> None:
        header = self.headers.get("Authorization")
        if not isinstance(header, str):
            raise ApiError("Unauthorized", 401, {"WWW-Authenticate": 'Bearer realm="tscmod-hub"'})
        scheme, sep, value = header.partition(" ")
        if not sep or scheme.lower() != "bearer":
            raise ApiError("Unauthorized", 401, {"WWW-Authenticate": 'Bearer realm="tscmod-hub"'})
        provided = value.strip().encode("utf-8", "replace")
        expected = self.server.token.encode("utf-8")
        if not hmac.compare_digest(provided, expected):
            raise ApiError("Unauthorized", 401, {"WWW-Authenticate": 'Bearer realm="tscmod-hub"'})

    # -- routing -----------------------------------------------------------

    def _route_api(self, method: str, path: str) -> None:
        decoded = urllib.parse.unquote(path)
        stripped = decoded.strip("/")
        parts = stripped.split("/") if stripped else []
        if any(part == "" for part in parts):
            raise ApiError("Not found", 404)

        if parts == ["api", "health"]:
            self._require_method(method, "GET")
            mods, packages = self.server.store.counts()
            self._send_json(
                {"ok": True, "version": HUB_VERSION, "mods": mods, "packages": packages}, 200
            )
            return

        if parts == ["api", "mods"]:
            if method == "GET":
                self._handle_list_mods()
                return
            if method == "POST":
                self._handle_create_mod()
                return
            raise ApiError("Method not allowed", 405, {"Allow": "GET, POST"})

        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "mods":
            ref = parts[2]
            if len(parts) == 3:
                self._require_method(method, "GET")
                self._handle_get_mod(ref)
                return
            if len(parts) == 4 and parts[3] == "package":
                if method == "PUT":
                    self._handle_upload_package(ref)
                    return
                if method == "GET":
                    self._handle_download_package(ref)
                    return
                raise ApiError("Method not allowed", 405, {"Allow": "GET, PUT"})
            if len(parts) == 4 and parts[3] == "plan":
                self._require_method(method, "GET")
                plan = self.server.store.plan(ref)
                self._send_json({"ok": True, **plan}, 200)
                return

        raise ApiError("Not found", 404)

    def _require_method(self, method: str, expected: str) -> None:
        if method != expected:
            raise ApiError("Method not allowed", 405, {"Allow": expected})

    def _read_json(self) -> dict:
        header = self.headers.get("Content-Length")
        if header is None:
            raise ApiError("Content-Length required", 411, close=True)
        try:
            length = int(header)
        except (TypeError, ValueError) as exc:
            raise ApiError("Invalid Content-Length", 400, close=True) from exc
        if length < 0:
            raise ApiError("Invalid Content-Length", 400, close=True)
        if length > MAX_JSON_BYTES:
            raise ApiError("Request body too large", 413, close=True)
        data = self.rfile.read(length) if length else b""
        self._body_consumed = True
        if len(data) != length:
            raise ApiError("Incomplete request body", 400, close=True)
        if not data:
            return {}
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("Invalid JSON body", 400) from exc
        if not isinstance(payload, dict):
            raise ApiError("JSON object required", 400)
        return payload

    # -- mod handlers ------------------------------------------------------

    def _handle_list_mods(self) -> None:
        self._send_json({"ok": True, "mods": self.server.store.list_mods()}, 200)

    def _handle_get_mod(self, ref: str) -> None:
        mod = self.server.store.get_mod(ref)
        if mod is None:
            raise ApiError("Mod not found", 404)
        self._send_json({"ok": True, **mod}, 200)

    def _handle_create_mod(self) -> None:
        payload = self._read_json()
        result = self.server.store.create_mod(payload)
        self._send_json(
            {
                "ok": True,
                "id": result["id"],
                "slug": result["slug"],
                "upload_url": result["upload_url"],
            },
            201,
        )

    def _handle_upload_package(self, ref: str) -> None:
        with self.server.store.package_upload(ref) as record:
            previous_timeout = self.connection.gettimeout()
            try:
                # A client that stops sending without disconnecting cannot pin
                # its reservation indefinitely.
                self.connection.settimeout(UPLOAD_IDLE_TIMEOUT_SECONDS)
                final = self._receive_upload_package(record)
            finally:
                self.connection.settimeout(previous_timeout)
        self._send_json({"ok": True, "mod": final}, 200)

    def _receive_upload_package(self, record) -> dict:
        header = self.headers.get("Content-Length")
        if header is None:
            raise ApiError("Content-Length required", 411, close=True)
        try:
            length = int(header)
        except (TypeError, ValueError) as exc:
            raise ApiError("Invalid Content-Length", 400, close=True) from exc
        if length < 0:
            raise ApiError("Invalid Content-Length", 400, close=True)
        if length > self.server.max_upload_bytes:
            raise ApiError("Package exceeds the upload limit", 413, close=True)
        if length != record["size_bytes"]:
            raise ApiError("Content-Length does not match the reserved size", 400, close=True)

        fd, temp_path = self.server.store.new_upload_temp()
        moved = False
        try:
            hasher = hashlib.sha256()
            remaining = length
            try:
                with os.fdopen(fd, "wb") as out:
                    fd = -1
                    while remaining > 0:
                        try:
                            chunk = self.rfile.read(min(STREAM_CHUNK, remaining))
                        except TimeoutError as exc:
                            raise ApiError("Upload timed out", 408, close=True) from exc
                        if not chunk:
                            raise ApiError("Incomplete request body", 400, close=True)
                        remaining -= len(chunk)
                        hasher.update(chunk)
                        out.write(chunk)
                    out.flush()
                    try:
                        os.fsync(out.fileno())
                    except OSError:
                        pass
            except ApiError:
                raise
            except OSError as exc:
                raise HubError("Could not store the package", 500) from exc

            self._body_consumed = True
            if remaining != 0:
                raise ApiError("Incomplete request body", 400, close=True)
            digest = hasher.hexdigest()
            if digest != record["sha256"]:
                raise ApiError("SHA-256 mismatch", 400)

            final = self.server.store.finalize_package(record["id"], temp_path, length, digest)
            moved = True
            return final
        finally:
            if fd != -1:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if not moved:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    def _handle_download_package(self, ref: str) -> None:
        row, package_path = self.server.store.package_file(ref)
        if package_path is None:
            raise ApiError("Package not available", 404)

        try:
            handle = open(package_path, "rb")
        except OSError as exc:
            raise ApiError("Package not available", 404) from exc

        with handle:
            try:
                size = os.fstat(handle.fileno()).st_size
            except OSError as exc:
                raise ApiError("Package not available", 404) from exc
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("X-Content-SHA256", row["sha256"])
            self.send_header("Content-Disposition", _safe_disposition(row["filename"]))
            self.end_headers()
            try:
                while True:
                    chunk = handle.read(STREAM_CHUNK)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    # -- static UI ---------------------------------------------------------

    def _route_static(self, method: str, path: str) -> None:
        if method != "GET":
            raise ApiError("Method not allowed", 405, {"Allow": "GET"})
        decoded = urllib.parse.unquote(path)
        if _has_bad_path(decoded):
            raise ApiError("Not found", 404)
        rel = "index.html" if decoded in ("", "/") else decoded.lstrip("/")
        if rel.endswith("/"):
            rel += "index.html"

        try:
            root = STATIC_DIR.resolve()
            candidate = (root / rel).resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            raise ApiError("Not found", 404)
        if not candidate.is_file():
            raise ApiError("Not found", 404)

        ctype = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        try:
            data = candidate.read_bytes()
        except OSError as exc:
            raise ApiError("Not found", 404) from exc

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hub.server", description="TSC Mod Manager hub")
    parser.add_argument("--host", default=None, help="bind address (default TSCMM_HUB_HOST or 0.0.0.0)")
    parser.add_argument("--port", default=None, help="bind port (default TSCMM_HUB_PORT or 8080)")
    parser.add_argument("--data-dir", default=None, help="data directory (default TSCMM_HUB_DATA_DIR or /data)")
    parser.add_argument(
        "--max-upload-mb", default=None, help="upload cap in MB (default TSCMM_HUB_MAX_UPLOAD_MB or 2048)"
    )
    args = parser.parse_args(argv)

    try:
        host = args.host if args.host is not None else (os.environ.get("TSCMM_HUB_HOST") or "0.0.0.0")
        try:
            port = _resolve_port(int(args.port) if args.port is not None else None)
        except (TypeError, ValueError) as exc:
            raise ConfigError("Bind port must be an integer between 0 and 65535") from exc
        max_mb = None
        if args.max_upload_mb is not None:
            try:
                max_mb = int(args.max_upload_mb)
            except (TypeError, ValueError) as exc:
                raise ConfigError("TSCMM_HUB_MAX_UPLOAD_MB must be a positive integer") from exc
        server = create_server(
            host=host,
            port=port,
            data_dir=args.data_dir,
            max_upload_mb=max_mb,
        )
    except (ConfigError, HubError) as exc:
        print(f"hub: {exc}", file=sys.stderr)
        return 2

    bound_host, bound_port = server.server_address[:2]
    print(f"hub: listening on http://{bound_host}:{bound_port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
