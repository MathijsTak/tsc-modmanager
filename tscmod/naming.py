"""Path and filename handling for Train Simulator Classic content.

TSC mods are made by dozens of different authors and repackagers. File names
regularly contain accents, Cyrillic, CJK, brackets, `#`, `&`, spaces, and
occasionally mac/linux NFD unicode. Windows paths are also case-insensitive and
have a reserved-device-name list and a 260 character limit unless prefixed.

Everything stored in the database uses forward slashes and NFC unicode. Helpers
here normalise archive member names and make file-system access safe on both
Windows and the test host.
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

_WINDOWS = os.name == "nt"
_INVALID_CHARS = set('<>:"|?*')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


class UnsafePath(ValueError):
    """Raised when an archive member tries to escape the destination tree."""


def nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def fold(value: str) -> str:
    """Case-insensitive key used for path comparisons (Windows semantics)."""
    return nfc(value).replace("\\", "/").casefold()


def decode_legacy_zip_name(name: str) -> str:
    """Recover UTF-8 / cp1252 names that older zip tools stored without the
    UTF-8 flag. Python decodes those bytes as cp437, which mangles accents.

    zipfile already decodes UTF-8 flagged entries correctly; this only helps
    for legacy entries. Returns the best candidate.
    """
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return nfc(name)
    for encoding in ("utf-8", "cp1252"):
        try:
            candidate = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if candidate and candidate != name:
            return nfc(candidate)
    return nfc(name)


def normalize_rel(raw: str, *, sanitize: bool = False) -> str:
    """Validate Windows path components without silently renaming assets."""
    value = raw.replace("\\", "/")
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise UnsafePath(f"Not a relative Windows path: {raw!r}")
    parts = value.split("/")
    if any(not part or part in (".", "..") for part in parts):
        raise UnsafePath(f"Invalid path segment: {raw!r}")
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        reserved = stem in _RESERVED or stem in {"CONIN$", "CONOUT$", "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"}
        if reserved or part.endswith((".", " ")) or any(x in _INVALID_CHARS or ord(x) < 32 for x in part):
            raise UnsafePath(f"Invalid Windows filename: {part!r}")
    return "/".join(parts)


def is_link(path: Path) -> bool:
    """Include Windows junctions/reparse points, not just symbolic links."""
    from stat import FILE_ATTRIBUTE_REPARSE_POINT
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    return path.is_symlink() or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def safe_join(base: str | Path, rel: str) -> Path:
    root = Path(base).resolve()
    current = root
    for part in normalize_rel(rel).split("/"):
        current = current / part
        if is_link(current):
            raise UnsafePath(f"Linked/reparse-point path is not supported: {current}")
    return current


def fs_path(path: str | Path) -> str:
    """Return a filesystem path string, adding the Windows long-path prefix
    when the path is long enough to hit MAX_PATH."""
    text = str(Path(path))
    if _WINDOWS and len(text) >= 240 and not text.startswith("\\\\?\\"):
        if text.startswith("\\\\"):
            return "\\\\?\\UNC\\" + text[2:]
        return "\\\\?\\" + text
    return text


def sanitize_component(value: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).rstrip(". ")


def slugify(value: str) -> str:
    value = nfc(value).strip().casefold()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-") or "mod"


def prettify_name(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"[_\-.]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem or filename
