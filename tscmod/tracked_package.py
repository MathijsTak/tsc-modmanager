"""Review and stage an Installed Mod from its active file manifest, never its installer."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .naming import fold, fs_path, nfc, normalize_rel


class TrackedPackageError(ValueError):
    """Fixed, displayable refusal; never contains local paths or raw OS errors."""


_INACTIVE = "Select an active Installed Mod to publish."
_INCOMPLETE = "The installed mod has an incomplete tracked file manifest."
_UNSAFE = "The tracked manifest contains an unsafe or conflicting file path."
_ROOT = "Select an available RailWorks folder without linked or reparse-point components."
_FILE = "A tracked file is missing, unreadable, or is not a regular unlinked file."
_CHANGED = "A tracked file has changed since installation or review. Verify the installed mod and review again."
_STALE = "The tracked mod or RailWorks folder changed. Review the mod again before uploading."
_LIMIT = "The tracked mod exceeds the Hub package size or file-count limit."
_STAGING = "The tracked ZIP could not be staged locally."
_PAGE = "The tracked file page request is invalid. Review the mod again."
_ACTIVE = {"installed", "preexisting", "captured_changed"}
_METADATA = ("id", "name", "version", "provider", "product", "category")
_DIGEST = re.compile(r"[a-fA-F0-9]{64}\Z")
_CHUNK = 1024 * 1024
_MAX_FILES = 25_000
_MAX_NAME_BYTES = 4096
_MAX_MANIFEST_NAME_BYTES = 8 * 1024 * 1024
_REVIEW_FILES = 200
_REVIEW_NAME_BYTES = 64 * 1024
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT


@dataclass(frozen=True)
class _Member:
    raw: str
    native: tuple[str, ...]
    name: str
    size: int
    digest: str
    state: str


@dataclass(frozen=True)
class _Manifest:
    root: Path
    metadata: dict
    members: tuple[_Member, ...]
    total: int
    fingerprint: str


def _hash(value) -> str:
    encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _configured_root(raw: str) -> Path:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise TrackedPackageError(_ROOT)
    root = Path(raw)
    if not root.is_absolute() or ".." in root.parts:
        raise TrackedPackageError(_ROOT)
    if os.name == "nt":
        # Reject device namespaces and Win32 alias syntax before allowing fs_path
        # to add its own long-path prefix to ordinary drive/UNC paths.
        if root.drive.startswith(("\\\\?\\", "\\\\.\\")):
            raise TrackedPackageError(_ROOT)
        try:
            for part in root.parts[1:]:
                normalize_rel(part)
        except ValueError:
            raise TrackedPackageError(_ROOT) from None
    return root


def _manifest(store, mod_id: int, max_bytes: int) -> _Manifest:
    if type(mod_id) is not int or not 0 < mod_id <= 2**63 - 1:
        raise TrackedPackageError(_INACTIVE)
    if type(max_bytes) is not int or max_bytes <= 0:
        raise TrackedPackageError(_LIMIT)
    try:
        mod = store.get_mod(mod_id)
        if not mod or mod.get("status") != "installed":
            raise TrackedPackageError(_INACTIVE)
        root = _configured_root(store.get_setting("railworks_root", ""))
        rows = store.mod_files(mod_id)
    except sqlite3.Error:
        raise TrackedPackageError(_INCOMPLETE) from None
    metadata = {key: mod.get(key) for key in _METADATA}
    if metadata["id"] != mod_id or any(not isinstance(metadata[key], str) for key in _METADATA[1:]):
        raise TrackedPackageError(_INCOMPLETE)
    members = []
    # Map every directory and file, not just leaves. Distinct spellings of a
    # shared parent would silently merge on Windows or under NFC extraction.
    paths: dict[tuple[int, str], tuple[int, str, bool]] = {}
    total = name_bytes = 0
    source = mod.get("source_path", "")
    source_digest = mod.get("source_sha256", "")
    if not isinstance(source, str) or not isinstance(source_digest, str):
        raise TrackedPackageError(_INCOMPLETE)
    from_package = mod.get("source_type", "") not in {"folder", "folder-manual", "directory"}
    for row in rows:
        state = row.get("state")
        if state == "removed":
            continue
        raw, size, digest = row.get("rel_path"), row.get("size"), row.get("sha256")
        if state not in _ACTIVE or type(size) is not int or size < 0 or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise TrackedPackageError(_INCOMPLETE)
        try:
            if not isinstance(raw, str):
                raise ValueError
            rel = normalize_rel(raw)
            normalized = normalize_rel(nfc(rel))
            parts = tuple(rel.split("/"))
            byte_count = max(len(raw.encode("utf-8")), len(normalized.encode("utf-8")))
            if byte_count > _MAX_NAME_BYTES or len(parts) > 128:
                raise ValueError
        except ValueError:
            raise TrackedPackageError(_UNSAFE) from None
        total += size
        name_bytes += byte_count
        if total > max_bytes or len(members) >= _MAX_FILES or name_bytes > _MAX_MANIFEST_NAME_BYTES:
            raise TrackedPackageError(_LIMIT)
        # Do not access the original source. A malformed record must not
        # republish it by path, or by recorded digest if it was copied/renamed.
        if from_package and ((source and fold(str(root.joinpath(*parts))) == fold(str(Path(source)))) or
                             (source_digest and digest.lower() == source_digest.lower())):
            raise TrackedPackageError(_UNSAFE)
        parent = 0
        for index, part in enumerate(parts):
            key = (parent, fold(part))
            leaf = index == len(parts) - 1
            previous = paths.get(key)
            if previous is not None:
                if leaf or previous[1:] != (part, False):
                    raise TrackedPackageError(_UNSAFE)
                parent = previous[0]
            else:
                parent = len(paths) + 1
                paths[key] = (parent, part, leaf)
        members.append(_Member(raw, parts, normalized, size, digest, state))
    if not members:
        raise TrackedPackageError(_INCOMPLETE)
    # Legacy/seeded rows can have the default zero summary. Otherwise the
    # summary must not describe files missing from the active manifest.
    if mod.get("file_count", 0) not in (0, len(members)) or mod.get("size_bytes", 0) not in (0, total):
        raise TrackedPackageError(_INCOMPLETE)
    members.sort(key=lambda member: member.name)
    # A stored ZIP cannot be smaller than these headers plus the file bytes.
    # ZIP64 can add more overhead; the bounded writer checks the actual ZIP.
    if total + 22 + sum(76 + 2 * len(m.name.encode("utf-8")) for m in members) > max_bytes:
        raise TrackedPackageError(_LIMIT)
    fingerprint = _hash((os.path.normcase(str(root)), metadata, [
        (m.raw, m.name, m.size, m.digest, m.state) for m in members
    ]))
    return _Manifest(root, metadata, tuple(members), total, fingerprint)


def _kind(info, directory: bool) -> bool:
    return not getattr(info, "st_file_attributes", 0) & _REPARSE and (
        stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    )


def _identity(info) -> tuple:
    return (info.st_dev, info.st_ino)


def _file_signature(info) -> tuple:
    return (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode, info.st_nlink)


class _PosixNode:
    """Open one component relative to a pinned directory, never follow links."""

    def __init__(self, stack: ExitStack, name: str, parent, directory: bool):
        self.name, self.parent, self.directory = name, parent, directory
        before = self.current()
        if not _kind(before, directory):
            raise OSError
        flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
        self.fd = os.open(name, flags, dir_fd=parent.fd if parent is not None else None)
        stack.callback(os.close, self.fd)
        self.initial = os.fstat(self.fd)
        if _identity(before) != _identity(self.initial) or not _kind(self.initial, directory):
            raise OSError

    def current(self):
        return os.stat(self.name, dir_fd=self.parent.fd if self.parent is not None else None, follow_symlinks=False)

    def verify(self, initial=None):
        held, current = os.fstat(self.fd), self.current()
        if not all(_kind(info, self.directory) and _identity(info) == _identity(self.initial) for info in (held, current)):
            raise OSError
        if not self.directory and not (_file_signature(held) == _file_signature(current) == _file_signature(initial)):
            raise OSError

    def identity(self, initial=None):
        return _identity(self.initial) + (() if self.directory else _file_signature(initial))

    def read(self, size: int) -> bytes:
        return os.read(self.fd, size)


if os.name == "nt":
    from ctypes import wintypes as _w
    import msvcrt

    class _WinFileInfo(ctypes.Structure):
        _fields_ = [(name, _w.DWORD) for name in (
            "attrs", "created_low", "created_high", "access_low", "access_high", "write_low", "write_high",
            "volume", "size_high", "size_low", "links", "index_high", "index_low",
        )]

    class _WinChangeInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_longlong) for name in ("creation", "access", "write", "change")] + [
            ("attrs", _w.DWORD)
        ]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _create = _kernel.CreateFileW
    _create.argtypes = [_w.LPCWSTR, _w.DWORD, _w.DWORD, _w.LPVOID, _w.DWORD, _w.DWORD, _w.HANDLE]
    _create.restype = _w.HANDLE
    _information = _kernel.GetFileInformationByHandle
    _information.argtypes = [_w.HANDLE, ctypes.POINTER(_WinFileInfo)]
    _information.restype = _w.BOOL
    _change_information = _kernel.GetFileInformationByHandleEx
    _change_information.argtypes = [_w.HANDLE, ctypes.c_int, _w.LPVOID, _w.DWORD]
    _change_information.restype = _w.BOOL
    _file_type = _kernel.GetFileType
    _file_type.argtypes = [_w.HANDLE]
    _file_type.restype = _w.DWORD
    _final_path = _kernel.GetFinalPathNameByHandleW
    _final_path.argtypes = [_w.HANDLE, _w.LPWSTR, _w.DWORD, _w.DWORD]
    _final_path.restype = _w.DWORD
    _close = _kernel.CloseHandle
    _close.argtypes = [_w.HANDLE]
    _close.restype = _w.BOOL
    _invalid_handle = ctypes.c_void_p(-1).value
    _security = ctypes.WinDLL("advapi32", use_last_error=True)
    _sddl = _security.ConvertStringSecurityDescriptorToSecurityDescriptorW
    _sddl.argtypes = [_w.LPCWSTR, _w.DWORD, ctypes.POINTER(_w.LPVOID), _w.LPVOID]
    _sddl.restype = _w.BOOL
    _set_security = _security.SetFileSecurityW
    _set_security.argtypes = [_w.LPCWSTR, _w.DWORD, _w.LPVOID]
    _set_security.restype = _w.BOOL
    _local_free = _kernel.LocalFree
    _local_free.argtypes = [_w.HLOCAL]
    _local_free.restype = _w.HLOCAL

    def _private_windows_directory(path: Path) -> None:
        # Python before 3.13 ignores mkdir(0700) on Windows. Apply a protected
        # DACL allowing the owner and local SYSTEM before writing any data;
        # inherit these permissions on the ZIP created inside the directory.
        descriptor = _w.LPVOID()
        if not _sddl("D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)", 1, ctypes.byref(descriptor), None):
            raise OSError
        try:
            if not _set_security(fs_path(path), 0x80000004, descriptor):
                raise OSError
        finally:
            _local_free(descriptor)

    def _windows_final_path(handle) -> str:
        buffer = ctypes.create_unicode_buffer(1024)
        length = _final_path(handle, buffer, len(buffer), 0)
        if length >= len(buffer) and length <= 32768:
            buffer = ctypes.create_unicode_buffer(length + 1)
            length = _final_path(handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise OSError
        path = buffer.value
        if path.upper().startswith("\\\\?\\UNC\\"):
            path = "\\\\" + path[8:]
        elif path.startswith("\\\\?\\"):
            path = path[4:]
        return os.path.normcase(str(Path(path)))

    class _WindowsNode:
        """Pin each path component with native handles, then open an unlinked leaf.

        OPEN_REPARSE_POINT inspects the component itself. Withhold share-write
        and share-delete, and verify the actual opened path for each handle.
        """

        def __init__(self, stack: ExitStack, name: str, parent, directory: bool):
            self.directory = directory
            self.path = parent.path / name if parent is not None else Path(name)
            before = self.path_lstat()
            if not _kind(before, directory):
                raise OSError
            # FILE_TRAVERSE makes the directory handle participate in sharing
            # enforcement; FILE_READ_ATTRIBUTES alone does not pin the name.
            access = 0xA0 if directory else 0x80000000  # FILE_TRAVERSE | FILE_READ_ATTRIBUTES / GENERIC_READ
            share = 0x01  # FILE_SHARE_READ
            flags = 0x02200000  # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
            handle = _create(fs_path(self.path), access, share, None, 3, flags, None)  # OPEN_EXISTING
            if handle == _invalid_handle:
                raise OSError
            if directory:
                stack.callback(_close, handle)
                self.handle = handle
            else:
                try:
                    self.fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
                except OSError:
                    _close(handle)
                    raise
                stack.callback(os.close, self.fd)
                self.handle = msvcrt.get_osfhandle(self.fd)
            self.initial = self.observe()
            if _windows_final_path(self.handle) != os.path.normcase(str(self.path)):
                raise OSError
            after = self.path_lstat()
            if _identity(before) != _identity(after) or not _kind(after, directory):
                raise OSError
            self.path_identity = _identity(after)
            self.path_signature = None if directory else _file_signature(after)

        def path_lstat(self):
            return os.lstat(fs_path(self.path))

        def observe(self):
            info = _WinFileInfo()
            if _file_type(self.handle) != 1 or not _information(self.handle, ctypes.byref(info)):
                raise OSError
            if info.attrs & _REPARSE or bool(info.attrs & stat.FILE_ATTRIBUTE_DIRECTORY) != self.directory:
                raise OSError
            identity = (info.volume, info.index_high, info.index_low)
            if self.directory:
                return identity
            if info.links != 1:
                raise OSError
            change = _WinChangeInfo()
            if not _change_information(self.handle, 0, ctypes.byref(change), ctypes.sizeof(change)):
                raise OSError
            held = os.fstat(self.fd)
            if not _kind(held, False) or held.st_size != (info.size_high << 32 | info.size_low):
                raise OSError
            return identity + (change.change, change.write, info.attrs, info.links, *_file_signature(held))

        def verify(self, initial=None):
            current = self.path_lstat()
            if not _kind(current, self.directory) or _identity(current) != self.path_identity:
                raise OSError
            if self.observe() != self.initial or _windows_final_path(self.handle) != os.path.normcase(str(self.path)):
                raise OSError
            if not self.directory and (not _kind(initial, False) or _file_signature(current) != self.path_signature):
                raise OSError

        def identity(self, initial=None):
            return self.initial

        def read(self, size: int) -> bytes:
            return os.read(self.fd, size)


def _node_type():
    if os.name == "nt":
        return _WindowsNode
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd or os.stat not in os.supports_dir_fd:
        raise TrackedPackageError(_ROOT)
    return _PosixNode


@contextmanager
def _root_nodes(root: Path):
    node = _node_type()
    with ExitStack() as stack:
        chain = []
        try:
            for part in root.parts:
                chain.append(node(stack, part, chain[-1] if chain else None, True))
            for directory in chain:
                directory.verify()
        except (OSError, ValueError):
            raise TrackedPackageError(_ROOT) from None
        yield node, chain


@contextmanager
def _opened_file(tree, member: _Member):
    node, roots = tree
    with ExitStack() as stack:
        chain = list(roots)
        try:
            for part in member.native[:-1]:
                chain.append(node(stack, part, chain[-1], True))
            file = node(stack, member.native[-1], chain[-1], False)
            initial = os.fstat(file.fd)
            for directory in chain:
                directory.verify()
            file.verify(initial)
        except (OSError, ValueError):
            raise TrackedPackageError(_FILE) from None
        if os.name != "nt" and initial.st_nlink != 1:  # Windows checks the native handle's link count.
            raise TrackedPackageError(_FILE)
        if initial.st_size != member.size:
            raise TrackedPackageError(_CHANGED)
        signature = (tuple(d.identity() for d in chain), file.identity(initial))
        yield file, signature
        try:
            file.verify(initial)
            for directory in reversed(chain):
                directory.verify()
        except OSError:
            raise TrackedPackageError(_CHANGED) from None


def _signatures(tree, manifest: _Manifest) -> list[str]:
    results = []
    # A manifest can spell the same native entry differently (e.g. a DOS
    # short name and long name on Windows). Do not export either as two paths.
    parents = {}
    files = set()
    posix = os.name != "nt"
    root_count = len(tree[1])
    for member in manifest.members:
        with _opened_file(tree, member) as (_, signature):
            chain, leaf = signature
            root_device = chain[root_count - 1][0]
            if posix and any(entry[0] != root_device for entry in (*chain[root_count:], leaf)):
                raise TrackedPackageError(_FILE)
            node_id = leaf[:2 if posix else 3]
            if node_id in files:
                raise TrackedPackageError(_UNSAFE)
            files.add(node_id)
            for level, directory in enumerate(chain[root_count:]):
                key = (chain[root_count + level - 1], directory)
                if parents.setdefault(key, member.native[level]) != member.native[level]:
                    raise TrackedPackageError(_UNSAFE)
            results.append(_hash(signature))
    return results

def _review_fingerprint(manifest: _Manifest, signatures: list[str]) -> str:
    return _hash((manifest.fingerprint, signatures))


def _assert_manifest(store, mod_id: int, max_bytes: int, manifest: _Manifest) -> None:
    if _manifest(store, mod_id, max_bytes).fingerprint != manifest.fingerprint:
        raise TrackedPackageError(_STALE)


def review_tracked(store, mod_id: int, max_bytes: int) -> dict:
    """Return display metadata and a local-only fingerprint without reading file bodies."""
    manifest = _manifest(store, mod_id, max_bytes)
    with _root_nodes(manifest.root) as tree:
        signatures = _signatures(tree, manifest)
    _assert_manifest(store, mod_id, max_bytes, manifest)
    shown = []
    used = 0
    for member in manifest.members[:_REVIEW_FILES]:
        used += len(member.name.encode("utf-8"))
        if used > _REVIEW_NAME_BYTES:
            break
        shown.append(member.name)
    return dict(manifest.metadata, file_count=len(manifest.members), total_bytes=manifest.total,
                files=shown, files_truncated=len(shown) != len(manifest.members),
                fingerprint=_review_fingerprint(manifest, signatures))


def review_tracked_page(store, mod_id: int, max_bytes: int, fingerprint: str, offset: int) -> dict:
    """Return a bounded page of one already reviewed manifest.

    Every page re-verifies the current manifest and file identities against the
    fingerprint created by :func:`review_tracked`; a page can never be served
    from a different manifest or after a reviewed file changed.
    """
    if not isinstance(fingerprint, str) or not _DIGEST.fullmatch(fingerprint):
        raise TrackedPackageError(_STALE)
    if type(offset) is not int or offset < 0 or offset > _MAX_FILES:
        raise TrackedPackageError(_PAGE)
    manifest = _manifest(store, mod_id, max_bytes)
    with _root_nodes(manifest.root) as tree:
        signatures = _signatures(tree, manifest)
    if _review_fingerprint(manifest, signatures) != fingerprint:
        raise TrackedPackageError(_STALE)
    _assert_manifest(store, mod_id, max_bytes, manifest)
    if offset >= len(manifest.members):
        raise TrackedPackageError(_PAGE)
    shown = []
    used = 0
    end = offset
    # Keep the same per-page file and path-text bounds as the preview. The
    # returned offset advances by the exact displayed count, so repeated pages
    # cover every reviewed path without skipping long names.
    for member in manifest.members[offset:offset + _REVIEW_FILES]:
        size = len(member.name.encode("utf-8"))
        if used + size > _REVIEW_NAME_BYTES:
            break
        used += size
        shown.append(member.name)
        end += 1
    return {"files": shown, "file_count": len(manifest.members), "offset": offset,
            "next_offset": end if end < len(manifest.members) else None}


class _BoundedWriter:
    """Keep even an unfinished ZIP (headers and central directory included) under the cap."""

    def __init__(self, output, limit: int):
        self.output, self.limit = output, limit

    def write(self, data):
        if self.tell() + len(data) > self.limit:
            raise TrackedPackageError(_LIMIT)
        return self.output.write(data)

    def tell(self):
        return self.output.tell()

    def seek(self, *args):
        return self.output.seek(*args)

    def flush(self):
        return self.output.flush()


def _write_member(archive, tree, member: _Member, expected: str) -> None:
    info = zipfile.ZipInfo(member.name)  # fixed timestamp, no host ownership or timestamp metadata
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    info.compress_type = zipfile.ZIP_STORED
    info.file_size = member.size
    digest = hashlib.sha256()
    with _opened_file(tree, member) as (source, signature):
        if _hash(signature) != expected:
            raise TrackedPackageError(_CHANGED)
        with archive.open(info, "w") as target:
            remaining = member.size
            while remaining:
                try:
                    chunk = source.read(min(_CHUNK, remaining))
                except OSError:
                    raise TrackedPackageError(_FILE) from None
                if not chunk:
                    raise TrackedPackageError(_CHANGED)
                if target.write(chunk) != len(chunk):
                    raise TrackedPackageError(_STAGING)
                digest.update(chunk)
                remaining -= len(chunk)
            try:
                extra = source.read(1)
            except OSError:
                raise TrackedPackageError(_FILE) from None
            if extra or digest.hexdigest() != member.digest.lower():
                raise TrackedPackageError(_CHANGED)


@contextmanager
def stage_tracked(store, mod_id: int, max_bytes: int, fingerprint: str) -> Iterator[Path]:
    """Yield a finalized, verified ZIP; caller must finish using it inside the context."""
    if not isinstance(fingerprint, str) or not _DIGEST.fullmatch(fingerprint):
        raise TrackedPackageError(_STALE)
    with ExitStack() as staging:
        try:
            manifest = _manifest(store, mod_id, max_bytes)
            with _root_nodes(manifest.root) as tree:
                signatures = _signatures(tree, manifest)
                if _review_fingerprint(manifest, signatures) != fingerprint:
                    raise TrackedPackageError(_STALE)
                tmp = Path(staging.enter_context(tempfile.TemporaryDirectory(prefix="tscmm-tracked-")))
                if os.name == "nt":
                    _private_windows_directory(tmp)
                else:
                    tmp.chmod(0o700)
                    if stat.S_IMODE(tmp.stat().st_mode) & 0o077:
                        raise TrackedPackageError(_STAGING)
                package = tmp / f"tracked-mod-{mod_id}.zip"
                fd = os.open(fs_path(package), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                with os.fdopen(fd, "wb") as output, zipfile.ZipFile(_BoundedWriter(output, max_bytes), "w") as archive:
                    if os.name != "nt":
                        os.fchmod(output.fileno(), 0o600)
                        if stat.S_IMODE(os.fstat(output.fileno()).st_mode) & 0o077:
                            raise TrackedPackageError(_STAGING)
                    for member, expected in zip(manifest.members, signatures):
                        _write_member(archive, tree, member, expected)
                if _signatures(tree, manifest) != signatures:
                    raise TrackedPackageError(_CHANGED)
                _assert_manifest(store, mod_id, max_bytes, manifest)
        except TrackedPackageError:
            raise
        except (OSError, ValueError, OverflowError, RuntimeError, zipfile.BadZipFile):
            raise TrackedPackageError(_STAGING) from None
        yield package
