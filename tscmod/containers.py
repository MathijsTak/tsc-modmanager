"""Container sniffing and extraction for TSC mod packages.

Supported inputs:
  * .zip / .rwp / .rpk / .rdp  (zip container; RWP/RDP are zip-based in practice)
  * .7z / .rar                  (via 7-Zip if present)
  * .exe                        (via 7-Zip payload extraction, else run+capture)
  * a plain folder

All extraction refuses path traversal and normalises unicode/Windows-unsafe
file names before writing anything to the staging directory.
"""
from __future__ import annotations

import hashlib
import os
import queue
import re
import shutil
import subprocess
import stat
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .config import sevenzip_launch_options
from .naming import (
    UnsafePath,
    decode_legacy_zip_name,
    fs_path,
    fold,
    is_link,
    nfc,
    normalize_rel,
    prettify_name,
)

CONTAINER_EXTS = {".zip", ".rwp", ".rdp", ".rpk", ".7z", ".rar"}
EXE_EXTS = {".exe"}
DOC_EXTS = {".txt", ".md", ".nfo", ".rst", ".htm", ".html", ".doc", ".docx", ".pdf"}
TEXT_DOC_EXTS = {".txt", ".md", ".nfo", ".rst", ".htm", ".html"}
MARKER_FOLDERS = {"assets", "content", "manuals", "packageinfo"}

_ZIP_MAGIC = b"PK\x03\x04"
_7Z_MAGIC = b"7z\xbc\xaf\x27\x1c"
_RAR_MAGIC = b"Rar!"
_MZ_MAGIC = b"MZ"


@dataclass
class Entry:
    rel: str          # sanitised forward-slash path inside staging/source
    src: str          # absolute path of the extracted file (or original for folder sources)
    size: int
    original: str = ""  # original archive member name, for the plan view


