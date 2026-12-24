"""Bridge to TscRouteScanner output and dependency analysis.

TscRouteScanner (C#) resolves Provider/Product/BlueprintID references from
route/scenario files (SERZ -> XML) and stores the result in
%LOCALAPPDATA%\\TscRouteScanner\\state.json. We read that file directly and
correlate asset references with the files our installer tracks, so the manager
can answer: which route depends on which mod, and which assets are missing.
"""
from __future__ import annotations

import json
import html
import xml.etree.ElementTree as ET
import os
import re
import threading
import time
import zipfile
from pathlib import Path

from . import config
from .containers import decode_text
from .naming import UnsafePath, fold, nfc, safe_join, normalize_rel, fs_path


def _ci_get(data: dict, *names, default=None):
    lower = {str(k).casefold(): v for k, v in data.items()}
    for name in names:
        if name.casefold() in lower:
            return lower[name.casefold()]
    return default


def _kind_to_int(value) -> int:
    if isinstance(value, int):
        return value
    text = str(value or "").casefold()
    if "allscenario" in text or "all_scenario" in text:
        return 2
    if "scenario" in text:
        return 1
    return 0


def import_scanner_state(store, path: str) -> dict:
    """Parse TscRouteScanner state.json and replace scan history in SQLite."""
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise FileNotFoundError(f"Scanner state file not found: {file_path}")
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read scanner state: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError("Scanner state has an unexpected shape")

    scans_in = _ci_get(raw, "ScanHistory", "scans", default=[]) or []
    railworks = _ci_get(raw, "RailWorksFolder", default="") or ""
    configured = store.get_setting("railworks_root", "")
    if not isinstance(scans_in, list):
        raise ValueError("Expected a ScanHistory array.")
    if railworks and configured and os.path.normcase(os.path.abspath(railworks)) != os.path.normcase(os.path.abspath(configured)):
        raise ValueError("Scanner results belong to a different RailWorks folder. Select the matching root first.")
    if not configured:
        raise ValueError("Select and save your RailWorks folder before importing scans.")

    imported_scans = 0
    imported_assets = 0
    parsed = []
    for scan in scans_in:
        if not isinstance(scan, dict):
            continue
        kind = _kind_to_int(_ci_get(scan, "Kind", default=0))
        route_id = str(_ci_get(scan, "RouteId", "RouteID", default="") or "")
        scenario_id = str(_ci_get(scan, "ScenarioId", "ScenarioID", default="") or "")
        if not route_id or normalize_rel(route_id) != route_id or "/" in route_id:
            raise ValueError("Scan contains an invalid route ID.")
        assets_in = _ci_get(scan, "Assets", default=[]) or []
        missing_in = _ci_get(scan, "MissingAssets", default=[]) or []

        missing_paths = set()
        for item in missing_in:
            if isinstance(item, dict):
                path_value = str(_ci_get(item, "AssetRelativePath", default="") or "")
                if path_value:
                    missing_paths.add(fold(path_value))

        assets: list[dict] = []
        seen: set[str] = set()
        for item in assets_in:
            if not isinstance(item, dict):
                continue
            asset_path = str(_ci_get(item, "AssetRelativePath", default="") or "")
            if not asset_path:
                continue
            asset_path = normalize_rel(asset_path)
            if not fold(asset_path).startswith("assets/"):
                raise ValueError("Expected an Assets-relative blueprint path.")
            key = fold(asset_path)
            seen.add(key)
            assets.append({
                "asset_path": asset_path.replace("\\", "/"),
                "provider": str(_ci_get(item, "Provider", default="") or ""),
                "product": str(_ci_get(item, "Product", default="") or ""),
                "blueprint_id": str(_ci_get(item, "BlueprintId", "BlueprintID", default="") or ""),
                "is_missing": bool(_ci_get(item, "IsMissing", default=False)) or key in missing_paths,
                "ref_count": int(_ci_get(item, "ReferenceCount", default=1) or 1),
                "referenced_by": str(_ci_get(item, "ReferencedBy", default="") or ""),
            })
        for item in missing_in:
            if not isinstance(item, dict):
                continue
            asset_path = str(_ci_get(item, "AssetRelativePath", default="") or "")
            if not asset_path:
                continue
            asset_path = normalize_rel(asset_path)
            if not fold(asset_path).startswith("assets/"):
                raise ValueError("Expected an Assets-relative blueprint path.")
            key = fold(asset_path)
            if key in seen:
                continue
            seen.add(key)
            assets.append({
                "asset_path": asset_path.replace("\\", "/"),
                "provider": str(_ci_get(item, "Provider", default="") or ""),
                "product": str(_ci_get(item, "Product", default="") or ""),
                "blueprint_id": str(_ci_get(item, "BlueprintId", "BlueprintID", default="") or ""),
                "is_missing": True,
                "ref_count": 1,
                "referenced_by": str(_ci_get(item, "ReferencedBy", default="") or ""),
            })

        parsed.append({
            "scan_key": f"{kind}|{route_id.casefold()}|{scenario_id.casefold()}",
            "kind": kind,
            "route_id": route_id,
            "scenario_id": scenario_id,
            "scope_name": str(_ci_get(scan, "ScopeName", default="") or ""),
            "scanned_at": str(_ci_get(scan, "ScannedAt", default="") or ""),
            "files_inspected": int(_ci_get(scan, "FilesInspected", default=0) or 0),
            "references_found": int(_ci_get(scan, "ReferencesFound", default=0) or 0),
            "assets": assets,
        })
        imported_scans += 1
        imported_assets += len(assets)

    if not parsed:
        raise ValueError("No saved scans found; existing results were kept.")
    store.replace_scans(parsed)
    store.set_setting("scanner_state_path", str(file_path))
    store.log("scanner.import", f"{imported_scans} scans, {imported_assets} asset references from {file_path}")
    return {"scans": imported_scans, "assets": imported_assets, "path": str(file_path)}


