"""SQLite persistence: mods, tracked files, backups, keys, scanner imports."""
from __future__ import annotations

import datetime as _dt
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL,
    name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    product TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'freeware',
    source_path TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT '',
    source_sha256 TEXT NOT NULL DEFAULT '',
    installed_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'installed',
    readme TEXT NOT NULL DEFAULT '',
    readme_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    license_required INTEGER NOT NULL DEFAULT 0,
    key_id INTEGER,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    install_log TEXT NOT NULL DEFAULT '',
    is_update_of INTEGER
);
CREATE TABLE IF NOT EXISTS mod_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mod_id INTEGER NOT NULL,
    rel_path TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'installed',
    UNIQUE(mod_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_mod_files_path ON mod_files(rel_path);
CREATE TABLE IF NOT EXISTS backups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mod_id INTEGER NOT NULL,
    rel_path TEXT NOT NULL,
    backup_rel TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    previous_mod_id INTEGER,
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE(mod_id, rel_path)
);
CREATE TABLE IF NOT EXISTS keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    value TEXT NOT NULL,
    section TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE(label, value)
);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_key TEXT NOT NULL UNIQUE,
    kind INTEGER NOT NULL DEFAULT 0,
    route_id TEXT NOT NULL DEFAULT '',
    scenario_id TEXT NOT NULL DEFAULT '',
    scope_name TEXT NOT NULL DEFAULT '',
    scanned_at TEXT NOT NULL DEFAULT '',
    files_inspected INTEGER NOT NULL DEFAULT 0,
    references_found INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scan_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL,
    asset_path TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    product TEXT NOT NULL DEFAULT '',
    blueprint_id TEXT NOT NULL DEFAULT '',
    is_missing INTEGER NOT NULL DEFAULT 0,
    ref_count INTEGER NOT NULL DEFAULT 1,
    referenced_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_scan_assets_scan ON scan_assets(scan_id);
