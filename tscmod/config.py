"""Persistent configuration and platform paths."""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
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


def _sevenzip_windows_dirs() -> list[Path]:
    if sys.platform != "win32":
        return []
    bases = [os.environ.get(key) for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
    drive = os.environ.get("SystemDrive", "C:")
    bases.extend((f"{drive}\\Program Files", f"{drive}\\Program Files (x86)"))
    if local_app_data := os.environ.get("LOCALAPPDATA"):
        bases.append(str(Path(local_app_data) / "Programs"))
    return [Path(base) / "7-Zip" for base in bases if base]


def _sevenzip_supports_rar(executable: str) -> bool:
    # Do not infer capability from a filename: some distro builds or packages
    # omit the RAR codec, and a manually configured full CLI may be renamed.
    try:
        probe = subprocess.run(
            [executable, "i", "-sccUTF-8"], capture_output=True, timeout=5,
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    if probe.returncode:
        return False
    formats = set()
    in_formats = False
    for line in probe.stdout.splitlines():
        line = line.strip()
        if line == b"Formats:":
            in_formats = True
        elif in_formats and line.endswith(b":"):
            break
        elif in_formats:
            match = re.search(rb"\s(Rar5?)\s+rar(?:\s|$)", line)
            if match:
                formats.add(match[1])
    return {b"Rar", b"Rar5"} <= formats


def find_sevenzip(store, *, for_rar: bool = False) -> str | None:
    """Resolve the configured CLI or discover a full CLI before standalone 7za.

    RAR additionally requires advertised RAR/RAR5 support. 7za remains a
    fallback for other callers, never for RAR.
    """
    full_names = ("7z.exe", "7zz.exe", "7z", "7zz") if sys.platform == "win32" else ("7z", "7zz")
    limited_names = ("7za.exe", "7za") if sys.platform == "win32" else ("7za",)
    configured = os.path.expandvars(str(store.get_setting("sevenzip_path", "") or "").strip().strip('"'))
    seen: set[str] = set()

    def accept(candidate: str | Path | None) -> str | None:
        if not candidate:
            return None
        try:
            path = Path(candidate).expanduser().absolute()
            if not path.is_file() or not os.access(path, os.X_OK):
                return None
        except (OSError, RuntimeError, ValueError):
            return None
        name = path.name.casefold()
        if for_rar and name in {"7za", "7za.exe", "7zr", "7zr.exe", "7zg.exe", "7zfm.exe"}:
            return None
        if sys.platform == "win32" and path.suffix.casefold() != ".exe":
            return None
        key = os.path.normcase(str(path))
        if key in seen:
            return None
        seen.add(key)
        return str(path) if not for_rar or _sevenzip_supports_rar(str(path)) else None

    if configured:
        try:
            path = Path(configured).expanduser()
            if path.is_dir():
                for name in (*full_names, *(limited_names if not for_rar else ())):
                    if selected := accept(path / name):
                        return selected
            else:
                if selected := accept(path):
                    return selected
                if path.name == configured and (selected := accept(shutil.which(configured))):
                    return selected
        except (OSError, RuntimeError, ValueError):
            pass

    for name in full_names:
        if selected := accept(shutil.which(name)):
            return selected
    for directory in _sevenzip_windows_dirs():
        for name in full_names:
            if selected := accept(directory / name):
                return selected
    if not for_rar:
        for name in limited_names:
            if selected := accept(shutil.which(name)):
                return selected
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
