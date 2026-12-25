"""RailWorks registry support (Windows only).

This module reproduces the *behaviour* of the vendor's ``RW3RegFix`` helper:
it writes the two ``REG_SZ`` values under

    HKEY_LOCAL_MACHINE\\SOFTWARE\\Railsimulator.com\\RailWorks

(``Install_Path`` and ``EXE_Path``). It never deletes the key or any other
value, never touches the Steam key, and never runs the vendor executable.

Writing ``HKLM`` requires administrator rights, so the write is performed by
an elevated child process started through ``ShellExecuteW("runas", ...)``.
The helper is started as an absolute script path with ``-I`` (isolated mode:
no cwd/script directory, no ``PYTHON*`` environment variables), with the
application root as the fixed working directory, and a private temp directory
holding the request and result JSON. It never uses ``-m`` or a module name, so
a shadow ``tscmod`` in the inherited cwd cannot hijack the elevated process.
``winreg`` is imported lazily so this module still imports (and is testable)
on non-Windows hosts; all registry entry points raise
:class:`RegistryUnsupported` there.
"""
from __future__ import annotations

import json
import ntpath
import os
import stat
import sys
import tempfile
import time
import uuid
from pathlib import Path

SUBKEY = r"SOFTWARE\Railsimulator.com\RailWorks"
INSTALL_VALUE = "Install_Path"
EXE_VALUE = "EXE_Path"
EXE_NAME = "RailWorks.exe"
HIVE_NAME = "HKEY_LOCAL_MACHINE"

MAX_RESULT_BYTES = 8192
POLL_INTERVAL = 0.2
DEFAULT_TIMEOUT = 120.0

# (label, winreg flag attribute). Both views are read and written: the vendor
# tool and 32-bit Steam-era consumers read the 32-bit view, newer readers may
# use the 64-bit view.
VIEWS = (("32", "KEY_WOW64_32KEY"), ("64", "KEY_WOW64_64KEY"))


class RegistryUnsupported(RuntimeError):
    """The Windows registry is not available on this platform."""


# ---------------------------------------------------------------------------
# Platform / winreg access


def _is_windows() -> bool:
    return os.name == "nt"


def _winreg():
    """Import winreg lazily; only Windows has it."""
    if not _is_windows():
        raise RegistryUnsupported("The Windows registry is only available on Windows.")
    import winreg  # noqa: PLC0415 - deliberately lazy for Linux test runs

    return winreg


def _flag(winreg, attribute: str) -> int:
    return int(getattr(winreg, attribute))


# ---------------------------------------------------------------------------
# Path helpers


def normalize_install_path(root: str) -> str:
    """Return an absolute Windows path with exactly one trailing separator.

    The vendor tool stores ``...\\railworks\\`` (trailing backslash). Forward
    slashes, ``.`` and ``..`` are collapsed; the result is not resolved against
    the host filesystem so the value is identical regardless of platform.
    """
    raw = str(root or "").strip().strip('"')
    if not raw:
        raise ValueError("No RailWorks folder path was given.")
    path = ntpath.normpath(raw)
    if not ntpath.isabs(path):
        path = ntpath.abspath(path)
    return path.rstrip("\\") + "\\"


def expected_exe_path(root: str) -> str:
    """Return ``<root>\\RailWorks.exe`` for the normalised install path."""
    return normalize_install_path(root) + EXE_NAME


def _same_path(value: str, other: str) -> bool:
    """Compare two Windows paths ignoring case and a trailing separator."""
    try:
        left = ntpath.normcase(ntpath.normpath(str(value))).rstrip("\\")
        right = ntpath.normcase(ntpath.normpath(str(other))).rstrip("\\")
    except (TypeError, ValueError):
        return False
    return bool(left) and left == right


def _is_link(path: Path) -> bool:
    """True for a symbolic link or a Windows reparse point (junction)."""
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if getattr(info, "st_file_attributes", 0) & reparse:
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction):
        try:
            return bool(is_junction())
        except OSError:
            return False
    return False


def _exe_present(install_path: str) -> bool:
    if not install_path:
        return False
    try:
        return (Path(install_path) / EXE_NAME).is_file()
    except OSError:
        return False


