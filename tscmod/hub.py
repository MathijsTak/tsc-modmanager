"""Client for the optional central mod hub (stdlib only).

The hub is a separate, bearer-authenticated HTTP service.  This module only
knows how to talk to it: validate the base URL, attach the bearer token to
every request, cap JSON responses, stream package up/downloads with SHA-256
verification and refuse redirects that leave the hub's origin.

No token, key or credential value is ever placed in a URL, an error message
or a log line produced here.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_TIMEOUT = 15
MAX_JSON_BYTES = 8 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
PACKAGE_EXTS = (".zip", ".rwp", ".rpk", ".rdp", ".exe", ".7z", ".rar")
_MAX_URL_LENGTH = 2048
_MAX_TOKEN_LENGTH = 4096


class HubError(Exception):
    """A plain hub failure message.

    ``status`` is the HTTP status received from the hub, or ``None`` when the
    hub could not be reached or answered with something unusable.
    """

    def __init__(self, message: str, status: int | None = None):
        super().__init__(str(message))
        self.message = str(message)
        self.status = status

    def __str__(self) -> str:
        return self.message


def _origin(url: str) -> tuple[str, str, int]:
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    port = parts.port or (443 if scheme == "https" else 80)
    return (scheme, (parts.hostname or "").lower(), int(port))


def validate_base_url(url: str) -> str:
    """Return a normalised hub base URL, or raise ``ValueError``.

    Only http/https is accepted.  Credentials, query strings and fragments in
    a hub URL are rejected so secrets can never travel in query parameters.
    The trailing slash is removed; request paths are appended by the client.
    """
    if not isinstance(url, str):
        raise ValueError("Hub URL must be text.")
    text = url.strip()
    if not text:
        raise ValueError("Hub URL is required.")
    if len(text) > _MAX_URL_LENGTH:
        raise ValueError("Hub URL is too long.")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError("Hub URL must not contain spaces or control characters.")
    parts = urllib.parse.urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Hub URL must start with http:// or https://.")
    if not parts.hostname:
        raise ValueError("Hub URL must include a host name.")
    if parts.username is not None or parts.password is not None:
        raise ValueError("Hub URL must not include a user name or password.")
    if parts.query or parts.fragment or "?" in text or "#" in text:
        raise ValueError("Hub URL must not include a query string or fragment.")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("Hub URL has an invalid port.") from None
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{port}" if port is not None else "")
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{netloc}{path}"


def validate_token(token: str) -> str:
    """Return a trimmed bearer token, or raise ``ValueError``."""
    if not isinstance(token, str):
        raise ValueError("Hub token must be text.")
    text = token.strip()
    if not text:
        raise ValueError("Hub token is required.")
    if len(text) > _MAX_TOKEN_LENGTH:
        raise ValueError("Hub token is too long.")
    if any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in text):
        raise ValueError("Hub token contains invalid characters.")
    return text


def _positive_id(value, name: str = "id") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HubError(f"{name} must be a positive integer.", 400)
    return value


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow redirects only within the configured hub origin."""

    max_redirections = 5

    def __init__(self, origin: tuple[str, str, int]):
        super().__init__()
        self.origin = origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        parts = urllib.parse.urlsplit(target)
        if parts.username is not None or parts.password is not None:
            raise HubError("Hub redirect with credentials was refused.")
        try:
            target_origin = _origin(target)
        except ValueError:
            raise HubError("Hub redirect with an invalid port was refused.") from None
        if parts.scheme.lower() not in ("http", "https") or target_origin != self.origin:
            raise HubError("Hub redirect to a different origin was refused.")
        return super().redirect_request(req, fp, code, msg, headers, target)


class _HashingReader:
    """File wrapper that hashes bytes as the HTTP client streams them."""

    def __init__(self, handle):
        self._handle = handle
        self._hash = hashlib.sha256()
        self.size = 0

    def read(self, amount: int = -1) -> bytes:
        if not amount or amount < 0:
            amount = CHUNK_SIZE
        chunk = self._handle.read(amount)
        if chunk:
            self._hash.update(chunk)
            self.size += len(chunk)
        return chunk

    def hexdigest(self) -> str:
        return self._hash.hexdigest()

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            pass


