"""Adopt existing manually-installed mod folders so they become managed.

The original installer.py copies `payware/<mod>/...` and `freeware/<mod>/...`
into RailWorks. Those installs are invisible to every mod manager afterwards.
Discovery re-scans each library folder, maps its file tree to the game root,
and records the files that are currently present as a 'manual' mod. From then
on the manager can verify, list dependents, and uninstall it (files are moved
to the local trash, never silently deleted).
"""
from __future__ import annotations

import os
from pathlib import Path

from . import config
from .containers import collect_docs, detect_strip_prefix, folder_entries, pick_readme, strip_prefix, suggest_metadata
from .installer import MARKERS, map_files, sha256_file, _owner_map
from .naming import fold, normalize_rel, sanitize_component, safe_join, UnsafePath


def _expand_roots(roots: list[str]) -> list[tuple[Path, str]]:
    """Return (mod_folder, category) pairs."""
    candidates: list[tuple[Path, str]] = []
    for raw in roots:
        root = Path(raw).expanduser()
        if not root.is_dir():
            continue
        # A parent containing payware/ and freeware/ subfolders (installer.py layout).
        category_dirs = [d for d in root.iterdir() if d.is_dir() and d.name.casefold() in ("payware", "freeware")]
        if category_dirs:
            for category_dir in category_dirs:
                for mod_dir in sorted(category_dir.iterdir()):
                    if mod_dir.is_dir():
                        candidates.append((mod_dir, category_dir.name.casefold()))
            continue
        # A single mod folder itself.
        if (root / "Assets").is_dir() or (root / "Content").is_dir():
            candidates.append((root, root.name.casefold()))
            continue
        for mod_dir in sorted(root.iterdir()):
            if mod_dir.is_dir():
                candidates.append((mod_dir, root.name.casefold()))
    return candidates


def discover(store, *, adopt: bool = False, match_mode: str = "content", owned: bool = False) -> dict:
    roots = config.parse_library_roots(store.get_setting("library_roots", "[]"))
    if not roots:
        return {
            "found": 0,
            "adopted": 0,
            "items": [],
            "warnings": [],
            "error": "No library roots configured. Add the folder(s) that contain payware/freeware mod folders in Settings.",
        }
    warnings = [f"Library root unavailable: {root}" for root in roots if not Path(root).expanduser().is_dir()]
    if len(warnings) == len(roots):
        return {
            "found": 0, "adopted": 0, "items": [], "warnings": warnings,
            "error": "None of the configured library roots are available. An offline share or disconnected drive cannot be searched.",
        }
    root = store.get_setting("railworks_root", "")
    root_path = Path(root)
    if not root or not root_path.is_dir():
        return {"found": 0, "adopted": 0, "items": [], "warnings": warnings,
                "error": f"RailWorks folder not found: {root or '(not set)'}"}

    existing_sources = {fold(m["source_path"]) for m in store.list_mods()}
    owners = _owner_map(store)
    items = []
    adopted = 0

    for mod_dir, category in _expand_roots(roots):
        name = mod_dir.name
        if fold(str(mod_dir)) in existing_sources:
            items.append({"folder": str(mod_dir), "name": name, "status": "already-tracked"})
            continue
        try:
            entries = folder_entries(mod_dir)
        except OSError as exc:
            items.append({"folder": str(mod_dir), "name": name, "status": "error", "detail": str(exc)})
            continue
        if not entries:
            continue

        docs = collect_docs(entries)
        readme = pick_readme(docs)
        prefix = detect_strip_prefix(entries)
        meta = suggest_metadata(str(mod_dir), entries, prefix)
        provider = sanitize_component(meta.get("provider") or "")
        product = sanitize_component(meta.get("product") or meta.get("name") or name)
        stripped_firsts = set()
        for entry in entries[:80]:
            s = strip_prefix(entry.rel, prefix)
            if s:
                stripped_firsts.add(s.split("/")[0].casefold())
        asset_root = ""
        mapped, _warnings = map_files(entries, prefix, asset_root, [{"path": d["path"]} for d in docs])

        present = []
        conflicts = []
        content_count = path_count = 0
        for item in mapped["files"]:
            target = item["target"]
            try:
                dst = safe_join(root_path, target)
                if not dst.is_file():
                    continue
                same_bytes = sha256_file(dst) == sha256_file(item["src"])
            except (OSError, UnsafePath):
                continue
            if not same_bytes and match_mode != "structure":
                continue
            owner = owners.get(fold(target))
            if owner is not None and owner["mod_id"]:
                conflicts.append(target)
                continue
            if same_bytes:
                content_count += 1
            else:
                path_count += 1
            present.append((target, dst, owner, "content" if same_bytes else "path"))
        if not present:
            items.append({
                "folder": str(mod_dir), "name": name, "status": "not-installed",
                "found_files": 0, "content_files": 0, "path_only_files": 0,
                "planned_files": len(mapped["files"]),
            })
            continue

        item = {
            "folder": str(mod_dir),
            "name": meta.get("name") or name,
            "provider": provider,
            "product": product,
            "version": meta.get("version", ""),
            "category": category,
            "found_files": len(present),
            "content_files": content_count,
            "path_only_files": path_count,
            "planned_files": len(mapped["files"]),
            "conflicts": len(conflicts),
            "readme": bool(readme),
            "status": "adopted" if adopt else "found",
        }
        if adopt:
            mod_id = store.create_mod(
                uid=f"manual-{abs(hash(str(mod_dir)))}",
                name=meta.get("name") or name,
                provider=provider,
                product=product,
                version=meta.get("version", ""),
                category=category,
                source_path=str(mod_dir),
                source_type="folder-manual",
                status="manual",
                readme=readme["text"] if readme else "",
                readme_name=readme["name"] if readme else "",
                notes=(
                f"Adopted from an existing library folder (match: {match_mode}; "
                + ("files are owned and removed on uninstall; the manager trash setting applies)." if owned
                   else "files are reference-only and are kept on uninstall).")
            ),
            )
            total_size = 0
            log_lines = []
            file_state = "installed" if owned else "preexisting"
            for target, dst, _owner, kind in present:
                try:
                    size = dst.stat().st_size
                    digest = sha256_file(dst)
                except OSError:
                    continue
                store.add_mod_file(mod_id, target, digest, size, file_state)
                owners[fold(target)] = {
                    "mod_id": mod_id, "mod_name": meta.get("name") or name,
                    "state": file_state, "mod_status": "manual",
                }
                total_size += size
                suffix = "" if kind == "content" else " (structure match; bytes differed)"
                log_lines.append(f"[ADOPTED {kind}]{suffix} {target}")
            missing = [f["target"] for f in mapped["files"] if not (root_path / f["target"].replace("/", os.sep)).is_file()]
            for target in missing[:200]:
                log_lines.append(f"[NOT IN GAME FOLDER] {target}")
            store.update_mod(
                mod_id, size_bytes=total_size, file_count=len(present),
                install_log="\n".join(log_lines)[-8000:],
            )
            adopted += 1
            item["mod_id"] = mod_id
        items.append(item)

    store.log("library.discover", f"adopted {adopted} of {len(items)} library folders")
    return {"found": len(items), "adopted": adopted, "items": items, "warnings": warnings}