def validate_root(root: str) -> tuple[str, Path]:
    """Validate a RailWorks folder before any elevation is attempted.

    The folder must exist, be a directory, and contain ``RailWorks.exe``.
    Returns ``(normalised_install_path, filesystem_path)`` or raises
    :class:`ValueError` with a message suitable for the API.
    """
    raw = str(root or "").strip().strip('"')
    if not raw:
        raise ValueError("No RailWorks folder was given.")
    candidate = Path(raw).expanduser()
    try:
        if _is_link(candidate):
            raise ValueError("The RailWorks path is a link; choose the real game folder.")
        if not candidate.exists():
            raise ValueError(f"The RailWorks folder does not exist: {raw}")
        if not candidate.is_dir():
            raise ValueError("The selected path is a file, not the RailWorks folder.")
        exe_candidate = candidate / EXE_NAME
        if _is_link(exe_candidate):
            raise ValueError(f"{EXE_NAME} is a link; choose the real game folder.")
        if not exe_candidate.is_file():
            raise ValueError(f"The folder does not contain {EXE_NAME}.")
    except OSError as exc:
        raise ValueError(f"The RailWorks folder cannot be checked ({exc.__class__.__name__}).") from exc
    return normalize_install_path(raw), candidate


# ---------------------------------------------------------------------------
# Reading


def _query_string(winreg, key, name: str) -> str:
    try:
        value, kind = winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        raise ValueError(f"{name} is not set in this registry view.") from None
    if kind != winreg.REG_SZ or not isinstance(value, str):
        raise ValueError(f"{name} is not a REG_SZ string in this registry view.")
    return value


def read_values() -> dict:
    """Read both values from the 32-bit and 64-bit registry views.

    Returns ``{"views", "install_path", "exe_path", "source_view"}``. A missing
    key or access-denied in one view is reported per view and never raises for
    that reason; a platform without ``winreg`` raises :class:`RegistryUnsupported`.
    """
    winreg = _winreg()
    views: dict[str, dict] = {}
    for label, flag_name in VIEWS:
        entry = {"ok": False, "install_path": "", "exe_path": "", "error": None}
        try:
            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, SUBKEY, 0,
                winreg.KEY_READ | _flag(winreg, flag_name),
            )
        except FileNotFoundError:
            entry["error"] = "Key not present in this registry view."
        except PermissionError:
            entry["error"] = "Access denied while reading this registry view."
        except OSError as exc:
            entry["error"] = f"Could not open this registry view ({exc.__class__.__name__})."
        else:
            try:
                install = _query_string(winreg, key, INSTALL_VALUE)
                exe = _query_string(winreg, key, EXE_VALUE)
                entry.update(ok=True, install_path=install, exe_path=exe)
            except (ValueError, OSError) as exc:
                entry["error"] = str(exc) or "Could not read this registry view."
            finally:
                try:
                    winreg.CloseKey(key)
                except OSError:
                    pass
        views[label] = entry

    source = ""
    chosen = ""
    for label, _ in VIEWS:
        entry = views[label]
        if not entry["ok"] or not entry["install_path"]:
            continue
        if not chosen:
            chosen = label
            source = label
        if _exe_present(entry["install_path"]):
            source = label
            break

    install_path = views[source]["install_path"] if source else ""
    exe_path = views[source]["exe_path"] if source else ""
    return {
        "views": views,
        "install_path": install_path,
        "exe_path": exe_path,
        "source_view": source,
    }


# ---------------------------------------------------------------------------
# Writing


def write_values(root: str) -> dict:
    """Write ``Install_Path``/``EXE_Path`` as REG_SZ into both registry views.

    Each view is attempted independently; a failure in one does not abort the
    other. The result is ``ok`` only when both views succeeded, ``partial``
    when one did, and ``failed`` when none did. Only this subkey and these two
    value names are ever touched.
    """
    winreg = _winreg()
    install_path = normalize_install_path(root)
    exe_path = expected_exe_path(root)
    views: dict[str, dict] = {}
    for label, flag_name in VIEWS:
        entry = {"ok": False, "error": None}
        try:
            key = winreg.CreateKeyEx(
                winreg.HKEY_LOCAL_MACHINE, SUBKEY, 0,
                winreg.KEY_SET_VALUE | _flag(winreg, flag_name),
            )
        except OSError as exc:
            entry["error"] = f"Could not open the {label}-bit view for writing ({exc.__class__.__name__})."
        else:
            try:
                winreg.SetValueEx(key, INSTALL_VALUE, 0, winreg.REG_SZ, install_path)
                winreg.SetValueEx(key, EXE_VALUE, 0, winreg.REG_SZ, exe_path)
                entry["ok"] = True
            except OSError as exc:
                entry["error"] = f"Could not write the {label}-bit view ({exc.__class__.__name__})."
            finally:
                try:
                    winreg.CloseKey(key)
                except OSError:
                    pass
        views[label] = entry

    succeeded = sum(1 for entry in views.values() if entry["ok"])
    status = "ok" if succeeded == len(views) else ("partial" if succeeded else "failed")
    failed = [f"{label}-bit view" for label, entry in views.items() if not entry["ok"]]
    error = None
    if status == "partial":
        error = "Only part of the registry was updated; " + ", ".join(failed) + " failed."
    elif status == "failed":
        error = "The registry could not be updated."
    return {
        "ok": status == "ok",
        "status": status,
        "views": views,
        "install_path": install_path,
        "exe_path": exe_path,
        "error": error,
    }