# ---------------------------------------------------------------------------
# Presence checks including .ap asset archives (same logic as TscScanner)


class ArchiveIndex:
    """Index of file names stored inside Assets/**/*.ap archives."""

    _lock = threading.Lock()
    _cache: dict[str, tuple[float, dict[str, set[str]], tuple[str, ...]]] = {}
    TTL = 90.0

    def __init__(self, root: str):
        self.root = str(root)
        self._files: dict[str, set[str]] = {}
        self.warnings: tuple[str, ...] = ()
        self.built = False
        self._build()

    def _build(self) -> None:
        assets = Path(self.root) / "Assets"
        if not assets.is_dir():
            self.built = False
            return
        with self._lock:
            cached = self._cache.get(self.root)
            now = time.time()
            if cached and now - cached[0] < self.TTL:
                self._files = cached[1]
                self.warnings = cached[2]
                self.built = True
                return
        indexed: dict[str, set[str]] = {}
        errors = []
        try:
            for archive in assets.rglob("*"):
                if archive.suffix.casefold() != ".ap":
                    continue
                try:
                    rel_archive = archive.relative_to(Path(self.root)).as_posix()
                    safe_join(self.root, rel_archive)
                    with zipfile.ZipFile(fs_path(archive)) as zf:
                        archive_dir = archive.parent
                        for name in zf.namelist():
                            if name.endswith("/"):
                                continue
                            entry = nfc(name.replace("/", "\\").lstrip("\\"))
                            if entry.casefold().startswith("assets\\"):
                                effective = entry
                            else:
                                try:
                                    effective = os.path.relpath(
                                        str(archive_dir / entry.replace("\\", os.sep)),
                                        self.root,
                                    )
                                except ValueError:
                                    effective = entry
                            try:
                                effective = normalize_rel(effective)
                            except UnsafePath:
                                continue
                            indexed.setdefault(fold(effective), set()).add(fold(rel_archive))
                except (OSError, UnsafePath, zipfile.BadZipFile):
                    errors.append(rel_archive)
        except OSError as exc:
            errors.append(str(exc))
        self._files = indexed
        self.warnings = tuple(errors)
        self.built = True
        with self._lock:
            self._cache[self.root] = (time.time(), indexed, self.warnings)

    def contains(self, rel_path: str) -> bool:
        return fold(rel_path) in self._files

    def containers_for(self, rel_path: str) -> set[str]:
        return self._files.get(fold(rel_path), set())

    @classmethod
    def invalidate(cls, root: str | None = None) -> None:
        with cls._lock:
            if root is None:
                cls._cache.clear()
            else:
                cls._cache.pop(str(root), None)


def _root_available(root: str) -> bool:
    if not root:
        return False
    try:
        path = Path(root)
        return path.is_dir() and ((path / "Assets").is_dir() or (path / "Content" / "Routes").is_dir())
    except OSError:
        return False


