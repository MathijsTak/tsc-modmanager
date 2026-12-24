"""Persistent configuration and platform paths."""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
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
    "fresh_start": "0",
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
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def db_path() -> Path:
    return data_dir() / "modmanager.db"


def data_parent() -> Path:
    """Parent folder under which data directories (including fresh ones) live."""
    override = os.environ.get("TSCMM_DATA")
    if override:
        return Path(override).expanduser().absolute().parent
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def fresh_data_dir(parent: str | Path | None = None, *, now: datetime | None = None) -> Path:
    """Create and return a unique timestamped Fresh Start data directory.

    The name is ``TscModManager-Fresh-YYYYMMDD-HHMMSS`` (UTC). If that directory
    already exists (for example two launches in the same second), ``-2``, ``-3``
    and so on are appended. Raises OSError when the directory cannot be created.
    """
    base_parent = Path(parent).expanduser() if parent not in (None, "") else data_parent()
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base_parent.mkdir(parents=True, exist_ok=True)
    base_name = f"{APP_NAME}-Fresh-{stamp}"
    for suffix in range(0, 1000):
        name = base_name if suffix == 0 else f"{base_name}-{suffix + 1}"
        candidate = base_parent / name
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        if os.name != "nt":
            try:
                os.chmod(candidate, 0o700)
            except OSError:
                pass
        return candidate
    raise OSError(f"Could not create a unique fresh data directory under {base_parent}")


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


def inspect_railworks(root: str) -> dict:
    """Describe whether a path looks like a usable Train Simulator root."""
    result = {
        "configured": bool(str(root or "").strip()),
        "path": str(root or ""),
        "exists": False,
        "is_dir": False,
        "has_assets": False,
        "has_content": False,
        "has_serz": False,
        "valid": False,
        "message": "No RailWorks folder saved yet.",
    }
    if not result["configured"]:
        return result
    path = Path(result["path"])
    try:
        mode = path.stat().st_mode
        result["exists"] = True
        result["is_dir"] = stat.S_ISDIR(mode)
    except PermissionError as exc:
        result["message"] = f"RailWorks folder is not accessible (permission denied): {exc}"
        return result
    except OSError as exc:
        result["message"] = f"RailWorks folder does not exist or the drive/share is offline: {exc}"
        return result
    if not result["is_dir"]:
        result["message"] = "The selected path is a file, not a folder. Choose the RailWorks folder itself."
        return result
    try:
        names = {entry.name.casefold(): entry for entry in path.iterdir()}
    except OSError as exc:
        result["message"] = f"Cannot list the RailWorks folder: {exc}"
        return result
    result["has_assets"] = "assets" in names and names["assets"].is_dir()
    content = names.get("content")
    result["has_content"] = bool(content and content.is_dir() and (content / "Routes").is_dir())
    serz = names.get("serz.exe")
    result["has_serz"] = bool(serz and serz.is_file())
    result["valid"] = result["has_assets"] or result["has_content"]
    if result["valid"]:
        bits = []
        if result["has_assets"]:
            bits.append("Assets")
        if result["has_content"]:
            bits.append("Content/Routes")
        result["message"] = "Valid RailWorks folder (" + ", ".join(bits) + " found)" + (
            "; serz.exe available" if result["has_serz"] else
            "; serz.exe not found (only XML-like .bin files can be scanned)"
        )
    else:
        result["message"] = (
            "Folder exists, but neither Assets nor Content/Routes was found. "
            "Choose the RailWorks folder itself (the one containing Assets and Content)."
        )
    return result


def resolve_railworks_root(value: str) -> str:
    """Accept the RailWorks folder, or a parent folder that directly contains it."""
    text = str(value or "").strip().strip('"')
    if not text:
        return ""
    path = Path(text)
    if inspect_railworks(text)["valid"]:
        return str(path)
    try:
        child = path / "RailWorks"
        if inspect_railworks(str(child))["valid"]:
            return str(child)
    except OSError:
        pass
    return str(path)


def detect_railworks(store) -> tuple[str, str]:
    """Return (path, reason). Never raises."""
    configured = store.get_setting("railworks_root", "")
    if configured and inspect_railworks(configured)["valid"]:
        return configured, "configured"
    for candidate in _steam_railworks_candidates():
        try:
            if inspect_railworks(str(candidate))["valid"]:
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
