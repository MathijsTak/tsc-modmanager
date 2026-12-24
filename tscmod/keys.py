"""License / serial key storage and key-file import.

Keys are stored in the local SQLite database (plaintext). Many TSC payware
installers require a serial during installation; the manager tracks which mod
needs one, auto-matches imported keys by name/provider/product, and lets you
copy the key to the clipboard while the vendor installer is open.
"""
from __future__ import annotations

import re
from pathlib import Path

from .naming import fold


def parse_key_file(path: str) -> list[dict]:
    """Parse common key-file layouts:

        # comment
        [Just Trains]
        Route Name = ABCD-1234-EFGH
        another.mod: KEY-5678
        Product<TAB>Key

    Order is *not* assumed: a line is only treated as key=value when a
    separator exists. Unseparated lines become value-only entries.
    """
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise FileNotFoundError(f"Key file not found: {file_path}")
    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = file_path.read_text(encoding="latin-1", errors="replace")

    entries: list[dict] = []
    section = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";") or line.startswith("//"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        label = ""
        value = ""
        if "=" in line and not line.startswith("="):
            label, value = line.split("=", 1)
        elif ":" in line and len(line.split(":", 1)[0]) < 80:
            label, value = line.split(":", 1)
        elif "\t" in line:
            label, value = line.split("\t", 1)
        elif "|" in line:
            label, value = line.split("|", 1)
        elif len(line.split()) >= 2 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\- ]*", line):
            # e.g. "Some Mod  ABCD-1234-EFGH": last token looks like a key
            bits = line.rsplit(None, 1)
            if any(ch.isdigit() for ch in bits[-1]) and len(bits[-1]) >= 6:
                label, value = bits[0], bits[1]
        if not value:
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-_]{5,}", line):
                value = line
                label = label or section or "key"
            else:
                continue
        label = label.strip().strip('"').strip("'")
        value = value.strip().strip('"').strip("'")
        if not value:
            continue
        entries.append({"label": label or section or "key", "value": value, "section": section, "note": ""})
    return entries


def import_key_file(store, path: str) -> dict:
    entries = parse_key_file(path)
    added = 0
    for entry in entries:
        store.add_key(entry["label"], entry["value"], entry["section"], entry["note"])
        added += 1
    store.set_setting("keys_file", str(Path(path).expanduser()))
    store.log("keys.import", f"Imported {added} key entries from {path}")
    return {"imported": added, "path": str(path)}


_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_SPLIT.split(fold(text or "")) if len(t) >= 2}


def match_keys(keys: list[dict], mod: dict) -> list[dict]:
    """Rank keys that probably belong to a mod by token overlap."""
    mod_text = " ".join(str(mod.get(k, "") or "") for k in ("name", "provider", "product"))
    mod_tokens = _tokens(mod_text)
    if not mod_tokens:
        return []
    scored = []
    for key in keys:
        key_tokens = _tokens(" ".join(str(key.get(k, "") or "") for k in ("label", "section", "note")))
        if not key_tokens:
            continue
        common = mod_tokens & key_tokens
        if not common:
            continue
        # Ignore generic tokens shared by almost every add-on.
        meaningful = {t for t in common if t not in {"mod", "route", "pack", "addon", "train", "simulator", "classic"}}
        if not meaningful:
            continue
        score = len(meaningful)
        if any(t in mod_tokens for t in key_tokens if len(t) >= 6):
            score += 0.5
        scored.append({**key, "score": score})
    scored.sort(key=lambda k: -k["score"])
    return scored[:5]
