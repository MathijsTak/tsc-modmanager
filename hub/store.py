"""SQLite metadata and package storage for the standalone mod hub.

This module only uses the standard library and the shared localisation parser
(``tscmod.localisation``). It never imports the manager store, config or
installer and never opens the manager database.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
import sqlite3
import stat
import tempfile
import threading
import unicodedata
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from tscmod.localisation import parse_fragment

from . import DEFAULT_MAX_UPLOAD_MB

LOGGER = logging.getLogger("tscmod.hub")

ALLOWED_EXTENSIONS = frozenset({".zip", ".rwp", ".rpk", ".rdp", ".exe", ".7z", ".rar"})
RESERVED_WINDOWS_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

MAX_FILENAME = 180
MAX_NAME = 200
MAX_VERSION = 80
MAX_PROVIDER = 120
MAX_PRODUCT = 120
MAX_CATEGORY = 60
MAX_LOCALISED = 8192
MAX_DEPENDENCIES = 100
MAX_SLUG = 64
RESERVATION_LIFETIME = _dt.timedelta(hours=24)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_UPLOAD_PREFIX = "upload-"
_UPLOAD_SUFFIX = ".part"
# CPython's mkstemp generates eight characters from this alphabet.
_UPLOAD_PART_RE = re.compile(r"upload-[a-z0-9_]{8}\.part")


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

SCHEMA = """
CREATE TABLE IF NOT EXISTS mods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    parsed_name TEXT NOT NULL DEFAULT '',
    parsed_version TEXT NOT NULL DEFAULT '',
    localised_raw TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    product TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    package_rel TEXT NOT NULL DEFAULT '',
    dependencies_json TEXT NOT NULL DEFAULT '[]',
    state TEXT NOT NULL DEFAULT 'reserved' CHECK (state IN ('reserved', 'ready')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mods_slug ON mods(slug);
CREATE INDEX IF NOT EXISTS idx_mods_sha ON mods(sha256);
CREATE INDEX IF NOT EXISTS idx_mods_reservation_age ON mods(updated_at)
    WHERE state = 'reserved' AND package_rel = '';
CREATE TABLE IF NOT EXISTS expired_reservation_slugs (
    slug TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL
);
"""


class HubError(Exception):
    """Plain error with an HTTP status; never carries secrets or data paths."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _utc_timestamp(offset: _dt.timedelta = _dt.timedelta()) -> str:
    moment = _dt.datetime.now(_dt.timezone.utc) + offset
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _check_text(value, field: str, cap: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise HubError(f"Field '{field}' must be a string", 400)
    if len(value) > cap:
        raise HubError(f"Field '{field}' is too long (max {cap} characters)", 400)
    if _has_control_chars(value):
        raise HubError(f"Field '{field}' contains control characters", 400)
    return value.strip()


def validate_filename(value) -> str:
    """Return a safe basename or raise ``HubError`` (never a path)."""
    if not isinstance(value, str) or not value:
        raise HubError("Field 'filename' must be a non-empty string", 400)
    if len(value) > MAX_FILENAME:
        raise HubError(f"Field 'filename' is too long (max {MAX_FILENAME} characters)", 400)
    if _has_control_chars(value):
        raise HubError("Filename contains control characters", 400)
    if value in (".", "..") or ".." in value:
        raise HubError("Filename must not contain '..'", 400)
    if "/" in value or "\\" in value:
        raise HubError("Filename must be a basename without directory separators", 400)
    if value != value.strip() or value.endswith("."):
        raise HubError("Filename has leading whitespace or a trailing dot", 400)
    if os.path.basename(value) != value:
        raise HubError("Filename must be a basename", 400)
    stem, ext = os.path.splitext(value)
    if not stem or value.startswith("."):
        raise HubError("Filename is not allowed", 400)
    if ext.lower() not in ALLOWED_EXTENSIONS:
        raise HubError("Unsupported package extension", 400)
    if stem.upper() in RESERVED_WINDOWS_NAMES:
        raise HubError("Filename is a reserved name", 400)
    return value


def validate_sha256(value) -> str:
    if not isinstance(value, str):
        raise HubError("Field 'sha256' must be a lowercase hex string", 400)
    digest = value.strip().lower()
    if len(digest) != 64 or not _SHA_RE.match(digest):
        raise HubError("Field 'sha256' must be a 64-character hex digest", 400)
    return digest


def validate_size(value, max_bytes: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise HubError("Field 'size' must be a positive integer", 400)
    if value <= 0:
        raise HubError("Field 'size' must be a positive integer", 400)
    if value > max_bytes:
        raise HubError("Package is larger than the configured upload limit", 413)
    return value


def validate_dependency_slug(value) -> str:
    if not isinstance(value, str):
        raise HubError("Dependencies must be a list of mod slugs", 400)
    slug = value.strip().lower()
    if not slug or len(slug) > MAX_SLUG or not _SLUG_RE.match(slug):
        raise HubError("Dependency slug is not valid", 400)
    return slug


def slugify(text: str) -> str:
    """Stable lowercase ASCII slug base derived from a name or filename."""
    normalised = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalised.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if len(slug) > 48:
        slug = slug[:48].rstrip("-")
    return slug or "mod"


class HubStore:
    """Thread-safe store owning a dedicated local data directory exclusively."""

    def __init__(self, data_dir: str | os.PathLike, max_upload_mb: int = DEFAULT_MAX_UPLOAD_MB):
        if isinstance(max_upload_mb, bool) or not isinstance(max_upload_mb, int) or max_upload_mb <= 0:
            raise HubError("Upload limit must be a positive whole number of MB", 500)
        self.data_dir = Path(data_dir)
        self.max_upload_mb = max_upload_mb
        self.max_upload_bytes = max_upload_mb * 1024 * 1024
        self.db_path = self.data_dir / "hub.db"
        self.packages_dir = self.data_dir / "packages"
        self.tmp_dir = self.packages_dir / ".tmp"
        self._lock = threading.RLock()
        self._active_uploads: Counter[int] = Counter()
        self._instance_fd: int | None = None
        self._closed = False

        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HubError("Hub data directory is not writable", 500) from exc
        self._lock_data_dir()
        self._conn = None
        try:
            self._ensure_upload_directories()
            self._check_writable()
            self._conn = sqlite3.connect(
                str(self.db_path), timeout=30, check_same_thread=False, isolation_level=None
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute("PRAGMA foreign_keys=ON")
            with self._lock:
                self._conn.executescript(SCHEMA)
            self.expire_stale_reservations()
            self._reclaim_upload_parts()
        except BaseException as exc:
            self.close()
            if isinstance(exc, sqlite3.Error):
                raise HubError("Hub database could not be opened or initialised", 500) from exc
            raise

    # -- lifecycle ---------------------------------------------------------

    def _lock_data_dir(self) -> None:
        # Never unlink this lock file: every instance must lock the same inode.
        path = self.data_dir / ".hub.lock"
        fd = None
        try:
            fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or _is_reparse(info) or info.st_nlink != 1
                    or not os.path.samestat(info, os.fstat(fd))):
                raise HubError("Hub data directory lock is unsafe", 500)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise HubError("Hub data directory is already in use or cannot be locked", 500) from exc
            self._instance_fd, fd = fd, None
        except OSError as exc:
            raise HubError("Hub data directory is not writable or cannot be locked", 500) from exc
        finally:
            if fd is not None:
                os.close(fd)

    def _ensure_upload_directories(self) -> None:
        for directory in (self.packages_dir, self.tmp_dir):
            try:
                directory.mkdir(exist_ok=True)
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode) or _is_reparse(info):
                    raise HubError("Hub upload directory must be a real directory", 500)
            except OSError as exc:
                raise HubError("Hub upload directory is not writable", 500) from exc

    def _reclaim_upload_parts(self) -> None:
        # Called only at startup under the lifetime instance lock, before a
        # request can open a part. Even a recent part cannot have a live owner.
        linked = {
            row["package_rel"] for row in self._conn.execute(
                "SELECT package_rel FROM mods WHERE package_rel LIKE '.tmp/%'"
            )
        }
        failed = False
        try:
            with os.scandir(self.tmp_dir) as entries:
                for entry in entries:
                    if not _UPLOAD_PART_RE.fullmatch(entry.name) or f".tmp/{entry.name}" in linked:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISREG(info.st_mode) and not _is_reparse(info) and info.st_nlink == 1:
                            os.unlink(entry.path)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        failed = True
        except OSError:
            failed = True
        if failed:
            LOGGER.warning("Some abandoned upload parts could not be cleaned up; retrying at next startup")

    def _check_writable(self) -> None:
        for directory in (self.data_dir, self.packages_dir, self.tmp_dir):
            handle = None
            try:
                handle, probe = tempfile.mkstemp(
                    dir=str(directory), prefix="write-", suffix=".probe"
                )
                os.close(handle)
                handle = None
                os.unlink(probe)
            except OSError as exc:
                if handle is not None:
                    try:
                        os.close(handle)
                    except OSError:
                        pass
                raise HubError("Hub data directory is not writable", 500) from exc

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                if self._conn is not None:
                    self._conn.close()
            except sqlite3.Error:
                pass
            self._release_data_dir_if_idle()

    def _release_data_dir_if_idle(self) -> None:
        # Daemon request threads may still be unwinding after server_close().
        if self._closed and not self._active_uploads and self._instance_fd is not None:
            fd, self._instance_fd = self._instance_fd, None
            os.close(fd)

    @contextmanager
    def _transaction(self):
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            else:
                self._conn.execute("COMMIT")

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _row_dependencies(row) -> list[str]:
        try:
            deps = json.loads(row["dependencies_json"] or "[]")
        except (TypeError, ValueError):
            return []
        if not isinstance(deps, list):
            return []
        return [d for d in deps if isinstance(d, str)]

    def _get_by_id(self, mod_id: int):
        with self._lock:
            return self._conn.execute("SELECT * FROM mods WHERE id = ?", (mod_id,)).fetchone()

    def _get_by_slug(self, slug: str):
        with self._lock:
            return self._conn.execute("SELECT * FROM mods WHERE slug = ?", (slug,)).fetchone()

    @staticmethod
    def _parse_ref(ref):
        if isinstance(ref, bool):
            return None
        if isinstance(ref, int):
            return ("id", ref) if 0 < ref <= 2**63 - 1 else None
        if isinstance(ref, str):
            text = ref.strip()
            if not text or len(text) > 200:
                return None
            if text.isdigit():
                if len(text) > 19:
                    return None
                value = int(text)
                return ("id", value) if 0 < value <= 2**63 - 1 else None
            return ("slug", text.lower())
        return None

    def _lookup(self, ref):
        parsed = self._parse_ref(ref)
        if parsed is None:
            return None
        kind, value = parsed
        return self._get_by_id(value) if kind == "id" else self._get_by_slug(value)

    def _dependency_rows(self, row) -> list[dict]:
        deps = []
        for slug in self._row_dependencies(row):
            dep = self._get_by_slug(slug)
            deps.append(
                {
                    "slug": slug,
                    "name": dep["name"] if dep is not None else "",
                    "missing": dep is None,
                }
            )
        return deps

    def _public(self, row, detail: bool = False) -> dict:
        out = {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "version": row["version"],
            "provider": row["provider"],
            "product": row["product"],
            "category": row["category"],
            "filename": row["filename"],
            "size_bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "state": row["state"],
            "dependencies": self._dependency_rows(row),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if detail:
            out["parsed_name"] = row["parsed_name"]
            out["parsed_version"] = row["parsed_version"]
            out["localised_raw"] = row["localised_raw"]
            if row["state"] == "reserved":
                out["upload_url"] = f"/api/mods/{row['id']}/package"
        return out

    # -- metadata ----------------------------------------------------------

    def _slug_available(self, slug: str, sha256: str) -> bool:
        if self._get_by_slug(slug) is not None:
            return False
        previous = self._conn.execute(
            "SELECT sha256 FROM expired_reservation_slugs WHERE slug = ?", (slug,)
        ).fetchone()
        return previous is None or previous["sha256"] == sha256

    def _unique_slug(self, base: str, sha256: str) -> str:
        if self._slug_available(base, sha256):
            return base
        for length in (8, 12, 16, 32, 64):
            candidate = f"{base[: MAX_SLUG - length - 1]}-{sha256[:length]}"
            if self._slug_available(candidate, sha256):
                return candidate
        raise HubError("Could not allocate a unique mod slug", 409)

    def _can_expire(self, row, cutoff: str) -> bool:
        return (
            row["state"] == "reserved"
            and row["package_rel"] == ""
            and row["updated_at"] <= cutoff
            and row["id"] not in self._active_uploads
        )

    @staticmethod
    def _expire_reservation(conn, row) -> None:
        # Dependencies use slugs: never rebind an expired slug to unrelated bytes.
        conn.execute(
            "INSERT OR IGNORE INTO expired_reservation_slugs (slug, sha256) VALUES (?, ?)",
            (row["slug"], row["sha256"]),
        )
        conn.execute("DELETE FROM mods WHERE id = ?", (row["id"],))

    def expire_stale_reservations(self) -> int:
        """Remove idle, unlinked reservations, never touching package files."""
        with self._transaction() as conn:
            cutoff = _utc_timestamp(-RESERVATION_LIFETIME)
            stale = conn.execute(
                """SELECT id, slug, sha256, state, package_rel, updated_at FROM mods
                   WHERE state = 'reserved' AND package_rel = '' AND updated_at <= ?""",
                (cutoff,),
            ).fetchall()
            expired = 0
            for row in stale:
                if self._can_expire(row, cutoff):
                    self._expire_reservation(conn, row)
                    expired += 1
            return expired

    def create_mod(self, payload: dict) -> dict:
        """Atomically validate and reserve a mod record (state ``reserved``)."""
        if not isinstance(payload, dict):
            raise HubError("JSON object required", 400)

        filename = validate_filename(payload.get("filename"))
        size_bytes = validate_size(payload.get("size"), self.max_upload_bytes)
        sha256 = validate_sha256(payload.get("sha256"))

        explicit_name = _check_text(payload.get("name"), "name", MAX_NAME)
        explicit_version = _check_text(payload.get("version"), "version", MAX_VERSION)
        provider = _check_text(payload.get("provider"), "provider", MAX_PROVIDER)
        product = _check_text(payload.get("product"), "product", MAX_PRODUCT)
        category = _check_text(payload.get("category"), "category", MAX_CATEGORY)

        localised = payload.get("localised")
        localised_raw = ""
        parsed_name = ""
        parsed_version = ""
        if localised is not None:
            if isinstance(localised, str):
                if len(localised) > MAX_LOCALISED:
                    raise HubError("Field 'localised' is too long", 400)
                if _has_control_chars(localised.replace("\n", "").replace("\r", "").replace("\t", "")):
                    raise HubError("Field 'localised' contains control characters", 400)
                localised_raw = localised
            elif isinstance(localised, (dict, list)):
                try:
                    encoded = json.dumps(localised, ensure_ascii=False)
                except (TypeError, ValueError) as exc:
                    raise HubError("Field 'localised' is not valid", 400) from exc
                if len(encoded) > MAX_LOCALISED:
                    raise HubError("Field 'localised' is too long", 400)
                localised_raw = encoded
            else:
                raise HubError("Field 'localised' must be a string, mapping or list", 400)
            try:
                parsed = parse_fragment(localised)
            except Exception as exc:  # parser must never raise, but stay defensive
                raise HubError("Could not parse localised string", 400) from exc
            if isinstance(parsed, dict):
                parsed_name = parsed.get("name") if isinstance(parsed.get("name"), str) else ""
                parsed_version = parsed.get("version") if isinstance(parsed.get("version"), str) else ""
                parsed_name = parsed_name[:MAX_NAME]
                parsed_version = parsed_version[:MAX_VERSION]
                if isinstance(parsed.get("raw"), str) and not localised_raw:
                    localised_raw = parsed["raw"][:MAX_LOCALISED]

        name = (parsed_name or explicit_name)[:MAX_NAME]
        version = (parsed_version or explicit_version)[:MAX_VERSION]

        raw_deps = payload.get("dependencies", [])
        if raw_deps is None:
            raw_deps = []
        if not isinstance(raw_deps, list):
            raise HubError("Field 'dependencies' must be a list of slugs", 400)
        if len(raw_deps) > MAX_DEPENDENCIES:
            raise HubError("Too many dependencies", 400)
        dependencies: list[str] = []
        for item in raw_deps:
            slug = validate_dependency_slug(item)
            if slug not in dependencies:
                dependencies.append(slug)

        base_text = name or os.path.splitext(filename)[0]
        base_slug = slugify(base_text)

        with self._transaction() as conn:
            duplicate = conn.execute(
                "SELECT * FROM mods WHERE sha256 = ?", (sha256,)
            ).fetchone()
            if duplicate is not None and self._can_expire(
                duplicate, _utc_timestamp(-RESERVATION_LIFETIME)
            ):
                self._expire_reservation(conn, duplicate)
                duplicate = None
            if duplicate is not None:
                if duplicate["state"] == "reserved":
                    # The metadata reservation exists but the package upload was
                    # interrupted. Return the same record so the client can retry
                    # the PUT against its existing upload_url.
                    return {
                        "id": int(duplicate["id"]),
                        "slug": duplicate["slug"],
                        "upload_url": f"/api/mods/{int(duplicate['id'])}/package",
                        "state": "reserved",
                    }
                raise HubError("A package with the same SHA-256 already exists", 409)

            slug = self._unique_slug(base_slug, sha256)
            if slug in dependencies:
                raise HubError("A mod cannot depend on itself", 400)

            now = _utc_timestamp()
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO mods (
                        slug, name, version, parsed_name, parsed_version,
                        localised_raw, provider, product, category, filename,
                        size_bytes, sha256, package_rel, dependencies_json,
                        state, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'reserved', ?, ?)
                    """,
                    (
                        slug,
                        name,
                        version,
                        parsed_name,
                        parsed_version,
                        localised_raw,
                        provider,
                        product,
                        category,
                        filename,
                        size_bytes,
                        sha256,
                        json.dumps(dependencies, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise HubError("A mod with the same SHA-256 or slug already exists", 409) from exc
            conn.execute("DELETE FROM expired_reservation_slugs WHERE slug = ?", (slug,))
            mod_id = int(cursor.lastrowid)

        return {
            "id": mod_id,
            "slug": slug,
            "upload_url": f"/api/mods/{mod_id}/package",
            "state": "reserved",
        }

    def list_mods(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM mods ORDER BY id ASC").fetchall()
            return [self._public(row) for row in rows]

    def get_mod(self, ref) -> dict | None:
        with self._lock:
            row = self._lookup(ref)
            return self._public(row, detail=True) if row is not None else None

    def _require_row(self, ref):
        row = self._lookup(ref)
        if row is None:
            raise HubError("Mod not found", 404)
        return row

    # -- package upload/download ------------------------------------------

    @contextmanager
    def package_upload(self, ref):
        """Resolve and pin a reservation before streaming, without holding the DB lock."""
        with self._lock:
            row = self._require_row(ref)
            if row["state"] != "reserved":
                raise HubError("Package has already been uploaded", 409)
            if self._can_expire(row, _utc_timestamp(-RESERVATION_LIFETIME)):
                raise HubError("Mod not found", 404)
            self._active_uploads[row["id"]] += 1
        try:
            yield row
        finally:
            with self._lock:
                self._active_uploads[row["id"]] -= 1
                if not self._active_uploads[row["id"]]:
                    del self._active_uploads[row["id"]]
                self._release_data_dir_if_idle()

    def new_upload_temp(self) -> tuple[int, str]:
        """Create a private 0600 temp file for a streaming upload."""
        try:
            fd, path = tempfile.mkstemp(dir=str(self.tmp_dir), prefix=_UPLOAD_PREFIX, suffix=_UPLOAD_SUFFIX)
        except OSError as exc:
            raise HubError("Could not create a temporary upload file", 500) from exc
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return fd, path

    def finalize_package(self, ref, temp_path: str, size: int, sha256: str) -> dict:
        """Atomically move a verified temp upload into place and mark ready."""
        with self._lock:
            row = self._require_row(ref)
            if row["state"] != "reserved":
                raise HubError("Package has already been uploaded", 409)
            if size != row["size_bytes"] or sha256 != row["sha256"]:
                raise HubError("Package does not match the reserved metadata", 400)

            ext = os.path.splitext(row["filename"])[1].lower()
            package_rel = f"{sha256[:2]}/{sha256}{ext}"
            dest = self.packages_dir / package_rel
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(temp_path, dest)
            except OSError as exc:
                raise HubError("Could not store the package", 500) from exc

            now = _utc_timestamp()
            with self._transaction() as conn:
                updated = conn.execute(
                    """
                    UPDATE mods
                       SET state = 'ready', package_rel = ?, updated_at = ?
                     WHERE id = ? AND state = 'reserved'
                    """,
                    (package_rel, now, row["id"]),
                )
                if updated.rowcount != 1:
                    raise HubError("Package has already been uploaded", 409)
            new_row = self._get_by_id(row["id"])
            return self._public(new_row, detail=True)

    def package_file(self, ref) -> tuple[dict, Path | None]:
        """Return ``(mod_row, path_or_None)`` for a download; never leaks paths."""
        with self._lock:
            row = self._require_row(ref)
            if row["state"] != "ready" or not row["package_rel"]:
                return row, None
            candidate = (self.packages_dir / row["package_rel"]).resolve()
            try:
                packages_root = self.packages_dir.resolve()
                candidate.relative_to(packages_root)
            except (OSError, ValueError):
                return row, None
            if not candidate.is_file():
                return row, None
            return row, candidate

    def get_package_record(self, ref) -> dict:
        with self._lock:
            row = self._require_row(ref)
            return {
                "id": row["id"],
                "slug": row["slug"],
                "state": row["state"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
                "filename": row["filename"],
                "package_rel": row["package_rel"],
            }

    # -- dependency plan ---------------------------------------------------

    def plan(self, ref) -> dict:
        """Return dependency-first install plan for a mod."""
        with self._lock:
            selected = self._require_row(ref)
            rows = {
                row["slug"]: row
                for row in self._conn.execute("SELECT * FROM mods ORDER BY id ASC").fetchall()
            }

        ordered: list[dict] = []
        seen: set[str] = set()
        missing: list[dict] = []
        missing_seen: set[str] = set()
        cycle: list[str] = []

        def visit(slug: str, stack: list[str]) -> None:
            nonlocal cycle
            if slug in stack:
                start = stack.index(slug)
                candidate = stack[start:] if not cycle else cycle
                if not cycle or len(stack[start:]) < len(cycle):
                    cycle = stack[start:]
                return
            if slug in seen:
                return
            if slug not in rows:
                if slug not in missing_seen:
                    missing_seen.add(slug)
                    missing.append({"slug": slug, "name": ""})
                return
            stack.append(slug)
            for dep_slug in self._row_dependencies(rows[slug]):
                visit(dep_slug, stack)
            stack.pop()
            if slug not in seen:
                seen.add(slug)
                ordered.append(
                    {
                        "id": rows[slug]["id"],
                        "slug": rows[slug]["slug"],
                        "name": rows[slug]["name"],
                        "version": rows[slug]["version"],
                        "state": rows[slug]["state"],
                        "size_bytes": rows[slug]["size_bytes"],
                        "sha256": rows[slug]["sha256"],
                        "filename": rows[slug]["filename"],
                    }
                )

        visit(selected["slug"], [])
        not_ready = [
            {
                "id": item["id"],
                "slug": item["slug"],
                "name": item["name"],
                "state": item["state"],
            }
            for item in ordered
            if item["state"] != "ready"
        ]
        return {
            "installable": not missing and not cycle and not not_ready,
            "mods": ordered,
            "missing": missing,
            "cycle": cycle,
            "not_ready": not_ready,
        }

    # -- status ------------------------------------------------------------

    def counts(self) -> tuple[int, int]:
        with self._lock:
            mods = self._conn.execute("SELECT COUNT(*) AS n FROM mods").fetchone()["n"]
            packages = self._conn.execute(
                "SELECT COUNT(*) AS n FROM mods WHERE state = 'ready'"
            ).fetchone()["n"]
            return int(mods), int(packages)