def _values_match(root: str, read: dict) -> bool:
    """Are both views present and already pointing at this root?"""
    try:
        install_path = normalize_install_path(root)
        exe_path = expected_exe_path(root)
    except ValueError:
        return False
    views = read.get("views") or {}
    if not views:
        return False
    for label, _ in VIEWS:
        entry = views.get(label) or {}
        if not entry.get("ok"):
            return False
        if not _same_path(entry.get("install_path") or "", install_path):
            return False
        if not _same_path(entry.get("exe_path") or "", exe_path):
            return False
    return True


# ---------------------------------------------------------------------------
# Status


def status(root: str = "") -> dict:
    """Describe the registry state for the UI; never raises."""
    result = {
        "supported": _is_windows(),
        "platform": sys.platform,
        "readable": False,
        "status_error": None,
        "install_path": "",
        "exe_path": "",
        "views": {},
        "matches_saved_root": False,
        "exe_exists": False,
        "needs_elevation": False,
        "already_correct": False,
        "error": None,
    }
    if not _is_windows():
        result["error"] = "The Windows registry is only available on Windows."
        return result
    try:
        read = read_values()
    except Exception as exc:  # report, never crash the settings view
        message = (
            f"Could not read the registry ({exc.__class__.__name__})."
            if not isinstance(exc, RegistryUnsupported)
            else str(exc)
        )
        result.update({
            "supported": True,
            "readable": False,
            "status_error": message,
            "error": message,
            "needs_elevation": True,
        })
        return result

    install_path = read.get("install_path") or ""
    exe_path = read.get("exe_path") or ""
    result.update({
        "supported": True,
        "readable": True,
        "status_error": None,
        "views": read.get("views") or {},
        "install_path": install_path,
        "exe_path": exe_path,
        "exe_exists": _exe_present(install_path) if install_path else False,
    })
    saved = str(root or "").strip()
    if saved and install_path:
        result["matches_saved_root"] = _same_path(install_path, saved)
    if saved:
        result["already_correct"] = _values_match(saved, read)
        result["needs_elevation"] = not result["already_correct"]
    else:
        result["needs_elevation"] = True
    return result


# ---------------------------------------------------------------------------
# Elevation


_SHELL_ERRORS = {
    0: "Windows ran out of memory while starting the elevated helper.",
    2: "The elevated helper file was not found.",
    3: "The elevated helper path was not found.",
    5: "Elevation was cancelled or denied by Windows.",
    8: "Windows ran out of memory while starting the elevated helper.",
    26: "The elevated helper could not be shared.",
    27: "The elevated helper file association is incomplete.",
    28: "The elevation request timed out.",
    29: "Windows could not start the elevated helper (DDE busy).",
    30: "Windows could not start the elevated helper (DDE failure).",
    31: "The elevated helper could not be opened for writing.",
    32: "Windows could not load the elevated helper.",
}


def _shell_error(code: int) -> str:
    return _SHELL_ERRORS.get(
        int(code), f"Windows could not start the elevated helper (ShellExecuteW error {int(code)})."
    )


def _helper_script() -> Path:
    """Absolute path of this helper script, independent of cwd/PYTHONPATH."""
    return Path(__file__).resolve()


def _app_root() -> Path:
    """Fixed working directory for the elevated helper (application root)."""
    return _helper_script().parent.parent


def _shell_execute(params: str) -> int:
    """Start the elevated helper. Tests replace this with a stub."""
    import ctypes  # noqa: PLC0415 - Windows-only call, imported at use time

    return int(ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, params, str(_app_root()), 1,
    ))


def _shell_params(request_path: str, result_path: str) -> str:
    """Fixed command line: absolute script + isolated Python, never ``-m``."""
    script = _helper_script()
    return f'-I "{script}" --request "{request_path}" --result "{result_path}"'