@dataclass
class ExtractResult:
    kind: str
    entries: list[Entry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    needs_run: bool = False
    error: str | None = None
    archive_sha256: str = ""
    error_reason: ArchiveReason | None = None


class ArchiveReason(str, Enum):
    RAR_TOOL_MISSING = "rar_tool_missing"
    PASSWORD_REQUIRED = "archive_password_required"
    PASSWORD_INVALID = "archive_password_invalid"
    TIMEOUT = "archive_timeout"
    INVALID = "archive_invalid"
    UNSAFE = "archive_unsafe"
    LIMIT = "archive_limit"
    STAGING_FAILED = "archive_staging_failed"


_RAR_MESSAGES = {
    ArchiveReason.RAR_TOOL_MISSING: "RAR needs a full 7-Zip CLI with RAR support. Install 7-Zip and point Settings at 7z or 7zz (not 7za).",
    ArchiveReason.PASSWORD_REQUIRED: "This RAR is password protected. Enter the vendor key/password and preview again.",
    ArchiveReason.PASSWORD_INVALID: "7-Zip rejected the RAR password. Check the vendor key/password and preview again.",
    ArchiveReason.TIMEOUT: "7-Zip timed out while reading this RAR. Check the download or extract it separately and choose the extracted folder.",
    ArchiveReason.INVALID: "7-Zip could not read the RAR. It may be corrupt, incomplete, or unsupported; for encrypted archives, also check the password. Verify the download or choose the extracted folder.",
    ArchiveReason.UNSAFE: "This RAR contains unsafe or ambiguous paths or links and was not staged. Obtain a clean package from the provider.",
    ArchiveReason.LIMIT: "This RAR exceeds staging limits or available disk space. Free disk space or choose a smaller package.",
    ArchiveReason.STAGING_FAILED: "This RAR could not be staged. Check available disk space and app data folder permissions, then preview again.",
}


class ArchivePreviewError(ValueError):
    """Fixed user-facing message and stable diagnostic code, never tool output."""

    def __init__(self, reason: ArchiveReason):
        self.reason = reason.value
        super().__init__(_RAR_MESSAGES[reason])


def sniff(path: str) -> str:
    """Return one of: dir, zip, 7z, rar, exe, unknown, missing."""
    p = Path(path)
    if not p.exists():
        return "missing"
    if p.is_dir():
        return "dir"
    try:
        with open(p, "rb") as handle:
            head = handle.read(8)
    except OSError:
        return "unknown"
    if head.startswith(_MZ_MAGIC):
        return "exe"
    if Path(path).suffix.casefold() in {".zip", ".rwp", ".rdp", ".rpk"} and zipfile.is_zipfile(path):
        return "zip"
    if head.startswith(_7Z_MAGIC):
        return "7z"
    if head.startswith(_RAR_MAGIC):
        return "rar"
    if head.startswith(_MZ_MAGIC):
        return "exe"
    return "unknown"


def _walk_entries(root: Path) -> list[Entry]:
    entries: list[Entry] = []
    for dirpath, dirs, filenames in os.walk(root):
        dirs[:] = [d for d in dirs if not is_link(Path(dirpath) / d)]
        for filename in filenames:
            full = Path(dirpath) / filename
            if is_link(full) or not full.is_file():
                continue
            rel = full.relative_to(root).as_posix()
            try:
                rel = normalize_rel(rel)
                size = full.stat().st_size
            except (UnsafePath, OSError):
                continue
            entries.append(Entry(rel=rel, src=str(full), size=size, original=rel))
    entries.sort(key=lambda e: e.rel.casefold())
    return entries


def _extract_zip(source: Path, dest: Path, *, encoding: str | None = None, password: str | None = None) -> ExtractResult:
    result = ExtractResult(kind="zip")
    dest.mkdir(parents=True, exist_ok=True)
    try:
        kwargs = {"metadata_encoding": encoding} if encoding else {}
        with zipfile.ZipFile(source, **kwargs) as archive:
            entries = [i for i in archive.infolist() if not i.is_dir()]
            if len(entries) > 150_000 or sum(i.file_size for i in entries) > min(shutil.disk_usage(dest).free, 32 * 1024**3):
                raise ValueError("Archive exceeds staging limits or available disk space.")
            encrypted = any(info.flag_bits & 1 for info in entries)
            if encrypted and not password:
                raise ValueError("This package is key/password protected. Enter the vendor key and analyse again.")
            pwd = password.encode("utf-8") if password else None
            known: dict[str, tuple[str, bool]] = {}
            planned = []
            for info in entries:
                mode = stat.S_IFMT(info.external_attr >> 16)
                if mode not in (0, stat.S_IFREG):
                    raise ValueError("ZIP contains a non-regular file.")
                rel = normalize_rel(info.orig_filename)
                parts = rel.split("/")
                for count in range(1, len(parts) + 1):
                    name = "/".join(parts[:count]); key = fold(name); is_file = count == len(parts)
                    prior = known.get(key)
                    if prior and (prior != (name, False) or is_file):
                        raise ValueError(f"Duplicate or ambiguous ZIP path: {name}")
                    known[key] = name, is_file
                planned.append((info, rel))
            for info, rel in planned:
                target = dest.joinpath(*rel.split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with archive.open(info, pwd=pwd if info.flag_bits & 1 else None) as src, target.open("xb") as out:
                        shutil.copyfileobj(src, out, length=1024 * 256)
                except (RuntimeError, NotImplementedError) as exc:
                    if encrypted:
                        raise ValueError("Incorrect key/password, or the archive uses AES encryption not supported by the built-in ZIP reader.") from exc
                    raise
                result.entries.append(Entry(rel, str(target), info.file_size, info.filename))
    except (OSError, ValueError, RuntimeError, TypeError, LookupError, NotImplementedError, zipfile.BadZipFile) as exc:
        return ExtractResult(kind="zip", error=f"Cannot stage ZIP-compatible package: {exc}")
    return result


def _extract_7z(source: Path, dest: Path, sevenzip: str, password: str | None = None) -> ExtractResult:
    dest.mkdir(parents=True, exist_ok=True)
    command = [sevenzip, "x", "-y", "-bd", f"-o{dest.absolute()}"]
    if password:
        command.append(f"-p{password}")
    command.append(str(source.absolute()))
    try:
        # Capture raw bytes: 7-Zip writes its console messages in the OEM code
        # page of the Windows locale, which is not necessarily UTF-8. Decoding
        # with text=True raises inside subprocess and hides the real error.
        with sevenzip_launch_options(sevenzip) as options:
            proc = subprocess.run(
                command, capture_output=True, timeout=3600,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options,
            )
    except subprocess.TimeoutExpired:
        # Do not include the command line: it may contain a vendor password.
        return ExtractResult(kind="7z", error="7-Zip timed out while reading the package.")
    except OSError as exc:
        return ExtractResult(kind="7z", error=f"7-Zip could not be started: {exc.strerror or exc.__class__.__name__}")
    result = ExtractResult(kind="7z", entries=_walk_entries(dest))
    if proc.returncode >= 2 or (proc.returncode != 0 and not result.entries):
        stdout_text = decode_console(proc.stdout or b"")
        stderr_text = decode_console(proc.stderr or b"")
        detail = (stderr_text or stdout_text).strip().splitlines()
        text = detail[-1] if detail else f"exit {proc.returncode}"
        low = " ".join(detail).casefold()
        if "wrong password" in low or "encrypted archive" in low or "password" in low:
            result.error = ("Incorrect key/password for this package." if password
                            else "This package is key/password protected. Enter the vendor key and analyse again.")
        else:
            result.error = "7-Zip could not extract: " + text
        result.entries = []
    return result


def extract_7z_generic(source: Path, dest: Path, sevenzip: str, *, password: str | None = None) -> ExtractResult:
    """Extract a non-RAR 7-Zip-supported container."""
    return _extract_7z(source, dest, sevenzip, password)


_RAR_STAGE_BYTES = 32 * 1024**3
_RAR_MEMBER_LIMIT = 150_000
_RAR_LIST_BYTES = 96 * 1024**2
_RAR_ERROR_BYTES = 64 * 1024
_RAR_READ_BYTES = 64 * 1024
_RAR4_SIGNATURE = b"Rar!\x1a\x07\x00"
_RAR5_SIGNATURE = b"Rar!\x1a\x07\x01\x00"
_RAR_ARCHIVE_SEPARATOR = "----------"
_RAR_LIST_KEY = re.compile(r"[A-Za-z][A-Za-z0-9 _-]*")
_RAR_UNIX_MODE = re.compile(r"(?:^|\s)([bcdlps-])[rwxStTs-]{9}(?:\s|$)")


def remove_staging_tree(path: Path) -> None:
    """Dispose of app-owned staging without following links or junctions."""
    retry = False

    def allow_removal(_func, name, error):
        nonlocal retry
        if not isinstance(error[1], PermissionError):
            return
        # An archive can preserve read-only files (Windows) or directories
        # without owner traversal/write access (Unix). Never chmod a link,
        # reparse point, or a regular file shared by more than one hard link.
        try:
            member = Path(name)
            if is_link(member):
                return
            info = member.lstat()
            if os.name != "nt" and not stat.S_ISDIR(info.st_mode) and path in member.parents:
                member = member.parent
                if is_link(member):
                    return
                info = member.lstat()
            if stat.S_ISDIR(info.st_mode):
                required = stat.S_IRWXU
            elif os.name == "nt" and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                required = stat.S_IWRITE
            else:
                return
            if info.st_mode & required != required:
                member.chmod(info.st_mode | required)
                retry = True
        except OSError:
            pass

    for _ in range(3):
        retry = False
        shutil.rmtree(path, onerror=allow_removal)
        if not retry:
            return


def _rar_process(command: list[str], stdout, stderr, *, timeout: float,
                 stdout_limit: int | None = None, stderr_limit: int | None = None,
                 **launch_options) -> int:
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if stdout_limit is not None else subprocess.DEVNULL,
            stderr=subprocess.PIPE if stderr_limit is not None else subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **launch_options,
        )
    except OSError:
        raise ArchivePreviewError(ArchiveReason.RAR_TOOL_MISSING) from None

    # Use one reader per captured pipe: Windows selectors cannot wait on
    # subprocess pipes. Only completion/reason messages cross threads; neither
    # pipe is written directly to disk by the child.
    results: queue.Queue[ArchiveReason | None] = queue.Queue()

    def drain(pipe, target, remaining):
        try:
            # read1 returns available bytes rather than waiting to fill a chunk.
            while chunk := pipe.read1(min(_RAR_READ_BYTES, remaining + 1)):
                if len(chunk) > remaining:
                    if remaining:
                        target.write(chunk[:remaining])
                    results.put(ArchiveReason.LIMIT)
                    return
                target.write(chunk)
                remaining -= len(chunk)
        except (OSError, ValueError):
            results.put(ArchiveReason.STAGING_FAILED)
        else:
            results.put(None)

    readers = []
    with process:
        try:
            for pipe, target, limit in ((process.stdout, stdout, stdout_limit),
                                        (process.stderr, stderr, stderr_limit)):
                if pipe is not None:
                    reader = threading.Thread(target=drain, args=(pipe, target, limit))
                    reader.start()
                    readers.append(reader)
            for _ in readers:
                reason = results.get(timeout=max(0, deadline - time.monotonic()))
                if reason is not None:
                    raise ArchivePreviewError(reason)
            return process.wait(timeout=max(0, deadline - time.monotonic()))
        except (queue.Empty, subprocess.TimeoutExpired):
            raise ArchivePreviewError(ArchiveReason.TIMEOUT) from None
        finally:
            if process.returncode is None:
                # Kill immediately on failure; do not give the tool time to
                # keep extracting while it handles a graceful termination.
                process.kill()
                process.wait()
            # The trusted CLI is a single process. Reaping it closes the write
            # ends; join before letting the callers close the capture files.
            for reader in readers:
                reader.join()


def _rar_reject_tool_failure(raw: bytes, *, password_supplied: bool) -> None:
    # Match vendor-tool phrases at line starts, not arbitrary member names or
    # broad keywords. CRC/data errors with “Wrong password?” are ambiguous.
    for line in decode_console(raw).splitlines():
        text = line.strip().casefold()
        if re.match(r"^(?:error:\s*)?(?:wrong|incorrect) password(?:\s*:|[.!]?$)", text):
            reason = ArchiveReason.PASSWORD_INVALID if password_supplied else ArchiveReason.PASSWORD_REQUIRED
            raise ArchivePreviewError(reason)
        if not password_supplied and re.match(r"^(?:error:\s*)?enter password(?:\s*\([^)]*\))?\s*:", text):
            raise ArchivePreviewError(ArchiveReason.PASSWORD_REQUIRED)
    raise ArchivePreviewError(ArchiveReason.INVALID)


def _rar_listing(raw: bytes, *, password_supplied: bool, byte_limit: int) -> tuple[dict[str, int], set[str]]:
    """Validate the technical listing before any archive member is written."""
    try:
        listing = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeError:
        raise ArchivePreviewError(ArchiveReason.INVALID) from None
    header, separator, members = listing.partition(f"\n{_RAR_ARCHIVE_SEPARATOR}\n")
    if not separator or not re.search(r"^Type = Rar5?$", header, re.MULTILINE):
        raise ArchivePreviewError(ArchiveReason.INVALID)
    if re.search(r"^Multivolume = \+$|^Volumes = (?:[2-9]|\d{2,})$", header, re.MULTILINE):
        raise ArchivePreviewError(ArchiveReason.INVALID)
    known: dict[str, tuple[str, bool]] = {}
    explicit: set[str] = set()
    files: dict[str, int] = {}
    dirs: set[str] = set()
    encrypted = False
    total = 0
    for index, block in enumerate(members.split("\n\n")):
        if not block.strip("\n"):
            continue
        if index >= _RAR_MEMBER_LIMIT:
            raise ArchivePreviewError(ArchiveReason.LIMIT)
        fields: dict[str, str] = {}
        for line in block.strip("\n").split("\n"):
            key, sep, value = line.partition(" = ")
            if not sep or not _RAR_LIST_KEY.fullmatch(key) or key in fields:
                raise ArchivePreviewError(ArchiveReason.UNSAFE)
            fields[key] = value
        if not block.startswith("Path = ") or fields.get("Folder") not in ("+", "-"):
            raise ArchivePreviewError(ArchiveReason.UNSAFE)
        rel = fields["Path"]
        if len(rel) > 1024 or any(c in rel for c in "\x7f\x85\u2028\u2029"):
            raise ArchivePreviewError(ArchiveReason.UNSAFE)
        try:
            rel = normalize_rel(rel)
        except UnsafePath:
            raise ArchivePreviewError(ArchiveReason.UNSAFE) from None
        is_dir = fields["Folder"] == "+"
        unix_mode = _RAR_UNIX_MODE.search(fields.get("Attributes", ""))
        has_link = any(
            fields.get(key, "") not in ("", "-") for key in (
                "Symbolic Link", "Hard Link", "Copy Link", "Reparse Point", "Junction", "Alternate Stream",
            )
        )
        if has_link or unix_mode and unix_mode[1] != ("d" if is_dir else "-"):
            raise ArchivePreviewError(ArchiveReason.UNSAFE)
        if fields.get("Split Before") == "+" or fields.get("Split After") == "+":
            raise ArchivePreviewError(ArchiveReason.INVALID)
        encrypted |= fields.get("Encrypted") == "+"
        if rel in explicit:
            raise ArchivePreviewError(ArchiveReason.UNSAFE)
        explicit.add(rel)
        parts = rel.split("/")
        if len(parts) > 128:
            raise ArchivePreviewError(ArchiveReason.UNSAFE)
        for count in range(1, len(parts) + 1):
            name = "/".join(parts[:count])
            key = fold(name)
            directory = count < len(parts) or is_dir
            prior = known.setdefault(key, (name, directory))
            if prior != (name, directory):
                raise ArchivePreviewError(ArchiveReason.UNSAFE)
            if directory:
                dirs.add(name)
            if len(known) > _RAR_MEMBER_LIMIT:
                raise ArchivePreviewError(ArchiveReason.LIMIT)
        if not is_dir:
            size = fields.get("Size", "")
            if not re.fullmatch(r"[0-9]{1,20}", size):
                raise ArchivePreviewError(ArchiveReason.INVALID)
            files[rel] = int(size)
            total += files[rel]
            if total > byte_limit:
                raise ArchivePreviewError(ArchiveReason.LIMIT)
    if encrypted and not password_supplied:
        raise ArchivePreviewError(ArchiveReason.PASSWORD_REQUIRED)
    return files, dirs


def _rar_staged_entries(dest: Path, files: dict[str, int], dirs: set[str]) -> list[Entry]:
    dest = Path(fs_path(dest.absolute()))
    entries: list[Entry] = []
    pending = [dest]
    while pending:
        parent = pending.pop()
        if is_link(parent):
            raise ArchivePreviewError(ArchiveReason.UNSAFE)
        for member in parent.iterdir():
            info = member.lstat()
            rel = member.relative_to(dest).as_posix()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ArchivePreviewError(ArchiveReason.UNSAFE)
            if stat.S_ISDIR(info.st_mode) and rel in dirs:
                pending.append(member)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and rel in files:
                if files[rel] != info.st_size:
                    raise ArchivePreviewError(ArchiveReason.INVALID)
                entries.append(Entry(rel, str(member), info.st_size, rel))
            else:
                raise ArchivePreviewError(ArchiveReason.UNSAFE)
    if len(entries) != len(files):
        raise ArchivePreviewError(ArchiveReason.INVALID)
    return sorted(entries, key=lambda e: fold(e.rel))


def extract_rar_to(source: Path, dest: Path, sevenzip: str | None, *, password: str | None = None) -> ExtractResult:
    """Read one RAR into a new directory under private, app-owned staging."""
    dest_created = False
    success = False
    try:
        if not sevenzip:
            raise ArchivePreviewError(ArchiveReason.RAR_TOOL_MISSING)
        dest.mkdir(mode=0o700)
        dest_created = True
        # Use the same private snapshot for listing and extraction. A change
        # to the selected file between those calls cannot bypass validation.
        digest = hashlib.sha256()
        with tempfile.TemporaryDirectory(prefix="rar-input-", dir=dest.parent) as work:
            snapshot = Path(work).absolute() / "input.rar"
            remaining = min(_RAR_STAGE_BYTES, shutil.disk_usage(work).free)
            if not stat.S_ISREG(os.stat(fs_path(source), follow_symlinks=False).st_mode):
                raise ArchivePreviewError(ArchiveReason.INVALID)
            with open(fs_path(source), "rb") as src, snapshot.open("xb") as out:
                if os.fstat(src.fileno()).st_size > remaining:
                    raise ArchivePreviewError(ArchiveReason.LIMIT)
                signature = src.read(len(_RAR5_SIGNATURE))
                if signature.startswith(_RAR4_SIGNATURE):
                    archive_type = "rar"
                elif signature == _RAR5_SIGNATURE:
                    archive_type = "rar5"
                else:
                    raise ArchivePreviewError(ArchiveReason.INVALID)
                remaining -= len(signature)
                if remaining < 0:
                    raise ArchivePreviewError(ArchiveReason.LIMIT)
                digest.update(signature)
                out.write(signature)
                while chunk := src.read(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ArchivePreviewError(ArchiveReason.LIMIT)
                    digest.update(chunk)
                    out.write(chunk)
            switches = [f"-t{archive_type}", "-bd", "-bsp0", "-sccUTF-8"]
            if password:
                switches.append(f"-p{password}")
            source_args = ["--", str(snapshot)]
            with tempfile.TemporaryFile(dir=work) as listing, tempfile.TemporaryFile(dir=work) as errors:
                status = _run_rar_tool(
                    [sevenzip, "l", "-slt", *switches, *source_args], listing, errors,
                    timeout=60, stdout_limit=_RAR_LIST_BYTES, stderr_limit=_RAR_ERROR_BYTES,
                )
                listing.seek(0)
                errors.seek(0)
                if status:
                    # Some full CLI builds write an encrypted-header prompt
                    # to stdout; do not inspect filenames for error phrases.
                    top = listing.read(64 * 1024).split(b"\n----------", 1)[0]
                    _rar_reject_tool_failure(errors.read(64 * 1024) + b"\n" + top, password_supplied=bool(password))
                files, dirs = _rar_listing(
                    listing.read(), password_supplied=bool(password),
                    byte_limit=min(_RAR_STAGE_BYTES, shutil.disk_usage(dest).free),
                )
            if files:
                # Select only validated files. Do not pass a directory or use
                # wildcard expansion: either could accept unlisted members.
                include = Path(work).absolute() / "members.txt"
                include.write_bytes(("\n".join(files) + "\n").encode("utf-8"))
                with tempfile.TemporaryFile(dir=work) as errors:
                    status = _run_rar_tool(
                        [sevenzip, "x", "-y", "-bso0", "-aos", "-sns-", "-spd", "-ssc", "-scsUTF-8",
                         f"-i@{include}", f"-o{dest.absolute()}", *switches, *source_args],
                        subprocess.DEVNULL, errors, timeout=3600, stderr_limit=_RAR_ERROR_BYTES,
                    )
                    if status:
                        errors.seek(0)
                        _rar_reject_tool_failure(errors.read(64 * 1024), password_supplied=bool(password))
            entries = _rar_staged_entries(dest, files, dirs)
        success = True
        return ExtractResult(kind="rar", entries=entries, archive_sha256=digest.hexdigest())
    except ArchivePreviewError as exc:
        reason = ArchiveReason(exc.reason)
    except (ValueError, OSError):
        reason = ArchiveReason.STAGING_FAILED
    finally:
        if dest_created and not success:
            remove_staging_tree(dest)
    return ExtractResult(kind="rar", error=_RAR_MESSAGES[reason], error_reason=reason)


def _run_rar_tool(command, stdout, stderr, **limits):
    try:
        with sevenzip_launch_options(command[0]) as options:
            return _rar_process(command, stdout, stderr, **limits, **options)
    except OSError:
        raise ArchivePreviewError(ArchiveReason.RAR_TOOL_MISSING) from None


def extract_zip_to(source: Path, dest: Path, *, encoding: str | None = None, password: str | None = None) -> ExtractResult:
    return _extract_zip(source, dest, encoding=encoding, password=password)


def extract_exe_with_7z(source: Path, dest: Path, sevenzip: str, *, password: str | None = None) -> ExtractResult:
    result = _extract_7z(source, dest, sevenzip, password)
    result.kind = "exe-unpacked"
    return result


def has_payload_tree(entries: list[Entry]) -> bool:
    """Does an extracted tree look like RailWorks content?"""
    for entry in entries:
        parts = entry.rel.casefold().split("/")
        for i, part in enumerate(parts[:-1]):  # directory segments only
            if part in MARKER_FOLDERS and i <= 1:
                return True
        if len(parts) >= 2 and parts[0] == "railworks":
            return True
    return False


def find_nested_containers(entries: list[Entry]) -> list[Entry]:
    """If an archive only wraps another package (e.g. zip containing one .rwp
    or .exe), return the candidate nested packages."""
    if has_payload_tree(entries):
        return []
    candidates = []
    for entry in entries:
        ext = Path(entry.rel).suffix.casefold()
        if ext in CONTAINER_EXTS or ext in EXE_EXTS:
            candidates.append(entry)
    return candidates


def sniff_files(entries: list[Entry]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in entries:
        ext = Path(entry.rel).suffix.casefold() or "(none)"
        counts[ext] = counts.get(ext, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Readme extraction


_README_RE = re.compile(
    r"(read[\s_\-]?me|install|manual|how[\s_\-]?to|info|notes?|serial|licen[cs]e|key|"
    r"instruct|anleitung|leesmij|lisezmoi|installer)",
    re.IGNORECASE,
)
_LICENSE_RE = re.compile(
    r"((serial|licen[cs]e|product|activation|registration|unlock)[^\n:]{0,20}(key|code|number|pasword|password)"
    r"|(key|code|password)\s*[:=]\s*\S+|lifetime\s+key|activation\s+code|enter\s+your\s+key)",
    re.IGNORECASE,
)


_CONSOLE_DECODE_CHAIN = (
    ("utf-8-sig", "strict"),
    ("utf-8", "strict"),
    ("gbk", "strict"),
    ("cp866", "strict"),
    ("cp1251", "replace"),
    ("cp437", "replace"),
    ("latin-1", "replace"),
)


def decode_console(data: bytes) -> str:
    """Decode 7-Zip-style console output bytes without ever raising.

    Windows console tools write their messages in the OEM code page of the
    machine locale, so the bytes are not guaranteed to be UTF-8. The fixed
    chain is ``utf-8-sig`` -> ``utf-8`` (strict) -> ``gbk`` (strict) ->
    ``cp866`` -> ``cp1251`` -> ``cp437`` -> ``latin-1``; the single-byte
    fallbacks use ``errors="replace"`` so the helper always returns text.

    Contract: the result preserves the ASCII subset (exit codes, file names,
    ``7-Zip``/``ERROR`` tokens), which is what error display needs. Exact
    glyph fidelity for a non-Latin console language is not claimed; use this
    helper for error display only, never for parsing values.
    """
    if isinstance(data, str):  # already-decoded text (e.g. a stubbed process result)
        return data
    raw = bytes(data or b"")
    if not raw:
        return ""
    for encoding, errors in _CONSOLE_DECODE_CHAIN:
        try:
            return raw.decode(encoding, errors=errors)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", errors="replace")


def decode_text(data: bytes) -> str:
    if not data:
        return ""
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", errors="replace")
    if data[:2] == b"\xff\xfe":
        return data[2:].decode("utf-16-le", errors="replace")
    if data[:2] == b"\xfe\xff":
        return data[2:].decode("utf-16-be", errors="replace")
    # BOM-less UTF-16 (SERZ output and older Windows tools).
    if len(data) >= 4 and data[1] == 0 and data[3] == 0:
        return data.decode("utf-16-le", errors="replace")
    if len(data) >= 4 and data[0] == 0 and data[2] == 0:
        return data.decode("utf-16-be", errors="replace")
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def collect_docs(entries: list[Entry], *, max_chars: int = 64000) -> list[dict]:
    """Find readme/install documents inside the extracted tree, best first."""
    docs: list[dict] = []
    for entry in entries:
        name = Path(entry.rel).name
        ext = Path(name).suffix.casefold()
        if ext not in DOC_EXTS:
            continue
        if ext == ".doc" or ext == ".docx":
            docs.append({"path": entry.rel, "name": name, "score": 1, "text": "", "binary": True})
            continue
        depth = entry.rel.count("/")
        score = 0
        if ext in TEXT_DOC_EXTS:
            score += 2
        if _README_RE.search(name):
            score += 10
        if name.casefold().startswith("readme"):
            score += 6
        if depth == 0:
            score += 3
        if entry.size > 0 and entry.size <= 250_000:
            score += 1
        if entry.size > 1_000_000:
            score -= 3
        text = ""
        if ext in TEXT_DOC_EXTS and entry.size <= 1_000_000:
            try:
                with open(entry.src, "rb") as handle:
                    text = decode_text(handle.read(max_chars * 4))[:max_chars]
            except OSError:
                text = ""
        elif ext == ".pdf":
            score -= 1
        docs.append({"path": entry.rel, "name": name, "score": score, "text": text, "binary": ext == ".pdf"})
    docs.sort(key=lambda d: (-d["score"], d["path"].casefold()))
    return docs


def pick_readme(docs: list[dict]) -> dict | None:
    for doc in docs:
        if doc.get("text"):
            return doc
    return None


def license_hints(text: str) -> list[str]:
    if not text:
        return []
    snippets: list[str] = []
    for line in text.splitlines():
        cleaned = line.strip()
        if cleaned and _LICENSE_RE.search(cleaned):
            snippets.append(cleaned[:240])
        if len(snippets) >= 3:
            break
    return snippets


# ---------------------------------------------------------------------------
# Layout detection


def detect_strip_prefix(entries: list[Entry]) -> str:
    """Return the wrapper prefix (e.g. 'MyMod/' or 'MyMod/RailWorks/') to strip.

    Typical packages contain Assets/... or Content/... either at the root, one
    wrapper folder down, or below a RailWorks/ folder.
    """
    prefixes = set()
    for entry in entries:
        parts = entry.rel.split("/")
        for i, part in enumerate(parts[:-1]):
            if part.casefold() in MARKER_FOLDERS:
                prefixes.add("/".join(parts[:i]) + ("/" if i else ""))
                break
    return next(iter(prefixes)) if len(prefixes) == 1 else ""


def strip_prefix(rel: str, prefix: str) -> str | None:
    if not prefix:
        return rel
    folded_rel = rel.casefold()
    folded_prefix = prefix.casefold()
    if folded_rel.startswith(folded_prefix):
        return rel[len(prefix):]
    return None


def suggest_metadata(source: str, entries: list[Entry], prefix: str) -> dict:
    source_path = Path(source)
    is_dir = source_path.is_dir()
    base_name = source_path.name if is_dir else source_path.name
    name = prettify_name(base_name)

    version = ""
    match = re.search(
        r"(?:^|[\s_\-\(\[])(?:v|ver|version)?\s*(\d+(?:\.\d+){1,3})(?:[\s_\)\]]|$)",
        base_name,
        re.IGNORECASE,
    )
    if match:
        version = match.group(1)

    provider = product = ""
    for entry in entries:
        stripped = strip_prefix(entry.rel, prefix)
        if not stripped:
            continue
        parts = stripped.split("/")
        if parts and parts[0].casefold() == "assets" and len(parts) >= 4:
            provider, product = parts[1], parts[2]
            break
    return {
        "name": name,
        "version": version,
        "provider": provider,
        "product": product,
        "category": "freeware",
    }


def is_doc_path(rel: str, docs: set[str]) -> bool:
    return rel in docs or (rel.count("/") == 0 and Path(rel).suffix.casefold() in DOC_EXTS)


def folder_entries(root: Path) -> list[Entry]:
    root = Path(root)
    entries = _walk_entries(root)
    return entries
