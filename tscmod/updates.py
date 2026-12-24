"""Update checks against a manifest, plus download helper."""
from __future__ import annotations

import json
import re
import shutil
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import config
from .naming import fold


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(value or ""))
    return tuple(int(p) for p in parts[:4]) if parts else ()


def _newer(available: str, installed: str) -> bool:
    if not available:
        return False
    a, b = _version_tuple(available), _version_tuple(installed)
    if a and b:
        return a > b
    if a and not b:
        return True
    return fold(available) != fold(installed)


def _load_manifest(path: str) -> list[dict]:
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {file_path}")
    try:
        data = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Manifest is not valid JSON: {exc}") from exc

    items: list[dict] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        if isinstance(data.get("mods"), list):
            items = data["mods"]
        elif isinstance(data.get("updates"), list):
            items = data["updates"]
        else:
            # Dict keyed by "Provider/Product" or "name".
            for key, value in data.items():
                if isinstance(value, dict):
                    entry = dict(value)
                    entry.setdefault("name", key)
                    items.append(entry)
    entries = []
    for item in items:
        if not isinstance(item, dict):
            continue
        provider = str(item.get("provider") or item.get("Provider") or "")
        product = str(item.get("product") or item.get("Product") or "")
        name = str(item.get("name") or item.get("Name") or "")
        if not name and provider and product:
            name = f"{provider} {product}"
        entries.append({
            "name": name,
            "provider": provider,
            "product": product,
            "version": str(item.get("version") or item.get("Version") or ""),
            "sha256": str(item.get("sha256") or item.get("Sha256") or ""),
            "url": str(item.get("url") or item.get("Url") or item.get("source") or ""),
        })
    return entries


def check(store, manifest_path: str) -> dict:
    entries = _load_manifest(manifest_path)
    installed = store.list_mods()
    by_product: dict[tuple[str, str], list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for mod in installed:
        if mod.get("provider") and mod.get("product"):
            by_product.setdefault((fold(mod["provider"]), fold(mod["product"])), []).append(mod)
        by_name.setdefault(fold(mod["name"]), []).append(mod)

    available = []
    warnings: list[str] = []
    checked_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    for entry in entries:
        name_matches = by_name.get(fold(entry["name"]), []) if entry["name"] else []
        product_matches = (by_product.get((fold(entry["provider"]), fold(entry["product"])), [])
                           if entry["provider"] and entry["product"] else [])
        label = entry["name"] or f"{entry['provider']} / {entry['product']}"
        both = [m for m in name_matches if m in product_matches]
        if name_matches and product_matches:
            candidates = both
        elif name_matches:
            candidates = name_matches
        elif product_matches:
            candidates = product_matches
        else:
            continue
        if len(candidates) != 1:
            detail = "name and provider/product disagree" if name_matches and product_matches and not both else "multiple installed mods match"
            warnings.append(f"Manifest entry '{label}' skipped: {detail}.")
            continue
        mod = candidates[0]
        newer_version = _newer(entry["version"], mod.get("version", ""))
        different_hash = bool(entry["sha256"]) and fold(entry["sha256"]) != fold(mod.get("source_sha256", ""))
        if newer_version or (not entry["version"] and different_hash):
            available.append({
                "mod_id": mod["id"],
                "provider": mod.get("provider", ""),
                "product": mod.get("product", ""),
                "name": mod["name"],
                "installed_version": mod.get("version", ""),
                "available_version": entry["version"],
                "url": entry["url"],
                "sha256": entry["sha256"],
                "checked_at": checked_at,
            })
    store.replace_updates(available)
    store.set_setting("last_update_check", checked_at)
    store.log("updates.check", f"{len(available)} update(s) from {manifest_path}" + (f"; {len(warnings)} skipped" if warnings else ""))
    return {"checked": len(entries), "available": available, "checked_at": checked_at, "warnings": warnings}

def download(url: str, *, timeout: int = 120) -> str:
    """Download a manifest URL into staging and return the local path."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme in ("", "file"):
        path = Path(urllib.parse.unquote(parsed.path if parsed.scheme else url)).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Update source not found: {path}")
        return str(path)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported update URL: {url}")
    name = Path(parsed.path).name or "update.bin"
    directory = config.staging_dir() / ("download-" + uuid.uuid4().hex)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    request = urllib.request.Request(url, headers={"User-Agent": "TscModManager/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out, length=1024 * 256)
    except Exception as exc:
        shutil.rmtree(directory, ignore_errors=True)
        raise ValueError(f"Download failed: {exc}") from exc
    return str(target)