def _views_confirmed(views) -> bool:
    if not isinstance(views, dict):
        return False
    for label, _ in VIEWS:
        entry = views.get(label)
        if not isinstance(entry, dict) or entry.get("ok") is not True:
            return False
    return True


def _read_result_file(
    path: str, *, expected_install: str = "", expected_exe: str = "", nonce: str | None = None,
) -> dict:
    """Parse the elevated helper's result file with strict shape checks."""
    failure = {"ok": False, "views": {}, "install_path": "", "exe_path": ""}
    try:
        info = os.lstat(path)
    except OSError:
        return {**failure, "error": "The elevated helper did not leave a readable result."}
    if stat.S_ISLNK(info.st_mode):
        return {**failure, "error": "The elevation result was a link; refusing to trust it."}
    if not stat.S_ISREG(info.st_mode):
        return {**failure, "error": "The elevation result was not a regular file."}
    if info.st_size > MAX_RESULT_BYTES:
        return {**failure, "error": "The elevation result was too large; refusing to trust it."}
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_RESULT_BYTES + 1)
    except OSError:
        return {**failure, "error": "The elevation result could not be read."}
    if len(raw) > MAX_RESULT_BYTES:
        return {**failure, "error": "The elevation result was too large; refusing to trust it."}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {**failure, "error": "The elevation result could not be read."}
    if not isinstance(data, dict):
        return {**failure, "error": "The elevation result could not be read."}
    views = data.get("views")
    views = views if isinstance(views, dict) else {}
    install_path = str(data.get("install_path") or "")
    exe_path = str(data.get("exe_path") or "")
    error = None
    if data.get("ok") is not True:
        error = str(data.get("error") or "The elevation helper reported a failure.")
    elif not _views_confirmed(views):
        error = "The elevation result did not confirm both registry views."
    elif expected_install and not _same_path(install_path, expected_install):
        error = "The elevation result did not match the requested folder; refusing to trust it."
    elif expected_exe and not _same_path(exe_path, expected_exe):
        error = "The elevation result did not match the requested folder; refusing to trust it."
    elif nonce is not None and data.get("nonce") != nonce:
        error = "The elevation result did not match this request; refusing to trust it."
    return {
        "ok": error is None,
        "error": error,
        "views": views,
        "install_path": install_path,
        "exe_path": exe_path,
    }


def _wait_for_result(
    path: str, timeout: float, poll_interval: float, *,
    expected_install: str = "", expected_exe: str = "", nonce: str | None = None,
) -> dict:
    deadline = time.monotonic() + max(0.0, float(timeout))
    interval = max(0.01, float(poll_interval))
    while True:
        if os.path.lexists(path):
            return _read_result_file(
                path, expected_install=expected_install, expected_exe=expected_exe, nonce=nonce,
            )
        if time.monotonic() >= deadline:
            return {
                "ok": False,
                "views": {},
                "install_path": "",
                "exe_path": "",
                "error": "The elevated helper did not finish in time. No registry change was confirmed.",
            }
        time.sleep(interval)


def register_with_elevation(
    root: str, timeout: float = DEFAULT_TIMEOUT, poll_interval: float = POLL_INTERVAL,
) -> dict:
    """Write the registry values through an elevated helper and read its result.

    The request/result files live in a private ``0700`` temp directory that is
    removed afterwards; the helper is the absolute ``tscmod/registry.py``
    script started with ``-I``, so no user-supplied text is ever interpolated
    into a command line and a shadow ``tscmod`` in the cwd is ignored.
    """
    install_path, _ = validate_root(root)
    if not _is_windows():
        raise RegistryUnsupported("The Windows registry is only available on Windows.")
    exe_path = expected_exe_path(root)
    nonce = uuid.uuid4().hex
    temp_dir = tempfile.mkdtemp(prefix="tscmm-reg-")
    try:
        try:
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass
        request_path = os.path.join(temp_dir, "request.json")
        result_path = os.path.join(temp_dir, "result.json")
        try:
            with open(request_path, "w", encoding="utf-8") as handle:
                json.dump({"root": install_path, "nonce": nonce}, handle)
        except OSError:
            return {
                "ok": False,
                "error": "Could not prepare the elevation request.",
                "views": {}, "install_path": install_path, "exe_path": exe_path,
            }
        try:
            code = _shell_execute(_shell_params(request_path, result_path))
        except OSError as exc:
            return {
                "ok": False,
                "error": f"Windows could not start the elevated helper ({exc.__class__.__name__}).",
                "views": {}, "install_path": install_path, "exe_path": exe_path,
            }
        if int(code) <= 32:
            return {
                "ok": False,
                "error": _shell_error(code),
                "views": {}, "install_path": install_path, "exe_path": exe_path,
            }
        outcome = _wait_for_result(
            result_path, timeout, poll_interval,
            expected_install=install_path, expected_exe=exe_path, nonce=nonce,
        )
        outcome.setdefault("install_path", install_path)
        outcome.setdefault("exe_path", exe_path)
        if not outcome.get("install_path"):
            outcome["install_path"] = install_path
        if not outcome.get("exe_path"):
            outcome["exe_path"] = exe_path
        return outcome
    finally:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Public entry point