CREATE INDEX IF NOT EXISTS idx_scan_assets_path ON scan_assets(asset_path);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    action TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mod_id INTEGER,
    provider TEXT NOT NULL DEFAULT '',
    product TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    installed_version TEXT NOT NULL DEFAULT '',
    available_version TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL DEFAULT ''
);
"""


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or config.db_path())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if os.name != "nt":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # -- settings ---------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str:
        row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is not None:
            return row["value"]
        if default is not None:
            return default
        return config.DEFAULTS.get(key, "")

    def set_setting(self, key: str, value: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    def all_settings(self) -> dict[str, str]:
        result = dict(config.DEFAULTS)
        for row in self._conn.execute("SELECT key,value FROM settings"):
            result[row["key"]] = row["value"]
        return result

    def stored_settings(self) -> dict[str, str]:
        """Only settings explicitly saved in this database (no defaults)."""
        return {row["key"]: row["value"] for row in self._conn.execute("SELECT key,value FROM settings")}

    def int_setting(self, key: str) -> int:
        try:
            return int(float(self.get_setting(key)))
        except (TypeError, ValueError):
            return int(float(config.DEFAULTS.get(key, "0") or 0))

    # -- activity ---------------------------------------------------------
    def log(self, action: str, detail: str = "", level: str = "info") -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO activity(ts,level,action,detail) VALUES(?,?,?,?)",
                (now_iso(), level, action, detail[:4000]),
            )

    # -- mods -------------------------------------------------------------
    def create_mod(self, **fields) -> int:
        fields.setdefault("installed_at", now_iso())
        fields.setdefault("updated_at", fields["installed_at"])
        allowed = {
            "uid", "name", "provider", "product", "version", "category", "source_path",
            "source_type", "source_sha256", "installed_at", "updated_at", "status",
            "readme", "readme_name", "notes", "license_required", "key_id",
            "size_bytes", "file_count", "install_log", "is_update_of",
        }
        keys = [k for k in fields if k in allowed]
        placeholders = ",".join("?" for _ in keys)
        with self.transaction() as conn:
            cur = conn.execute(
                f"INSERT INTO mods({','.join(keys)}) VALUES({placeholders})",
                [fields[k] for k in keys],
            )
            return int(cur.lastrowid)

    def update_mod(self, mod_id: int, **fields) -> None:
        allowed = {
            "name", "provider", "product", "version", "category", "source_path",
            "source_type", "source_sha256", "updated_at", "status", "readme",
            "readme_name", "notes", "license_required", "key_id", "size_bytes",
            "file_count", "install_log",
        }
        keys = [k for k in fields if k in allowed]
        if not keys:
            return
        if "updated_at" not in fields:
            fields["updated_at"] = now_iso()
            keys.append("updated_at")
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE mods SET {','.join(k + '=?' for k in keys)} WHERE id=?",
                [fields[k] for k in keys] + [mod_id],
            )

    def get_mod(self, mod_id: int) -> dict | None:
        row = self._conn.execute("SELECT * FROM mods WHERE id=?", (mod_id,)).fetchone()
        return dict(row) if row else None

    def list_mods(self, include_removed: bool = False) -> list[dict]:
        sql = "SELECT * FROM mods"
        if not include_removed:
            sql += " WHERE status NOT IN ('removed','uninstalled')"
        sql += " ORDER BY name COLLATE NOCASE"
        return [dict(row) for row in self._conn.execute(sql)]

    def add_mod_file(self, mod_id: int, rel_path: str, sha256: str, size: int, state: str = "installed") -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO mod_files(mod_id,rel_path,sha256,size,state) VALUES(?,?,?,?,?)
                   ON CONFLICT(mod_id,rel_path) DO UPDATE SET
                   sha256=excluded.sha256,size=excluded.size,state=excluded.state""",
                (mod_id, rel_path, sha256, size, state),
            )

    def set_mod_file_state(self, mod_id: int, rel_path: str, state: str) -> None:
        with self.transaction() as conn:
            conn.execute("UPDATE mod_files SET state=? WHERE mod_id=? AND rel_path=?", (state, mod_id, rel_path))

    def remove_mod_file(self, mod_id: int, rel_path: str) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM mod_files WHERE mod_id=? AND rel_path=?", (mod_id, rel_path))

    def mod_files(self, mod_id: int, include_removed: bool = False) -> list[dict]:
        sql = "SELECT * FROM mod_files WHERE mod_id=?"
        if not include_removed:
            sql += " AND state NOT IN ('removed')"
        sql += " ORDER BY rel_path"
        return [dict(row) for row in self._conn.execute(sql, (mod_id,))]

    def all_active_mod_files(self) -> list[dict]:
        rows = self._conn.execute(
            """SELECT mf.*, m.name AS mod_name, m.provider, m.product, m.status AS mod_status
               FROM mod_files mf JOIN mods m ON m.id = mf.mod_id
               WHERE mf.state IN ('installed','preexisting','captured_changed') AND m.status NOT IN ('removed','uninstalled')"""
        )
        return [dict(row) for row in rows]

    # -- backups ----------------------------------------------------------
    def add_backup(self, mod_id: int, rel_path: str, backup_rel: str, sha256: str, size: int,
                   previous_mod_id: int | None = None) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO backups(mod_id,rel_path,backup_rel,sha256,size,previous_mod_id,created_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(mod_id,rel_path) DO UPDATE SET
                   backup_rel=excluded.backup_rel,sha256=excluded.sha256,size=excluded.size""",
                (mod_id, rel_path, backup_rel, sha256, size, previous_mod_id, now_iso()),
            )

    def backups(self, mod_id: int) -> list[dict]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM backups WHERE mod_id=?", (mod_id,))]

    def delete_backup(self, mod_id: int, rel_path: str) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM backups WHERE mod_id=? AND rel_path=?", (mod_id, rel_path))

    # -- keys -------------------------------------------------------------
    def add_key(self, label: str, value: str, section: str = "", note: str = "") -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO keys(label,value,section,note,created_at) VALUES(?,?,?,?,?)
                   ON CONFLICT(label,value) DO UPDATE SET section=excluded.section,note=excluded.note""",
                (label, value, section, note, now_iso()),
            )
            return int(conn.execute("SELECT id FROM keys WHERE label=? AND value=?", (label, value)).fetchone()[0])

    def list_keys(self) -> list[dict]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM keys ORDER BY section,label")]

    def get_key(self, key_id: int) -> dict | None:
        row = self._conn.execute("SELECT * FROM keys WHERE id=?", (key_id,)).fetchone()
        return dict(row) if row else None

    def delete_key(self, key_id: int) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM keys WHERE id=?", (key_id,))
            conn.execute("UPDATE mods SET key_id=NULL WHERE key_id=?", (key_id,))

    # -- scanner ----------------------------------------------------------
    def _replace_scan(self, scan: dict, conn) -> int:
        conn.execute(
            """INSERT INTO scans(scan_key,kind,route_id,scenario_id,scope_name,scanned_at,
                                 files_inspected,references_found)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(scan_key) DO UPDATE SET
                 kind=excluded.kind, route_id=excluded.route_id, scenario_id=excluded.scenario_id,
                 scope_name=excluded.scope_name, scanned_at=excluded.scanned_at,
                 files_inspected=excluded.files_inspected, references_found=excluded.references_found""",
            (
                scan["scan_key"], scan["kind"], scan.get("route_id", ""),
                scan.get("scenario_id", ""), scan.get("scope_name", ""),
                scan.get("scanned_at", ""), scan.get("files_inspected", 0),
                scan.get("references_found", 0),
            ),
        )
        row = conn.execute("SELECT id FROM scans WHERE scan_key=?", (scan["scan_key"],)).fetchone()
        scan_id = int(row["id"])
        conn.execute("DELETE FROM scan_assets WHERE scan_id=?", (scan_id,))
        conn.executemany(
            """INSERT INTO scan_assets(scan_id,asset_path,provider,product,blueprint_id,
                                       is_missing,ref_count,referenced_by)
               VALUES(?,?,?,?,?,?,?,?)""",
            [
                (
                    scan_id, a["asset_path"], a.get("provider", ""), a.get("product", ""),
                    a.get("blueprint_id", ""), 1 if a.get("is_missing") else 0,
                    max(1, int(a.get("ref_count") or 1)), a.get("referenced_by", ""),
                )
                for a in scan.get("assets", [])
            ],
        )
        return scan_id

    def replace_scans(self, scans: list[dict]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM scan_assets")
            conn.execute("DELETE FROM scans")
            for scan in scans:
                self._replace_scan(scan, conn)

    def replace_scan(self, scan: dict) -> int:
        with self.transaction() as conn:
            return self._replace_scan(scan, conn)

    def replace_route_scans(self, route_id: str, scans: list[dict]) -> None:
        with self.transaction() as conn:
            rows = [r["id"] for r in conn.execute("SELECT id, route_id FROM scans")
                    if str(r["route_id"]).casefold() == route_id.casefold()]
            for scan_id in rows:
                conn.execute("DELETE FROM scan_assets WHERE scan_id=?", (scan_id,))
                conn.execute("DELETE FROM scans WHERE id=?", (scan_id,))
            for scan in scans:
                self._replace_scan(scan, conn)

    def delete_scans_for_route(self, route_id: str) -> None:
        with self.transaction() as conn:
            rows = [r["id"] for r in conn.execute("SELECT id, route_id FROM scans")
                    if str(r["route_id"]).casefold() == route_id.casefold()]
            for scan_id in rows:
                conn.execute("DELETE FROM scan_assets WHERE scan_id=?", (scan_id,))
                conn.execute("DELETE FROM scans WHERE id=?", (scan_id,))

    def clear_scans(self) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM scan_assets")
            conn.execute("DELETE FROM scans")

    def list_scans(self) -> list[dict]:
        rows = self._conn.execute("SELECT * FROM scans ORDER BY route_id COLLATE NOCASE, kind").fetchall()
        return [dict(r) for r in rows]

    def scan_assets(self, scan_id: int) -> list[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT * FROM scan_assets WHERE scan_id=? ORDER BY asset_path COLLATE NOCASE", (scan_id,)
        )]

    def all_scan_assets(self) -> list[dict]:
        rows = self._conn.execute(
            """SELECT a.*, s.route_id, s.scenario_id, s.kind, s.scope_name, s.scan_key
               FROM scan_assets a JOIN scans s ON s.id = a.scan_id"""
        )
        return [dict(r) for r in rows]

    # -- updates ----------------------------------------------------------
    def replace_updates(self, items: list[dict]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM updates")
            conn.executemany(
                """INSERT INTO updates(mod_id,provider,product,name,installed_version,available_version,url,sha256,checked_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        it.get("mod_id"),
                        it.get("provider", ""), it.get("product", ""), it.get("name", ""),
                        it.get("installed_version", ""), it.get("available_version", ""),
                        it.get("url", ""), it.get("sha256", ""), it.get("checked_at", ""),
                    )
                    for it in items
                ],
            )

    def clear_update(self, mod_id: int) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM updates WHERE mod_id=?", (mod_id,))

    def list_updates(self) -> list[dict]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM updates ORDER BY name COLLATE NOCASE")]

    # -- activity read ----------------------------------------------------
    def recent_activity(self, limit: int = 100) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM activity ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [dict(r) for r in rows]
