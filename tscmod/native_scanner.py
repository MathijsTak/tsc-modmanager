"""Built-in route/scenario reference scanner for the GUI.

Ports the reference resolution used by the C# TscRouteScanner: route and
scenario .bin files are converted to XML with RailWorks' own ``serz.exe`` (or
read directly when they are plain XML text), then Provider/Product/BlueprintID
blocks are collected and checked against loose files and ``.ap`` archives.

The scan is deliberately read-only for the game folder. Results are written to
the manager's `scans`/`scan_assets` tables.
"""
from __future__ import annotations

import html
import ntpath
import os
import re
import zlib
import subprocess
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .containers import decode_text
from .naming import UnsafePath, fold, nfc, normalize_rel
from .scanner import ArchiveIndex, file_present

ROUTE_FOLDERS = ("Scenery", "Networks", "LoftTiles", "RoadTiles", "Terrain", "MixMap", "Stations")

ABS_RE = re.compile(
    r"<(?P<tag>(?:iBlueprintLibrary-)?cAbsoluteBlueprintID)\b[^>]*>(?P<body>.*?)</(?P=tag)\s*>",
    re.IGNORECASE | re.DOTALL,
)
LEAF_RE = re.compile(
    r"<(?P<name>Provider|Product|BlueprintID)\b[^>]*>(?P<value>[^<]*)</(?P=name)\s*>",
    re.IGNORECASE | re.DOTALL,
)


@dataclass
class Route:
    route_id: str
    name: str
    path: str
    is_packed: bool
    scenarios: int = 0
    metadata: str = ""


@dataclass
class Scenario:
    scenario_id: str
    name: str
    scenario_type: str
    path: str
    is_packed: bool


def find_serz(root: str) -> str | None:
    root_path = Path(root)
    for name in ("serz.exe", "Serz.exe", "SERZ.EXE"):
        candidate = root_path / name
        if candidate.is_file():
            return str(candidate)
    try:
        for entry in root_path.iterdir():
            if entry.is_file() and entry.name.casefold() == "serz.exe":
                return str(entry)
    except OSError:
        pass
    return None


def _display_name(xml: str) -> str:
    for tag in ("DisplayName", "Name"):
        match = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", xml, re.IGNORECASE | re.DOTALL)
        if match:
            value = html.unescape(match.group(1)).strip()
            if value:
                return value[:200]
    return ""


def _scenario_type(xml: str) -> str:
    for tag in ("ScenarioClass", "ScenarioType"):
        match = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", xml, re.IGNORECASE | re.DOTALL)
        if match:
            value = html.unescape(match.group(1)).strip()
            if value:
                return value[:100]
    return "Unknown"


def list_routes(root: str) -> list[Route]:
    routes_dir = Path(root) / "Content" / "Routes"
    if not routes_dir.is_dir():
        return []
    routes: dict[str, Route] = {}
    try:
        dirs = [p for p in routes_dir.iterdir() if p.is_dir()]
    except OSError:
        dirs = []
    for directory in dirs:
        properties = directory / "RouteProperties.xml"
        xml = ""
        if properties.is_file():
            try:
                xml = decode_text(properties.read_bytes()[:200_000])
            except OSError:
                pass
        scenarios = 0
        scenarios_dir = directory / "Scenarios"
        if scenarios_dir.is_dir():
            try:
                scenarios = sum(1 for p in scenarios_dir.iterdir() if p.is_dir())
            except OSError:
                scenarios = 0
        routes[directory.name.casefold()] = Route(
            route_id=directory.name, name=_display_name(xml) or directory.name,
            path=str(directory), is_packed=False, scenarios=scenarios,
            metadata=str(properties) if properties.is_file() else "",
        )
    for archive in routes_dir.rglob("*.ap"):
        try:
            with zipfile.ZipFile(archive) as zf:
                props = next((e for e in zf.namelist() if e.replace("\\", "/").casefold().endswith("routeproperties.xml")), None)
                if props is None:
                    continue
                xml = decode_text(zf.read(props)[:200_000])
                scenario_ids = set()
                for entry in zf.namelist():
                    parts = entry.replace("\\", "/").split("/")
                    for i, part in enumerate(parts[:-1]):
                        if part.casefold() == "scenarios" and i + 1 < len(parts) - 1:
                            scenario_ids.add(parts[i + 1].casefold())
                route_id = archive.parent.name
                routes.setdefault(route_id.casefold(), Route(
                    route_id=route_id, name=_display_name(xml) or route_id,
                    path=str(archive), is_packed=True, scenarios=len(scenario_ids),
                    metadata=archive.name + "|" + props,
                ))
        except (OSError, zipfile.BadZipFile, RuntimeError, zlib.error, KeyError):
            continue
    return sorted(routes.values(), key=lambda r: r.name.casefold())


