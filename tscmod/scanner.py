"""Bridge to TscRouteScanner output and dependency analysis.

TscRouteScanner (C#) resolves Provider/Product/BlueprintID references from
route/scenario files (SERZ -> XML) and stores the result in
%LOCALAPPDATA%\\TscRouteScanner\\state.json. We read that file directly and
correlate asset references with the files our installer tracks, so the manager
can answer: which route depends on which mod, and which assets are missing.
"""
from __future__ import annotations

import json
import os
import re
import stat
import threading
import time
import zipfile
from pathlib import Path

from . import config
from .containers import decode_text
from .localisation import MAX_METADATA, display_name, metadata_display_name
from .naming import UnsafePath, fold, nfc, safe_join, normalize_rel, fs_path

_KIND_LABELS = {0: "Route", 1: "Scenario", 2: "All scenarios"}
_SCOPE_PREFIX = re.compile(r"^\s*(Route|Scenario|All scenarios)\s*:\s*", re.IGNORECASE)
_SCOPE_DESCRIPTIONS = {
    "route": "Route",
    "scenario": "Scenario",
    "unknown_scenario": "Scenario not identified",
    "aggregate": "All-scenarios aggregate (scenario not identified)",
    "unknown": "Unknown scan",
}


def _scope_type(kind: int, scenario_id: str) -> str:
    if kind == 0:
        return "route"
    if kind == 1:
        return "scenario" if scenario_id else "unknown_scenario"
    return "aggregate" if kind == 2 else "unknown"


def _scope_parts(source, kind: int) -> tuple[str, bool]:
    """Return a scope's name and whether its stored label had a prefix."""
    context = "scenario" if kind == 1 else "route"
    prefixed = False
    if isinstance(source, str) and (prefix := _SCOPE_PREFIX.match(source[:100])):
        if prefix.group(1).casefold() != _KIND_LABELS.get(kind, "").casefold():
            return "", False
        source = source[prefix.end():]
        prefixed = True
    return display_name(source, context=context), prefixed


def _scope_label(source, kind: int, *, route_name: str = "", scenario_id: str = "") -> str:
    name, prefixed = _scope_parts(source, kind)
    if name:
        return f"{_KIND_LABELS[kind]}: {name}" if prefixed else name
    if kind == 0 or kind == 2:
        return f"{_KIND_LABELS[kind]}: {route_name}" if route_name else _KIND_LABELS[kind]
    if kind == 1:
        name = display_name(scenario_id, context="scenario")
        return f"Scenario: {name}" if name else "Scenario not identified"
    return "Unknown scan"


def _public_scope(scan: dict, route_name: str) -> dict:
    kind = scan["kind"]
    scenario_id = scan["scenario_id"] if kind == 1 else ""
    scope_type = _scope_type(kind, scenario_id)
    return {
        "route_id": scan["route_id"],
        "route_name": route_name,
        "scenario_id": scenario_id,
        "scope_type": scope_type,
        "scope_name": _scope_label(scan["scope_name"], kind, route_name=route_name, scenario_id=scenario_id),
        "aggregate": kind == 2,
    }


def _scope_key(scope: dict) -> tuple[str, str, str]:
    return (scope["route_id"], scope["scenario_id"], scope["scope_type"])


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
    if "allscenario" in re.sub(r"[\s_-]+", "", text):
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
    explicit_route_names = {}
    for scan in scans_in:
        if not isinstance(scan, dict):
            continue
        kind = _kind_to_int(_ci_get(scan, "Kind", default=0))
        route_id = str(_ci_get(scan, "RouteId", "RouteID", default="") or "")
        scenario_id = str(_ci_get(scan, "ScenarioId", "ScenarioID", default="") or "")
        if not route_id or normalize_rel(route_id) != route_id or "/" in route_id:
            raise ValueError("Scan contains an invalid route ID.")
        explicit_route_name = display_name(_ci_get(scan, "RouteName", "RouteDisplayName"))
        if explicit_route_name:
            explicit_route_names.setdefault(route_id.casefold(), explicit_route_name)
        explicit_scope_name = (display_name(_ci_get(scan, "ScenarioName", "ScenarioDisplayName"), context="scenario")
                               if kind == 1 else explicit_route_name if kind in (0, 2) else "")
        scope_name = _ci_get(scan, "ScopeName", "DisplayName", default="")
        if not explicit_scope_name:
            context = "scenario" if kind == 1 else "route"
            explicit_scope_name = display_name(_ci_get(scan, "DisplayName", "Name"), context=context)
        if explicit_scope_name and kind in _KIND_LABELS:
            scope_name = f"{_KIND_LABELS[kind]}: {explicit_scope_name}"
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
            "scope_name": _scope_label(scope_name, kind, scenario_id=scenario_id),
            "scanned_at": str(_ci_get(scan, "ScannedAt", default="") or ""),
            "files_inspected": int(_ci_get(scan, "FilesInspected", default=0) or 0),
            "references_found": int(_ci_get(scan, "ReferencesFound", default=0) or 0),
            "assets": assets,
        })
        imported_scans += 1
        imported_assets += len(assets)

    if not parsed:
        raise ValueError("No saved scans found; existing results were kept.")
    _replace_imported_scans(store, parsed, explicit_route_names)
    store.set_setting("scanner_state_path", str(file_path))
    store.log("scanner.import", f"{imported_scans} scans, {imported_assets} asset references from {file_path}")
    return {"scans": imported_scans, "assets": imported_assets, "path": str(file_path)}