def register(root: str, *, elevate: bool = True, timeout: float = DEFAULT_TIMEOUT,
             poll_interval: float = POLL_INTERVAL) -> dict:
    """Validate ``root`` and make the registry match it.

    Validation always runs first (so an invalid folder never triggers a UAC
    prompt). When both registry views already point at the folder no elevation
    is requested. ``elevate=False`` writes in-process, which normally fails
    without administrator rights; it exists for tests and troubleshooting.
    """
    install_path, _ = validate_root(root)
    if not _is_windows():
        raise RegistryUnsupported("The Windows registry is only available on Windows.")
    exe_path = expected_exe_path(root)
    try:
        read = read_values()
    except RegistryUnsupported:
        raise
    except Exception:
        read = {"views": {}, "install_path": "", "exe_path": ""}
    if _values_match(root, read):
        return {
            "ok": True,
            "status": "ok",
            "error": None,
            "views": read.get("views") or {},
            "install_path": install_path,
            "exe_path": exe_path,
            "already_correct": True,
        }
    if elevate:
        outcome = register_with_elevation(
            root, timeout=timeout, poll_interval=poll_interval,
        )
        outcome.setdefault("status", "ok" if outcome.get("ok") else "failed")
    else:
        written = write_values(install_path)
        outcome = {
            "ok": written["ok"],
            "status": written["status"],
            "error": written["error"],
            "views": written["views"],
            "install_path": written["install_path"],
            "exe_path": written["exe_path"],
        }
    outcome["already_correct"] = False
    return outcome


# ---------------------------------------------------------------------------
# Elevated child entry point


def _write_result(path: str, payload: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path)) or "."
    try:
        fd, temp_path = tempfile.mkstemp(prefix="result-", dir=directory)
    except OSError:
        return
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(temp_path, path)
    except OSError:
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def _run_child(request_path: str, result_path: str) -> int:
    payload = {"ok": False, "error": None, "views": {}, "install_path": "", "exe_path": "", "nonce": ""}
    code = 1
    try:
        if not _is_windows():
            payload["error"] = "The Windows registry is only available on Windows."
            return 2
        try:
            with open(request_path, "rb") as handle:
                raw = handle.read(MAX_RESULT_BYTES + 1)
        except OSError:
            raise ValueError("The elevation request could not be read.") from None
        if len(raw) > MAX_RESULT_BYTES:
            raise ValueError("The elevation request was too large.")
        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("The elevation request could not be read.") from None
        if not isinstance(request, dict):
            raise ValueError("The elevation request could not be read.")
        if isinstance(request.get("nonce"), str):
            payload["nonce"] = request["nonce"]
        root = request.get("root")
        if not isinstance(root, str) or not root.strip():
            raise ValueError("The elevation request did not name a RailWorks folder.")
        # Re-validate inside the elevated process: the parent's check happened
        # before the UAC prompt and must not be trusted on its own.
        validate_root(root)
        written = write_values(root)
        payload.update({
            "ok": written["ok"],
            "error": written["error"],
            "views": written["views"],
            "install_path": written["install_path"],
            "exe_path": written["exe_path"],
        })
        code = 0 if written["ok"] else 1
    except RegistryUnsupported as exc:
        payload["error"] = str(exc)
        code = 2
    except ValueError as exc:
        payload["error"] = str(exc)
        code = 1
    except OSError as exc:
        payload["error"] = f"The registry could not be updated ({exc.__class__.__name__})."
        code = 1
    finally:
        _write_result(result_path, payload)
    return code


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="tscmod.registry",
        description="Write the RailWorks registry values (elevated helper).",
    )
    parser.add_argument("--request", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)
    return _run_child(args.request, args.result)


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())