def list_scenarios(root: str, route: Route) -> list[Scenario]:
    scenarios: dict[str, Scenario] = {}
    if not route.is_packed:
        directory = Path(route.path) / "Scenarios"
        if not directory.is_dir():
            return []
        try:
            scenario_dirs = list(directory.iterdir())
        except OSError:
            return []
        for scenario_dir in scenario_dirs:
            if not scenario_dir.is_dir():
                continue
            props = scenario_dir / "ScenarioProperties.xml"
            xml = ""
            if props.is_file():
                try:
                    xml = decode_text(props.read_bytes()[:200_000])
                except OSError:
                    pass
            scenarios[scenario_dir.name.casefold()] = Scenario(
                scenario_dir.name, _display_name(xml) or scenario_dir.name,
                _scenario_type(xml), str(scenario_dir), False,
            )
    else:
        try:
            with zipfile.ZipFile(route.path) as zf:
                for entry in zf.namelist():
                    norm = entry.replace("\\", "/")
                    if not norm.casefold().endswith("scenarioproperties.xml"):
                        continue
                    parts = norm.split("/")
                    idx = next((i for i, p in enumerate(parts) if p.casefold() == "scenarios"), None)
                    if idx is None or idx + 1 >= len(parts) - 1:
                        continue
                    scenario_id = parts[idx + 1]
                    xml = decode_text(zf.read(entry)[:200_000])
                    scenarios[scenario_id.casefold()] = Scenario(
                        scenario_id, _display_name(xml) or scenario_id, _scenario_type(xml),
                        route.path + "|" + "/".join(parts[:idx + 2]), True,
                    )
        except (OSError, zipfile.BadZipFile, RuntimeError, zlib.error, KeyError):
            return []
    return sorted(scenarios.values(), key=lambda s: s.name.casefold())


def _route_sources(route: Route):
    if not route.is_packed:
        root = Path(route.path)
        for folder in ROUTE_FOLDERS:
            folder_path = root / folder
            if folder_path.is_dir():
                for path in folder_path.rglob("*.bin"):
                    if path.is_file():
                        yield ("loose", str(path), None, ".bin")
        props = root / "RouteProperties.xml"
        if props.is_file():
            yield ("loose", str(props), None, ".xml")
        return
    archive = route.path
    try:
        with zipfile.ZipFile(archive) as zf:
            for entry in zf.namelist():
                norm = entry.replace("\\", "/")
                parts = norm.split("/")
                if norm.casefold().endswith(".bin") and any(p.casefold() in {f.casefold() for f in ROUTE_FOLDERS} for p in parts[:-1]):
                    yield ("zip", archive, norm, ".bin")
    except (OSError, zipfile.BadZipFile, RuntimeError, zlib.error, KeyError):
        return


def _scenario_sources(scenario: Scenario):
    if not scenario.is_packed:
        root = Path(scenario.path)
        for path in root.rglob("*.bin"):
            if path.is_file():
                yield ("loose", str(path), None, ".bin")
        props = root / "ScenarioProperties.xml"
        if props.is_file():
            yield ("loose", str(props), None, ".xml")
        return
    archive, prefix = scenario.path.split("|", 1)
    prefix = prefix.rstrip("/") + "/"
    try:
        with zipfile.ZipFile(archive) as zf:
            for entry in zf.namelist():
                norm = entry.replace("\\", "/")
                if norm.casefold().startswith(prefix.casefold()) and norm.casefold().endswith(".bin"):
                    yield ("zip", archive, norm, ".bin")
    except (OSError, zipfile.BadZipFile, RuntimeError, zlib.error, KeyError):
        return