def _replace_imported_scans(store, scans: list[dict], explicit_route_names: dict[str, str]) -> None:
    # Keep imported names on the real scan rows, not in scenario labels or
    # global settings. Older databases need the column only on first import.
    # Use the Store's scan writer inside the same transaction for atomicity.
    with store.transaction() as conn:
        conn.execute("DELETE FROM scan_assets")
        conn.execute("DELETE FROM scans")
        if "route_name" not in {col["name"] for col in conn.execute("PRAGMA table_info(scans)")}:
            conn.execute("ALTER TABLE scans ADD COLUMN route_name TEXT NOT NULL DEFAULT ''")
        for scan in scans:
            explicit = explicit_route_names.get(scan["route_id"].casefold(), "")
            if explicit and scan["kind"] in (0, 2):
                scan["scope_name"] = f"{_KIND_LABELS[scan['kind']]}: {explicit}"
            scan_id = store._replace_scan(scan, conn)
            if explicit:
                conn.execute("UPDATE scans SET route_name=? WHERE id=?", (explicit, scan_id))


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
                rel_archive = archive.relative_to(Path(self.root)).as_posix()
                try:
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
                            indexed.setdefault(fold(effective), set()).add(rel_archive)
                except (OSError, UnsafePath, zipfile.BadZipFile, RuntimeError):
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
            return metadata_display_name(decode_text(f.read(MAX_METADATA)))
    except (OSError, UnsafePath):
        return ""