def file_present(root: str, rel_path: str, archive_index: ArchiveIndex | None) -> bool:
    if not _root_available(root):
        return False
    try:
        candidate = safe_join(root, rel_path)
        if Path(fs_path(candidate)).is_file():
            return True
    except (OSError, UnsafePath):
        pass
    if archive_index is not None:
        return archive_index.contains(rel_path)
    return False


def _route_display_name(root: str, route_id: str) -> str:
    if not _root_available(root) or not route_id:
        return ""
    try:
        metadata = safe_join(root, f"Content/Routes/{route_id}/RouteProperties.xml")
        with open(fs_path(metadata), "rb") as f:
            raw = f.read(200_000)
    except (OSError, UnsafePath):
        return ""
    try:
        root_node = ET.fromstring(raw)
        display = next((n for n in root_node.iter() if n.tag.rsplit("}", 1)[-1] == "DisplayName"), None)
        if display is not None:
            return next((txt.strip()[:200] for txt in display.itertext() if txt.strip()), "")
    except ET.ParseError:
        pass
    return ""


def build_overview(store, root: str | None = None, *, include_asset_details=False) -> dict:
    """Compute routes, missing assets, per-mod dependents from stored scans."""
    root = root if root is not None else store.get_setting("railworks_root", "")
    root_ok = _root_available(root)
    scans = store.list_scans()
    archive_index = ArchiveIndex(root) if root_ok and scans else None

    mods = store.list_mods()
    active_files = store.all_active_mod_files()

    files_by_mod: dict[int, list[dict]] = {}
    exact_owner: dict[str, dict[int, dict]] = {}
    mods_by_id = {m["id"]: m for m in mods}
    for row in active_files:
        files_by_mod.setdefault(row["mod_id"], []).append(row)
        key = fold(row["rel_path"])
        exact_owner.setdefault(key, {})[row["mod_id"]] = row

    scan_assets = store.all_scan_assets()

    asset_details: dict[str, dict] = {}
    missing_rows: list[dict] = []
    route_assets: dict[str, set[str]] = {}
    route_scans: dict[str, list[dict]] = {}
    route_mods: dict[str, set[int]] = {}
    mod_dependents: dict[int, set[tuple[str, str]]] = {}
    mod_missing_refs: dict[int, set[str]] = {}

    route_kinds: dict[str, set[int]] = {}
    for scan in scans:
        route_scans.setdefault(scan["route_id"], []).append(scan)
        route_kinds.setdefault(scan["route_id"], set()).add(scan["kind"])
    route_display = {rid: (_route_display_name(root, rid) or rid) for rid in route_scans}

    def has_detailed(route_id: str) -> bool:
        return bool(route_kinds.get(route_id, set()) & {0, 1})

    def effective_rows(route_id: str | None = None):
        for row in scan_assets:
            if route_id is not None and row["route_id"].casefold() != route_id.casefold():
                continue
            if row["kind"] == 2 and has_detailed(row["route_id"]):
                continue  # Detailed route/scenario scans supersede the aggregate.
            yield row

    seen_assets: set[tuple[str, str]] = set()
    for row in effective_rows():
        rel = row["asset_path"]
        key = fold(rel)
        provider = row["provider"]
        product = row["product"]
        loose = file_present(root, rel, None) if root_ok else False
        packed = archive_index.containers_for(rel) if archive_index else set()
        exact = exact_owner.get(key, {})
        owners = dict(exact) if loose or not packed else {}
        if not loose:
            for archive_path in packed:
                owners.update(exact_owner.get(archive_path, {}))
        owner_mods = [mods_by_id[i] for i in sorted(owners)]
        owner_mod = owner_mods[0] if owner_mods else None
        present = loose or bool(packed) if root_ok else not bool(row["is_missing"])
        state = "ok" if present and owners else "unmanaged" if present else "damaged" if owners else "missing"

        detail = asset_details.get(key)
        if detail is None:
            detail = {
                "asset_path": rel,
                "provider": provider,
                "product": product,
                "blueprint_id": row["blueprint_id"],
                "state": state,
                "present": present,
                "owner_mod_id": owner_mod["id"] if owner_mod else None,
                "owner_mod_names": [m["name"] for m in owner_mods],
                "owner_mod_name": owner_mod["name"] if owner_mod else "",
                "owner_provider": owner_mod["provider"] if owner_mod else "",
                "owner_product": owner_mod["product"] if owner_mod else "",
                "ref_count": 0,
                "routes": set(),
                "scenarios": set(),
                "scopes": {},
            }
            asset_details[key] = detail
        # A row for the same asset in another scan may have a better owner state.
        if owner_mod is not None and detail["owner_mod_id"] is None:
            detail["owner_mod_id"] = owner_mod["id"]
            detail["owner_mod_name"] = owner_mod["name"]
        if detail["state"] == "unmanaged" and state in ("ok", "damaged"):
            detail["state"] = state
        detail["ref_count"] = max(detail["ref_count"], max(1, int(row["ref_count"] or 1)))
        if row["route_id"]:
            detail["routes"].add(row["route_id"])
            route_assets.setdefault(row["route_id"], set()).add(key)
        if row["scenario_id"]:
            detail["scenarios"].add(row["scenario_id"])
        scope_key = (row["route_id"], row["scenario_id"] if row["kind"] == 1 else "", row["kind"] == 2)
        detail["scopes"].setdefault(scope_key, {
            "route_id": row["route_id"],
            "route_name": route_display.get(row["route_id"], row["route_id"]),
            "scenario_id": row["scenario_id"] if row["kind"] == 1 else "",
            "scope_name": row["scope_name"],
            "aggregate": row["kind"] == 2,
        })

        route_key = (row["scan_key"], key)
        if route_key in seen_assets:
            continue
        seen_assets.add(route_key)
        aggregate = row["kind"] == 2
        scope = (row["route_id"], row["scenario_id"] if row["kind"] == 1 else "", aggregate)
        for mod in owner_mods:
            route_mods.setdefault(row["route_id"], set()).add(mod["id"])
            mod_dependents.setdefault(mod["id"], set()).add(scope)

    for key, detail in asset_details.items():
        if detail["state"] == "damaged" and detail["owner_mod_id"]:
            mod_missing_refs.setdefault(detail["owner_mod_id"], set()).add(key)

    # Missing list = assets that are absent and have no provider mod installed,
    # plus assets a mod claims to provide but whose file is gone.
    for detail in asset_details.values():
        if detail["state"] in ("missing", "damaged"):
            missing_rows.append({
                "asset_path": detail["asset_path"],
                "provider": detail["provider"],
                "product": detail["product"],
                "blueprint_id": detail["blueprint_id"],
                "state": detail["state"],
                "owner_mod_id": detail["owner_mod_id"],
                "owner_mod_name": detail["owner_mod_name"],
                "ref_count": detail["ref_count"],
                "routes": sorted(detail["routes"]),
                "scenarios": sorted(detail["scenarios"]),
                "scopes": sorted(detail["scopes"].values(), key=lambda x: (x["route_name"].casefold(), x["aggregate"], x["scenario_id"].casefold())),
            })

    missing_by_route = {}
    for missing in missing_rows:
        for rid in missing["routes"]:
            missing_by_route.setdefault(rid, []).append(missing)

    def route_public(route_id: str) -> dict:
        scans_for_route = route_scans.get(route_id, [])
        missing_for_route = missing_by_route.get(route_id, [])
        assets_for_route = route_assets.get(route_id, set())
        return {
            "route_id": route_id,
            "name": route_display.get(route_id) or route_id,
            "scans": [
                {
                    "id": s["id"],
                    "kind": s["kind"],
                    "kind_label": {0: "Route", 1: "Scenario", 2: "All scenarios"}.get(s["kind"], "Scan"),
                    "scenario_id": s["scenario_id"],
                    "scope_name": s["scope_name"],
                    "scanned_at": s["scanned_at"],
                    "files_inspected": s["files_inspected"],
                    "references_found": s["references_found"],
                }
                for s in scans_for_route
            ],
            "asset_count": len(assets_for_route),
            "missing_count": len(missing_for_route),
            "missing_assets": sorted(m["asset_path"] for m in missing_for_route)[:200],
            "mod_ids": sorted(route_mods.get(route_id, set())),
            "runnable": len(missing_for_route) == 0,
        }

    routes = [route_public(route_id) for route_id in route_scans]
    routes.sort(key=lambda r: r["name"].casefold())

    mod_rows = []
    for mod in mods:
        files = files_by_mod.get(mod["id"], [])
        dependents = sorted(mod_dependents.get(mod["id"], set()), key=lambda d: (d[0].casefold(), d[1].casefold(), d[2]))
        present_count = 0
        for f in files:
            if root_ok:
                if file_present(root, f["rel_path"], archive_index):
                    present_count += 1
            else:
                present_count += 1
        mod_rows.append({
            **mod,
            "dependents_count": len(dependents),
            "dependents": [
                {
                    "route_id": route_id,
                    "scenario_id": scenario_id,
                    "aggregate": aggregate,
                    "scope": "All-scenarios aggregate (scenario not identified)" if aggregate else ("Scenario" if scenario_id else "Route"),
                }
                for route_id, scenario_id, aggregate in dependents
            ][:300],
            "missing_refs": len(mod_missing_refs.get(mod["id"], set())),
            "tracked_files": len(files),
            "present_files": present_count,
        })

    return {
        "root": root,
        "root_available": root_ok,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mods": mod_rows,
        "routes": routes,
        "missing": missing_rows,
        "asset_count": len(asset_details),
        "scans": len(scans),
        "archive_warnings": list(archive_index.warnings) if archive_index else [],
        **({"asset_details": asset_details} if include_asset_details else {}),
    }