def _read_source(source, serz: str | None, temp_dir: str | None, warnings: list[str]) -> str | None:
    if source[0] == "loose":
        path = source[1]
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            warnings.append(f"Could not read {path}: {exc}")
            return None
    else:
        archive, entry = source[1], source[2]
        try:
            with zipfile.ZipFile(archive) as zf:
                data = zf.read(entry)
        except (OSError, zipfile.BadZipFile, KeyError, RuntimeError, zlib.error) as exc:
            warnings.append(f"Could not read {archive}|{entry}: {exc}")
            return None
    if source[3] == ".xml":
        return decode_text(data)
    try:
        text = data.decode("utf-8-sig")
        if text.lstrip().startswith("<"):
            return text
    except UnicodeDecodeError:
        pass
    if not serz:
        warnings.append(f"SERZ conversion skipped (serz.exe not found in RailWorks root): {source[1]}")
        return None
    if not temp_dir:
        with tempfile.TemporaryDirectory(prefix="tscmm-scan-") as directory:
            return _serz_convert(data, serz, directory, warnings, source)
    return _serz_convert(data, serz, temp_dir, warnings, source)


def _serz_convert(data: bytes, serz: str, directory: str, warnings: list[str], source) -> str | None:
    input_path = Path(directory) / (uuid.uuid4().hex + ".bin")
    output_path = Path(directory) / (uuid.uuid4().hex + ".xml")
    try:
        input_path.write_bytes(data)
        proc = subprocess.run(
            [serz, str(input_path), "/xml:" + str(output_path)],
            capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Some serz builds return a non-zero exit code even after writing XML.
        # Match TscRouteScanner's behaviour: the produced file is the result.
        if not output_path.is_file():
            warnings.append(f"serz.exe failed for {source[1]}: exit {proc.returncode}")
            return None
        return decode_text(output_path.read_bytes())
    except (OSError, subprocess.TimeoutExpired) as exc:
        warnings.append(f"serz.exe failed for {source[1]}: {exc}")
        return None
    finally:
        for path in (input_path, output_path):
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass


def extract_references(xml: str, source: str) -> list[dict]:
    refs = []
    for block in ABS_RE.finditer(xml):
        provider = product = blueprint = None
        for leaf in LEAF_RE.finditer(block.group("body")):
            name = leaf.group("name").casefold()
            value = html.unescape(leaf.group("value")).strip()
            value = "".join(ch for ch in value if ch in "\t\n\r" or ord(ch) >= 32)
            if not value:
                continue
            if name == "provider":
                provider = provider or value
            elif name == "product":
                product = product or value
            elif name == "blueprintid":
                blueprint = blueprint or value
        if provider and product and blueprint:
            refs.append({"provider": provider, "product": product, "blueprint_id": blueprint, "source": source})
    return refs


def _asset_relative(provider: str, product: str, blueprint_id: str) -> str | None:
    ident = nfc(blueprint_id.replace("/", "\\").strip().lstrip("\\"))
    root, ext = ntpath.splitext(ident)
    if ext.casefold() == ".xml":
        ident = root + ".bin"
    elif not ext:
        ident += ".bin"
    try:
        return normalize_rel(f"Assets/{nfc(provider.strip())}/{nfc(product.strip())}/{ident}")
    except UnsafePath:
        return None


def _scan_sources(sources, root: str, archive_index: ArchiveIndex | None, serz: str | None,
                  temp_dir: str | None, warnings: list[str], *, source_name: str) -> dict:
    references: dict[str, dict] = {}
    files = 0
    refs_found = 0
    for source in sources:
        files += 1
        xml = _read_source(source, serz, temp_dir, warnings)
        if xml is None:
            continue
        display = source[1] if source[0] == "loose" else f"{source[1]}|{source[2]}"
        for ref in extract_references(xml, display):
            refs_found += 1
            rel = _asset_relative(ref["provider"], ref["product"], ref["blueprint_id"])
            if not rel:
                continue
            key = fold(rel)
            entry = references.get(key)
            if entry is None:
                references[key] = {
                    **ref, "asset_path": rel, "count": 1, "source": display,
                }
            else:
                entry["count"] += 1
    assets = []
    for entry in references.values():
        present = file_present(root, entry["asset_path"], archive_index) if archive_index is not None else False
        assets.append({
            "asset_path": entry["asset_path"],
            "provider": entry["provider"],
            "product": entry["product"],
            "blueprint_id": entry["blueprint_id"],
            "is_missing": not present,
            "ref_count": entry["count"],
            "referenced_by": entry["source"],
        })
    assets.sort(key=lambda a: a["asset_path"].casefold())
    return {"files": files, "refs": refs_found, "assets": assets}


def _merge_assets(results: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for result in results:
        for asset in result["assets"]:
            key = fold(asset["asset_path"])
            if key not in merged:
                merged[key] = {**asset, "referenced_by": "Multiple scenario files"}
            else:
                merged[key]["ref_count"] += asset["ref_count"]
                merged[key]["is_missing"] = merged[key]["is_missing"] or asset["is_missing"]
    return sorted(merged.values(), key=lambda a: a["asset_path"].casefold())


def _scan_record(*, kind: int, route_id: str, scenario_id: str, scope_name: str,
                 result: dict) -> dict:
    return {
        "scan_key": f"{kind}|{route_id.casefold()}|{scenario_id.casefold()}",
        "kind": kind,
        "route_id": route_id,
        "scenario_id": scenario_id,
        "scope_name": scope_name,
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "files_inspected": result["files"],
        "references_found": result["refs"],
        "assets": result["assets"],
    }


def scan_routes(store, root: str, route_ids: list[str] | None = None, *,
                include_scenarios: bool = True, progress=None) -> dict:
    """Scan the selected routes (or all when route_ids is None) and store results."""
    routes = list_routes(root)
    if route_ids is not None:
        wanted = {str(r).strip().casefold() for r in route_ids if str(r).strip()}
        routes = [r for r in routes if r.route_id.casefold() in wanted]
    if not routes:
        raise ValueError("No matching routes found under Content/Routes.")
    serz = find_serz(root)
    archive_index = ArchiveIndex(root)
    warnings: list[str] = []
    total_steps = sum(1 + (r.scenarios if include_scenarios else 0) for r in routes)
    step = 0
    total_files = total_refs = 0
    scanned_routes = 0
    scanned_scenarios = 0
    configs = []

    with tempfile.TemporaryDirectory(prefix="tscmm-scan-") as temp_dir:
        for route in routes:
            records: list[dict] = []
            if progress:
                progress(step, total_steps, f"Route: {route.name}")
            route_result = _scan_sources(
                _route_sources(route), root, archive_index, serz, temp_dir, warnings,
                source_name=f"Route: {route.name}",
            )
            records.append(_scan_record(kind=0, route_id=route.route_id, scenario_id="",
                                         scope_name=f"Route: {route.name}", result=route_result))
            total_files += route_result["files"]
            total_refs += route_result["refs"]
            scanned_routes += 1
            step += 1
            if progress:
                progress(step, total_steps, f"Scanned route: {route.name}")

            if include_scenarios:
                scenarios = list_scenarios(root, route)
                scenario_results = []
                for scenario in scenarios:
                    if progress:
                        progress(step, total_steps, f"Scenario: {route.name} / {scenario.name}")
                    result = _scan_sources(
                        _scenario_sources(scenario), root, archive_index, serz, temp_dir, warnings,
                        source_name=f"Scenario: {scenario.name}",
                    )
                    records.append(_scan_record(kind=1, route_id=route.route_id,
                                                 scenario_id=scenario.scenario_id,
                                                 scope_name=f"Scenario: {scenario.name}", result=result))
                    total_files += result["files"]
                    total_refs += result["refs"]
                    scenario_results.append(result)
                    scanned_scenarios += 1
                    step += 1
                if scenarios:
                    merged = _merge_assets(scenario_results)
                    records.append(_scan_record(kind=2, route_id=route.route_id, scenario_id="",
                                                 scope_name=f"All scenarios: {route.name}",
                                                 result={"files": sum(r["files"] for r in scenario_results),
                                                         "refs": sum(r["refs"] for r in scenario_results),
                                                         "assets": merged}))
            # Replace all scans for this route atomically only after it scanned successfully.
            store.replace_route_scans(route.route_id, records)
            configs.append(route.route_id)

    store.log("scanner.gui", f"Scanned {scanned_routes} route(s), {scanned_scenarios} scenario(s), "
                             f"{total_files} files, {total_refs} references" +
              (f", {len(warnings)} warnings" if warnings else ""),
              "warn" if warnings else "info")
    return {
        "routes": scanned_routes, "scenarios": scanned_scenarios,
        "files": total_files, "references": total_refs,
        "warnings": warnings[:100], "warning_count": len(warnings),
        "serz": bool(serz), "route_ids": configs,
    }