def _asset_presence(root: str, rel: str, archive_index: ArchiveIndex | None) -> tuple[str, bool, tuple[str, ...]]:
    """Presence, exact loose-file hit and all verified archive member locations."""
    if archive_index is None:
        return "unknown", False, ()
    packed = tuple(sorted(archive_index.containers_for(rel), key=lambda p: (fold(p), p)))
    try:
        loose = stat.S_ISREG(Path(fs_path(safe_join(root, rel))).stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        loose = False
    except (OSError, UnsafePath):
        return ("present" if packed else "unknown"), False, packed
    if loose or packed:
        return "present", loose, packed
    return ("unknown" if archive_index.warnings else "missing"), False, ()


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
    mod_dependents: dict[int, set[tuple[str, str, str]]] = {}
    mod_missing_refs: dict[int, set[str]] = {}

    for scan in scans:
        route_scans.setdefault(scan["route_id"], []).append(scan)

    def route_name(route_id: str, scans: list[dict]) -> str:
        for scan in scans:
            if name := scan.get("route_name"):
                return name
        name = _route_display_name(root, route_id)
        if name:
            return name
        # Do not promote a scenario name into a route name; prefer the
        # route scan to an all-scenarios label if there is no local XML.
        for kind in (0, 2):
            for scan in scans:
                if scan["kind"] == kind:
                    name, _ = _scope_parts(scan["scope_name"], kind)
                    if name and name != _KIND_LABELS[kind]:
                        return name
        return display_name(route_id) or "Unknown route"

    route_display = {rid: route_name(rid, grouped) for rid, grouped in route_scans.items()}
    scan_scopes = {s["id"]: _public_scope(s, route_display[s["route_id"]]) for s in scans}
    # Route scans cover a different scope. Only identified scenarios can
    # account for aggregate references, and duplicate rows for one scenario
    # must not inflate its coverage.
    scenario_counts: dict[tuple[str, str], dict[str, int]] = {}
    for row in scan_assets:
        if row["kind"] == 1 and row["scenario_id"]:
            counts = scenario_counts.setdefault((row["route_id"], fold(row["asset_path"])), {})
            scenario = row["scenario_id"].casefold()
            counts[scenario] = max(counts.get(scenario, 0), row["ref_count"])
    covered_counts = {key: sum(counts.values()) for key, counts in scenario_counts.items()}
    effective_asset_ids = set()

    for row in scan_assets:
        rid = row["route_id"]
        rel = row["asset_path"]
        key = fold(rel)
        if row["kind"] == 2 and covered_counts.get((rid, key), 0) >= row["ref_count"]:
            continue  # Named scenarios account for this aggregate reference.
        if include_asset_details:
            effective_asset_ids.add(row["id"])
        detail = asset_details.get(key)
        if detail is None:
            presence, loose, packed = _asset_presence(root, rel, archive_index)
            owner_evidence = []
            matches = [("reference_path", rel)] + [("archive_member", path) for path in packed]
            for match_kind, matched_path in matches:
                for mod_id, manifest in sorted(exact_owner.get(fold(matched_path), {}).items()):
                    if mod_id not in mods_by_id:
                        continue
                    owner_evidence.append({
                        "mod_id": mod_id, "mod_name": mods_by_id[mod_id]["name"],
                        "matched_path": manifest["rel_path"], "match_kind": match_kind,
                    })
            owner_ids = sorted({fact["mod_id"] for fact in owner_evidence})
            owner_mods = [mods_by_id[i] for i in owner_ids]
            owner = owner_mods[0] if owner_mods else None
            evidence_state = presence if presence != "present" else (
                "ambiguous" if len(owner_ids) > 1 else "owned" if owner_ids else "unmanaged"
            )
            state = {"owned": "ok", "ambiguous": "ok"}.get(evidence_state, evidence_state)
            if evidence_state == "missing" and owner_ids:
                state = "damaged"
            detail = {
                "asset_path": rel,
                "provider": row["provider"],
                "product": row["product"],
                "blueprint_id": row["blueprint_id"],
                "state": state,
                "evidence_state": evidence_state,
                "presence": presence,
                "present": presence == "present",
                "presence_evidence": {"loose": loose, "archives": list(packed)},
                "owner_mod_id": owner["id"] if owner else None,
                "owner_mod_ids": owner_ids,
                "owner_mod_names": [m["name"] for m in owner_mods],
                "ownership_ambiguous": len(owner_ids) > 1,
                "owner_evidence": owner_evidence,
                "owner_mod_name": owner["name"] if owner else "",
                "owner_provider": owner["provider"] if owner else "",
                "owner_product": owner["product"] if owner else "",
                "ref_count": 0,
                "routes": set(),
                "scenarios": set(),
                "scopes": {},
            }
            asset_details[key] = detail
        detail["ref_count"] = max(detail["ref_count"], max(1, int(row["ref_count"] or 1)))
        if rid:
            detail["routes"].add(rid)
            route_assets.setdefault(rid, set()).add(key)
        scope = scan_scopes[row["scan_id"]]
        if scope["scenario_id"]:
            detail["scenarios"].add(scope["scenario_id"])
        scope_key = _scope_key(scope)
        detail["scopes"].setdefault(scope_key, scope)
        for mod_id in detail["owner_mod_ids"]:
            route_mods.setdefault(rid, set()).add(mod_id)
            mod_dependents.setdefault(mod_id, set()).add(scope_key)
            if detail["state"] == "damaged":
                mod_missing_refs.setdefault(mod_id, set()).add(key)

    for detail in asset_details.values():
        if detail["presence"] == "missing":
            missing_rows.append({
                **{key: detail[key] for key in (
                    "asset_path", "provider", "product", "blueprint_id", "state", "evidence_state",
                    "presence", "owner_mod_id", "owner_mod_name", "owner_mod_ids", "owner_mod_names",
                    "owner_evidence", "ownership_ambiguous", "ref_count",
                )},
                "routes": sorted(detail["routes"]),
                "scenarios": sorted(detail["scenarios"]),
                "scopes": sorted(detail["scopes"].values(), key=lambda x: (
                    x["route_name"].casefold(), x["aggregate"], x["scenario_id"].casefold(), x["scope_type"],
                )),
            })

    missing_by_route = {}
    for missing in missing_rows:
        for rid in missing["routes"]:
            missing_by_route.setdefault(rid, []).append(missing)

    def route_public(route_id: str) -> dict:
        scans_for_route = route_scans.get(route_id, [])
        missing_for_route = missing_by_route.get(route_id, [])
        assets_for_route = route_assets.get(route_id, set())
        unknown_count = sum(asset_details[key]["presence"] == "unknown" for key in assets_for_route)
        return {
            "route_id": route_id,
            "name": route_display[route_id],
            "scans": [
                {
                    "id": s["id"],
                    "kind": s["kind"],
                    "kind_label": _KIND_LABELS.get(s["kind"], "Scan"),
                    "scenario_id": s["scenario_id"],
                    "scope_name": scan_scopes[s["id"]]["scope_name"],
                    "scope_type": scan_scopes[s["id"]]["scope_type"],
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
            "unknown_count": unknown_count,
            "runnable": not missing_for_route and unknown_count == 0,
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
                    "aggregate": scope_type == "aggregate",
                    "scope": _SCOPE_DESCRIPTIONS[scope_type],
                }
                for route_id, scenario_id, scope_type in dependents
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
        **({"asset_details": asset_details, "effective_asset_ids": effective_asset_ids} if include_asset_details else {}),
    }


def route_detail(store, route_id: str, root: str | None = None) -> dict:
    overview = build_overview(store, root, include_asset_details=True)
    route = next((r for r in overview["routes"] if r["route_id"].casefold() == route_id.casefold()), None)
    if route is None:
        raise KeyError(route_id)
    rows = []
    groups = {}
    dependent_scopes = {}
    for scan in route["scans"]:
        scope = _public_scope({**scan, "route_id": route["route_id"]}, route["name"])
        scope_key = _scope_key(scope)
        for asset in store.scan_assets(scan["id"]):
            if asset["id"] not in overview["effective_asset_ids"]:
                continue
            detail = overview["asset_details"].get(fold(asset["asset_path"]), {})
            kind = detail.get("evidence_state", "unknown")
            owner_ids = detail.get("owner_mod_ids", [])
            owner_names = detail.get("owner_mod_names", [])
            row = {
                # Source files may be absolute/private scanner paths. The
                # asset path and public scope supply the actionable evidence.
                **{key: value for key, value in asset.items() if key != "referenced_by"},
                **scope,
                "kind_label": _KIND_LABELS.get(scan["kind"], "Scan"),
                "state": detail.get("state", "unknown"),
                "evidence_state": kind,
                "presence": detail.get("presence", "unknown"),
                "presence_evidence": detail.get("presence_evidence", {"loose": False, "archives": []}),
                "owner_mod_id": detail.get("owner_mod_id"),
                "owner_mod_name": ", ".join(owner_names),
                "owner_mod_ids": owner_ids,
                "owner_mod_names": owner_names,
                "ownership_ambiguous": len(owner_ids) > 1,
                "owner_evidence": detail.get("owner_evidence", []),
            }
            rows.append(row)

            group_id, label = _evidence_group(kind, owner_ids, owner_names)
            if group_id not in groups:
                groups[group_id] = {
                    "group_id": group_id,
                    "kind": kind,
                    "state": kind,
                    "label": label,
                    "owner_mod_ids": set(),
                    "rows": [],
                    "assets": set(),
                    "routes": set(),
                    "scopes": set(),
                }
            group = groups[group_id]
            group["owner_mod_ids"].update(owner_ids)
            group["rows"].append(row)
            group["assets"].add(fold(row["asset_path"]))
            group["routes"].add(scope["route_id"])
            if owner_ids:
                group["scopes"].add(scope_key)
                if scope_key not in dependent_scopes:
                    dependent_scopes[scope_key] = {**scope, "state": "dependent", "owner_mod_ids": set(), "assets": set()}
                dependent_scopes[scope_key]["owner_mod_ids"].update(owner_ids)
                dependent_scopes[scope_key]["assets"].add(fold(row["asset_path"]))

    names_by_id = {m["id"]: m["name"] for m in overview["mods"]}
    asset_groups = []
    for group in groups.values():
        owner_ids = sorted(group["owner_mod_ids"])
        asset_groups.append({
            **{key: group[key] for key in ("group_id", "kind", "state", "label", "rows")},
            "owner_mod_ids": owner_ids,
            "owner_mod_names": [names_by_id[mod_id] for mod_id in owner_ids],
            "asset_count": len(group["assets"]),
            "route_count": len(group["routes"]),
            "dependent_count": len(group["scopes"]),
        })
    order = {state: i for i, state in enumerate(("owned", "ambiguous", "unmanaged", "missing", "unknown"))}
    asset_groups.sort(key=lambda group: (order[group["kind"]], group["label"].casefold(), group["group_id"]))
    dependents = []
    for fact in dependent_scopes.values():
        owner_ids = sorted(fact["owner_mod_ids"])
        dependents.append({
            **{key: value for key, value in fact.items() if key not in {"assets", "owner_mod_ids"}},
            "owner_mod_ids": owner_ids,
            "owner_mod_names": [names_by_id[mod_id] for mod_id in owner_ids],
            "asset_count": len(fact["assets"]),
        })
    return {**route, "rows": rows, "asset_groups": asset_groups, "dependent_scopes": dependents}


def _evidence_group(kind: str, owner_ids: list[int], owner_names: list[str]) -> tuple[str, str]:
    if kind == "owned":
        return f"mod:{owner_ids[0]}", owner_names[0]
    if kind == "ambiguous":
        return "ambiguous:" + ",".join(map(str, owner_ids)), "Ambiguous ownership: " + ", ".join(owner_names)
    return kind, {"unmanaged": "Unmanaged files", "missing": "Missing assets", "unknown": "Presence unknown"}[kind]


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