def route_detail(store, route_id: str, root: str | None = None) -> dict:
    overview = build_overview(store, root, include_asset_details=True)
    route = next((r for r in overview["routes"] if r["route_id"].casefold() == route_id.casefold()), None)
    if route is None:
        raise KeyError(route_id)
    rows = []
    scans_by_id = {s["id"]: s for s in store.list_scans()}
    route_scans_all = [s for s in scans_by_id.values() if s["route_id"].casefold() == route_id.casefold()]
    detailed = any(s["kind"] in (0, 1) for s in route_scans_all)
    for scan in route_scans_all:
        if scan["kind"] == 2 and detailed:
            continue
        for asset in store.scan_assets(scan["id"]):
            detail = overview["asset_details"].get(fold(asset["asset_path"]), {})
            rows.append({
                **asset,
                "scope_name": scan["scope_name"],
                "kind_label": {0: "Route", 1: "Scenario", 2: "All scenarios"}.get(scan["kind"], "Scan"),
                "aggregate": scan["kind"] == 2,
                "state": detail.get("state", "unknown"),
                "owner_mod_id": detail["owner_mod_id"] if detail else None,
                "owner_mod_name": ", ".join(detail.get("owner_mod_names", [])),
            })
    return {**route, "rows": rows}


def find_library_providers(store, asset_path: str, limit: int = 20) -> list[dict]:
    """Search configured library folders for a file that would satisfy an asset."""
    roots = config.parse_library_roots(store.get_setting("library_roots", "[]"))
    rel = nfc(asset_path).replace("\\", "/").lstrip("/")
    tail = rel
    if tail.casefold().startswith("assets/"):
        tail = tail[7:]
    tail_fold = tail.casefold()
    name_fold = Path(rel).name.casefold()
    results: list[dict] = []
    seen: set[str] = set()

    for root in roots:
        root_path = Path(root)
        if not root_path.is_dir():
            continue
        # Directory-based library: match by path suffix.
        for dirpath, _dirnames, filenames in os.walk(root_path):
            for filename in filenames:
                if filename.casefold() != name_fold:
                    continue
                full = Path(dirpath) / filename
                full_fold = full.as_posix().casefold()
                if not full_fold.endswith(tail_fold):
                    continue
                key = fold(str(full))
                if key in seen:
                    continue
                seen.add(key)
                results.append({"path": str(full), "kind": "file", "library_root": str(root_path)})
                if len(results) >= limit:
                    return results
        # Archive-based library (.zip/.rwp/.rdp).
        for archive in root_path.rglob("*"):
            if archive.suffix.casefold() not in (".zip", ".rwp", ".rdp", ".rpk"):
                continue
            try:
                with zipfile.ZipFile(archive) as zf:
                    for entry in zf.namelist():
                        entry_norm = nfc(entry).replace("\\", "/")
                        if entry_norm.casefold().endswith(tail_fold):
                            key = fold(str(archive)) + "|" + entry_norm.casefold()
                            if key in seen:
                                continue
                            seen.add(key)
                            results.append({
                                "path": str(archive),
                                "kind": "archive",
                                "entry": entry_norm,
                                "library_root": str(root_path),
                            })
                            if len(results) >= limit:
                                return results
                            break
            except (OSError, zipfile.BadZipFile):
                continue
    return results
