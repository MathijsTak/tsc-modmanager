"""Persistent configuration and platform paths."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

APP_NAME = "TscModManager"
DEFAULT_RAILWORKS = r"D:\Steam\steamapps\common\RailWorks"
_APP_ROOT = Path(__file__).absolute().parent.parent
_SEVENZIP_VENDOR = Path("vendor", "7zip")
_SEVENZIP_BUNDLE = _SEVENZIP_VENDOR / "windows-x64"
# Official 7-Zip 26.06 Windows AMD64 payload; independently checked in S8-01.
_SEVENZIP_BUNDLE_PINS = {
    "7z.exe": (574464, "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76"),
    "7z.dll": (1897984, "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e"),
}
_SEVENZIP_BUNDLE_NOTICES = frozenset({"License.txt"})
_SEVENZIP_VENDOR_NOTICES = frozenset({"NOTICE.txt", "LGPL-2.1.txt", "unRarLicense.txt"})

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


def _native_windows_x64() -> bool:
    if sys.platform != "win32" or os.name != "nt":
        return False
    # Query the OS's native machine (not an environment variable or a Python
    # process architecture that may be emulated on Windows ARM64).
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        identify = kernel.IsWow64Process2
    except AttributeError:
        return False  # No reliable native-architecture result on older Windows.
    identify.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT))
    identify.restype = wintypes.BOOL
    current_process = kernel.GetCurrentProcess
    current_process.restype = wintypes.HANDLE
    process, native = wintypes.USHORT(), wintypes.USHORT()
    return bool(identify(current_process(), ctypes.byref(process), ctypes.byref(native)) and native.value == 0x8664)


def _plain_entry(path: Path, is_type):
    info = path.lstat()
    if not is_type(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError("Unsafe 7-Zip bundle entry")
    return info


@contextmanager
def _hold_windows_entry(path: Path):
    """Deny write/delete sharing on each pinned file for the child's lifetime.

    Directory handles also prevent renaming the validated path components.
    The installed app directory must still be controlled by the app operator:
    handles do not lock the namespace against creation of new child entries.
    """
    if os.name != "nt":  # Synthetic tests on a non-Windows host.
        yield
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    # For files: GENERIC_READ and FILE_SHARE_READ (deny writes and deletes).
    # For directories: FILE_READ_ATTRIBUTES and read/write sharing (deny renames).
    # OPEN_EXISTING,
    # FILE_FLAG_BACKUP_SEMANTICS (directories) | FILE_FLAG_OPEN_REPARSE_POINT.
    access, share = (0x80, 3) if path.is_dir() else (0x80000000, 1)
    handle = open_file(str(path), access, share, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        close_handle(handle)


@contextmanager
def _verified_sevenzip_bundle():
    if not _native_windows_x64():
        raise OSError("The 7-Zip bundle requires native Windows x64")
    bundle = _APP_ROOT / _SEVENZIP_BUNDLE
    with ExitStack() as held:
        # Walk from the filesystem root without resolving away symlinks or
        # junctions; on Windows lstat exposes the reparse flag as well.
        for path in (*reversed(bundle.parents), bundle):
            _plain_entry(path, stat.S_ISDIR)
            if path == _APP_ROOT or _APP_ROOT in path.parents:
                held.enter_context(_hold_windows_entry(path))
                _plain_entry(path, stat.S_ISDIR)
        vendor_entries = {p.name: p for p in bundle.parent.iterdir()}
        if bundle.name not in vendor_entries or vendor_entries.keys() - {bundle.name} - _SEVENZIP_VENDOR_NOTICES:
            raise OSError("Unexpected 7-Zip vendor contents")
        for name in vendor_entries.keys() & _SEVENZIP_VENDOR_NOTICES:
            _plain_entry(vendor_entries[name], stat.S_ISREG)
        entries = {p.name: p for p in bundle.iterdir()}
        required = _SEVENZIP_BUNDLE_PINS.keys()
        if not required <= entries.keys() <= (required | _SEVENZIP_BUNDLE_NOTICES):
            raise OSError("Unexpected 7-Zip bundle contents")
        for name, path in entries.items():
            _plain_entry(path, stat.S_ISREG)
            if name in _SEVENZIP_BUNDLE_NOTICES:
                continue  # Release engineering checks notices; they are never opened or loaded here.
            held.enter_context(_hold_windows_entry(path))
            info = _plain_entry(path, stat.S_ISREG)
            size, digest = _SEVENZIP_BUNDLE_PINS[name]
            if info.st_size != size or info.st_nlink != 1:
                raise OSError("Unexpected 7-Zip binary size or link count")
            with path.open("rb") as stream:
                data = stream.read(size + 1)
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise OSError("7-Zip bundle integrity check failed")
        if {p.name for p in bundle.iterdir()} != entries.keys():
            raise OSError("7-Zip bundle inventory changed during verification")
        yield bundle


def _is_sevenzip_vendor_path(path: Path) -> bool:
    root = _APP_ROOT / _SEVENZIP_VENDOR
    lexical = Path(os.path.normpath(path.absolute()))
    # Both lexical and canonical checks: a link into or out of the reserved
    # bundle location must not turn a rejected bundle into an external tool.
    if _windows_path_without_prefix(lexical).is_relative_to(_windows_path_without_prefix(root)):
        return True
    try:
        resolved_root = root.resolve(strict=True)
    except (OSError, RuntimeError):
        resolved_root = root  # A missing/broken bundle must not disable external 7-Zip.
    try:
        resolved_path = path.resolve(strict=True)
    except RuntimeError as exc:
        raise OSError("Unresolvable 7-Zip executable path") from exc
    return _windows_path_without_prefix(resolved_path).is_relative_to(_windows_path_without_prefix(resolved_root))


def _windows_path_without_prefix(path):
    text = str(path)
    if text[:8].casefold() == "\\\\?\\unc\\":
        return type(path)("\\\\" + text[8:])
    if text.startswith("\\\\?\\") and text[5:7] == ":\\":
        return type(path)(text[4:])
    return path


def _is_windows_executable_path(path: Path) -> bool:
    windows_path = PureWindowsPath(str(path))
    if windows_path.drive.startswith("\\\\.\\"):
        return False  # An NT device path is not an installed executable.
    return (path.is_absolute() and path.suffix.casefold() == ".exe"
            and not any(":" in part for part in path.parts[1:]))  # No alternate data streams.


def _windows_sevenzip_launch_options(directory: Path) -> dict:
    # Never start a CLI in the caller's working directory or ask the Windows
    # DLL loader to consult PATH for dependencies outside the installation.
    return {"cwd": directory, "env": {**os.environ, "PATH": ""}}


@contextmanager
def sevenzip_launch_options(executable: str):
    """Recheck and hold a bundled binary through each actual subprocess use."""
    path = Path(executable)
    bundle_path = _APP_ROOT / _SEVENZIP_BUNDLE / "7z.exe"
    if str(path) == str(bundle_path):
        with _verified_sevenzip_bundle() as bundle:
            yield _windows_sevenzip_launch_options(bundle)
    elif sys.platform == "win32":
        if not _is_windows_executable_path(path) or _is_sevenzip_vendor_path(path):
            raise OSError("Unverified 7-Zip executable path")
        yield _windows_sevenzip_launch_options(path.parent)
    else:
        yield {}


def _windows_sevenzip_path_candidates(name: str):
    # shutil.which on Windows can prepend the current directory, consult
    # PATHEXT and return only the first result (even if rejected later).
    if Path(name).suffix.casefold() != ".exe":
        return
    for item in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(item.strip().strip('"'))
        if directory.is_absolute():
            yield directory / name


def _sevenzip_supports_rar(executable: str, **launch_options) -> bool:
    # Do not infer capability from a filename: some distro builds or packages
    # omit the RAR codec, and a manually configured full CLI may be renamed.
    try:
        probe = subprocess.run(
            [executable, "i", "-sccUTF-8"], capture_output=True, timeout=5,
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **launch_options,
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
    """Prefer the verified Windows bundle for RAR, then configured and external CLIs.

    The packaged Windows CLI is auto-selected only on the validated RAR path;
    generic extraction stays on operator-provisioned tools. RAR additionally
    requires advertised RAR/RAR5 support. 7za remains a fallback for other
    callers, never for RAR.
    """
    windows = sys.platform == "win32"
    if windows and for_rar:
        try:
            bundled = str(_APP_ROOT / _SEVENZIP_BUNDLE / "7z.exe")
            with sevenzip_launch_options(bundled) as options:
                if _sevenzip_supports_rar(bundled, **options):
                    return bundled
        except OSError:
            pass  # Source installs and unsupported Windows can use external tools.

    full_names = ("7z.exe", "7zz.exe") if windows else ("7z", "7zz")
    limited_names = ("7za.exe",) if windows else ("7za",)
    configured = os.path.expandvars(str(store.get_setting("sevenzip_path", "") or "").strip().strip('"'))
    seen: set[str] = set()

    def accept(candidate: str | Path | None) -> str | None:
        if not candidate:
            return None
        try:
            path = Path(candidate).expanduser()
            if windows and not _is_windows_executable_path(path):
                return None
            path = path.absolute()
            if not path.is_file() or not os.access(path, os.X_OK):
                return None
            if windows and _is_sevenzip_vendor_path(path):
                return None
        except (OSError, RuntimeError, ValueError):
            return None
        limited = {"7za", "7za.exe", "7zr", "7zr.exe", "7zg.exe", "7zfm.exe"}
        if for_rar and path.name.casefold() in limited:
            return None
        if windows:
            try:
                path = path.resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                return None
            if not _is_windows_executable_path(path) or (for_rar and path.name.casefold() in limited):
                return None
        key = os.path.normcase(str(path))
        if key in seen:
            return None
        seen.add(key)
        if not for_rar:
            return str(path)
        try:
            with sevenzip_launch_options(str(path)) as options:
                return str(path) if _sevenzip_supports_rar(str(path), **options) else None
        except OSError:
            return None

    def on_path(name: str) -> str | None:
        if windows:
            for candidate in _windows_sevenzip_path_candidates(name):
                if selected := accept(candidate):
                    return selected
            return None
        return accept(shutil.which(name))

    if configured:
        try:
            path = Path(configured).expanduser()
            if (not windows or path.is_absolute()) and path.is_dir():
                for name in (*full_names, *(limited_names if not for_rar else ())):
                    if selected := accept(path / name):
                        return selected
            else:
                if selected := accept(path):
                    return selected
                if path.name == configured:
                    name = configured + ".exe" if windows and not path.suffix else configured
                    if selected := on_path(name):
                        return selected
        except (OSError, RuntimeError, ValueError):
            pass

    for name in full_names:
        if selected := on_path(name):
            return selected
    for directory in _sevenzip_windows_dirs():
        for name in full_names:
            if selected := accept(directory / name):
                return selected
    if not for_rar:
        for name in limited_names:
            if selected := on_path(name):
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
