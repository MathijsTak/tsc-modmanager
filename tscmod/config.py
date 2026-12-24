"""Persistent configuration and platform paths."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

APP_NAME = "TscModManager"
DEFAULT_RAILWORKS = r"D:\Steam\steamapps\common\RailWorks"

DEFAULTS: dict[str, str] = {
    "railworks_root": DEFAULT_RAILWORKS,
    "library_roots": json.dumps([]),
    "max_retries": "5",
    "retry_delay": "5",
    "sevenzip_path": "",
    "keys_file": "",
    "scanner_state_path": "",
    "trash_on_uninstall": "1",
    "exe_timeout": "3600",
    "overwrite_on_install": "0",
}


def data_dir() -> Path:
    override = os.environ.get("TSCMM_DATA")
    if override:
        path = Path(override)
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "tsc-mod-manager"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "modmanager.db"


def staging_dir() -> Path:
    path = data_dir() / "staging"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backups_dir() -> Path:
    path = data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def trash_dir() -> Path:
    path = data_dir() / "trash"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_scanner_state_path() -> str:
    """Where TscRouteScanner stores state.json (AppStateStore.cs)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return str(Path(base) / "TscRouteScanner" / "state.json")
    return str(Path.home() / ".local" / "share" / "TscRouteScanner" / "state.json")


def _steam_railworks_candidates() -> list[Path]:
    candidates: list[Path] = []
    vdf_roots: list[Path] = []
    if os.name == "nt":
        for env in ("ProgramFiles(x86)", "ProgramFiles"):
            base = os.environ.get(env)
            if base:
                vdf_roots.append(Path(base) / "Steam" / "steamapps" / "libraryfolders.vdf")
        for drive in "CDEFGH":
            vdf_roots.append(Path(f"{drive}:\\Steam\\steamapps\\libraryfolders.vdf"))
            vdf_roots.append(Path(f"{drive}:\\Program Files (x86)\\Steam\\steamapps\\libraryfolders.vdf"))
    for vdf in vdf_roots:
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in re.finditer(r'"path"\s+"([^"]+)"', text):
            library = Path(match.group(1).replace("\\\\", "\\"))
            candidates.append(library / "steamapps" / "common" / "RailWorks")
    if os.name == "nt":
        for drive in "CDEFGH":
            candidates.append(Path(f"{drive}:\\Steam\\steamapps\\common\\RailWorks"))
            candidates.append(Path(f"{drive}:\\Program Files (x86)\\Steam\\steamapps\\common\\RailWorks"))
    return candidates


def detect_railworks(store) -> tuple[str, str]:
    """Return (path, reason). Never raises."""
    configured = store.get_setting("railworks_root", "")
    if configured and Path(configured).is_dir():
        return configured, "configured"
    for candidate in _steam_railworks_candidates():
        try:
            if candidate.is_dir():
                return str(candidate), "detected"
        except OSError:
            continue
    return configured or DEFAULT_RAILWORKS, "not-found"


def find_sevenzip(store) -> str | None:
    configured = store.get_setting("sevenzip_path", "").strip()
    if configured and Path(configured).is_file():
        return configured
    import shutil

    found = shutil.which("7z") or shutil.which("7za") or shutil.which("7zz")
    if found:
        return found
    candidates = []
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                candidates.append(Path(base) / "7-Zip" / "7z.exe")
        candidates.append(Path(r"C:\Program Files\7-Zip\7z.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def parse_library_roots(value: str | list[str]) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        try:
            parsed = json.loads(value or "[]")
            items = parsed if isinstance(parsed, list) else [str(parsed)]
        except (json.JSONDecodeError, TypeError):
            items = [line.strip() for line in (value or "").splitlines()]
    roots: list[str] = []
    for item in items:
        text = str(item).strip().strip('"')
        if text:
            roots.append(text)
    return roots