class HubClient:
    """HTTP client for one configured hub."""

    def __init__(self, base_url: str, token: str, timeout: float = DEFAULT_TIMEOUT):
        self.base_url = validate_base_url(base_url)
        self.token = validate_token(token)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds.")
        self.timeout = float(timeout)
        self._origin = _origin(self.base_url)
        self._opener = urllib.request.build_opener(_SameOriginRedirectHandler(self._origin))

    # -- plumbing ---------------------------------------------------------
    def _url(self, path: str) -> str:
        text = str(path)
        if not text.startswith("/"):
            text = "/" + text
        return self.base_url + text

    def _scrub(self, text) -> str:
        message = str(text or "")
        if self.token:
            message = message.replace(self.token, "[redacted]")
        return message

    def _request(self, method: str, path: str, *, data=None, headers: dict | None = None):
        request = urllib.request.Request(self._url(path), data=data, method=method)
        request.add_header("Accept", "application/json")
        request.add_header("User-Agent", "TscModManager-HubClient")
        request.add_header("Authorization", "Bearer " + self.token)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            return self._opener.open(request, timeout=self.timeout)
        except HubError:
            raise
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from None
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, HubError):
                raise reason from None
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise HubError("The hub request timed out.") from None
            raise HubError(self._scrub(f"Could not reach the hub: {reason}")) from None
        except (TimeoutError, socket.timeout):
            raise HubError("The hub request timed out.") from None
        except OSError as exc:
            raise HubError(self._scrub(f"Could not reach the hub: {exc}")) from None

    def _http_error(self, exc: urllib.error.HTTPError) -> HubError:
        status = getattr(exc, "code", None)
        detail = ""
        try:
            raw = exc.read(4096)
        except Exception:
            raw = b""
        if raw:
            payload = None
            try:
                payload = json.loads(raw.decode("utf-8", "replace"))
            except (ValueError, UnicodeDecodeError):
                payload = None
            if isinstance(payload, dict):
                detail = str(payload.get("error") or payload.get("message") or "")
            if not detail:
                detail = raw.decode("utf-8", "replace").strip()[:300]
        detail = self._scrub(detail).strip()
        if status == 401:
            message = "The hub rejected the token (HTTP 401)."
        elif status == 403:
            message = "The hub refused the request (HTTP 403)."
        elif detail:
            message = f"Hub request failed (HTTP {status}): {detail}"
        else:
            message = f"Hub request failed (HTTP {status})."
        return HubError(message, status=status)

    def _read_limited(self, response, limit: int) -> bytes:
        length = response.headers.get("Content-Length")
        if length:
            try:
                if int(length) > limit:
                    raise HubError("Hub response was too large.")
            except (TypeError, ValueError):
                pass
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise HubError("Hub response was too large.")
            chunks.append(chunk)
        return b"".join(chunks)

    def _parse_json(self, body: bytes):
        if not body:
            raise HubError("The hub returned an empty response.")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HubError("The hub returned invalid JSON.") from None

    def _request_json(self, method: str, path: str, payload=None):
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        with self._request(method, path, data=data, headers=headers) as response:
            body = self._read_limited(response, MAX_JSON_BYTES)
        return self._parse_json(body)

    # -- API --------------------------------------------------------------
    def health(self) -> dict:
        data = self._request_json("GET", "/api/health")
        if not isinstance(data, dict):
            raise HubError("The hub returned an unexpected health response.")
        return data

    def list_mods(self) -> list:
        data = self._request_json("GET", "/api/mods")
        if isinstance(data, dict) and isinstance(data.get("mods"), list):
            return data["mods"]
        if isinstance(data, list):
            return data
        raise HubError("The hub returned an unexpected mod list.")

    def get_mod(self, mod_id: int) -> dict:
        mod_id = _positive_id(mod_id)
        data = self._request_json("GET", f"/api/mods/{mod_id}")
        if isinstance(data, dict) and isinstance(data.get("mod"), dict) and "id" not in data:
            data = data["mod"]
        if not isinstance(data, dict):
            raise HubError("The hub returned an unexpected mod record.")
        return data

    def create_mod(self, metadata: dict) -> dict:
        if not isinstance(metadata, dict):
            raise HubError("Mod metadata must be an object.", 400)
        data = self._request_json("POST", "/api/mods", metadata)
        if not isinstance(data, dict):
            raise HubError("The hub returned an unexpected create response.")
        created = data.get("mod") if isinstance(data.get("mod"), dict) else data
        _positive_id(created.get("id"), "id")
        return created

    def upload_package(self, mod_id: int, path: str | Path, *,
                       expected_sha256: str | None = None,
                       expected_size: int | None = None) -> dict:
        """Stream a local package to the hub with a matching SHA-256."""
        mod_id = _positive_id(mod_id)
        package = Path(path)
        try:
            if not package.is_file() or package.is_symlink():
                raise HubError("Package file not found.", 400)
            stat = package.stat()
        except OSError as exc:
            raise HubError(f"Package file could not be read: {exc}", 400) from None
        size = int(stat.st_size)
        if size <= 0:
            raise HubError("Package file is empty.", 400)
        if expected_size is not None and int(expected_size) != size:
            raise HubError("Package size changed before upload.", 400)
        handle = open(package, "rb")
        reader = _HashingReader(handle)
        try:
            response = self._request(
                "PUT", f"/api/mods/{mod_id}/package", data=reader,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(size),
                },
            )
            with response:
                body = self._read_limited(response, MAX_JSON_BYTES)
                status = getattr(response, "status", 200)
            if reader.size != size:
                raise HubError("Package changed during upload.", 400)
            if expected_sha256 and reader.hexdigest() != str(expected_sha256).strip().lower():
                raise HubError("Package changed during upload.", 400)
            if body:
                try:
                    payload = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = None
                if isinstance(payload, dict):
                    return payload
            return {"ok": True, "status": status}
        finally:
            reader.close()

    def plan(self, mod_id: int) -> dict:
        mod_id = _positive_id(mod_id)
        data = self._request_json("GET", f"/api/mods/{mod_id}/plan")
        if isinstance(data, dict) and isinstance(data.get("plan"), dict):
            data = data["plan"]
        if not isinstance(data, dict):
            raise HubError("The hub returned an unexpected install plan.")
        return data

    def download_package(self, mod_id: int, dest_path: str | Path, *,
                         expected_sha256: str | None = None,
                         max_bytes: int | None = None) -> dict:
        """Stream a hub package to ``dest_path`` and verify its SHA-256."""
        mod_id = _positive_id(mod_id)
        destination = Path(dest_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = destination.with_name(destination.name + ".part")
        try:
            with self._request("GET", f"/api/mods/{mod_id}/package",
                               headers={"Accept": "application/octet-stream"}) as response:
                advertised = (response.headers.get("X-Content-SHA256") or "").strip().lower()
                if expected_sha256:
                    expected = str(expected_sha256).strip().lower()
                    if advertised and advertised != expected:
                        raise HubError("Hub package checksum does not match the expected checksum.")
                elif advertised:
                    expected = advertised
                else:
                    raise HubError("The hub did not advertise a package checksum.")
                if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
                    raise HubError("The hub advertised an invalid package checksum.")
                length_header = response.headers.get("Content-Length")
                declared = None
                if length_header:
                    try:
                        declared = int(length_header)
                    except (TypeError, ValueError):
                        declared = None
                    if declared is not None and max_bytes is not None and declared > max_bytes:
                        raise HubError("The package is larger than the allowed size.")
                digest = hashlib.sha256()
                total = 0
                with open(part, "wb") as out:
                    while True:
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        total += len(chunk)
                        if max_bytes is not None and total > max_bytes:
                            raise HubError("The package is larger than the allowed size.")
                        digest.update(chunk)
                        out.write(chunk)
                if declared is not None and declared != total:
                    raise HubError("The package download was incomplete.")
                if digest.hexdigest() != expected:
                    raise HubError("The package checksum did not match after download.")
                os.replace(part, destination)
                return {"path": str(destination), "size": total, "sha256": digest.hexdigest()}
        except BaseException:
            try:
                part.unlink()
            except OSError:
                pass
            raise
