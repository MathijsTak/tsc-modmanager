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
import lzma
import ntpath
import os
import re
import subprocess
import tempfile
import time
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from xml.parsers import expat

from .containers import decode_text
from .localisation import MAX_METADATA, display_name, metadata_display_name
from .naming import UnsafePath, fold, nfc, normalize_rel
from .scanner import ArchiveIndex, file_present

ROUTE_FOLDERS = ("Scenery", "Networks", "LoftTiles", "RoadTiles", "Terrain", "MixMap", "Stations")
ROUTE_DISCOVERY_WARNING = "Could not verify metadata for a route. Its saved scan records were left unchanged."
SCENARIO_DISCOVERY_WARNING = "Could not verify scenarios for a route. Its saved scan records were left unchanged."
SOURCE_WARNING = "Could not verify scan sources for a route. Its saved scan records were left unchanged."
PACKED_READ_ERRORS = (OSError, zipfile.BadZipFile, RuntimeError, zlib.error, lzma.LZMAError, EOFError, KeyError)
XML_DECLARATION = re.compile(r"^\s*<\?xml\s+[^?]*\?>")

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
    discovery_failed: bool = False


@dataclass
class Scenario:
    scenario_id: str
    name: str
    scenario_type: str
    path: str
    is_packed: bool
    metadata_found: bool = False


class _SourceFailure(Exception):
    """A required input could not be enumerated, read, or parsed."""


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


def _display_name(xml: str, *, context: str = "route") -> str:
    return metadata_display_name(xml, context=context)


def _read_metadata(path: Path) -> str:
    with path.open("rb") as source:
        return decode_text(source.read(MAX_METADATA))


def _read_packed_metadata(archive: zipfile.ZipFile, entry: str) -> str:
    with archive.open(entry) as source:
        return decode_text(source.read(MAX_METADATA))


def _scenario_type(xml: str) -> str:
    for tag in ("ScenarioClass", "ScenarioType"):
        match = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", xml, re.IGNORECASE | re.DOTALL)
        if match:
            value = display_name(match.group(1), context="scenario")
            if value:
                return value[:100]
    return "Unknown"


def _has_loose_scan_sources(route: Route) -> bool:
    """A directory alone is a placeholder; real loose inputs retain precedence."""
    if route.metadata:
        return True
    directory = Path(route.path)
    try:
        for folder in ROUTE_FOLDERS:
            if next(_loose_sources(directory / folder, optional=True), None) is not None:
                return True
        scenarios_dir = directory / "Scenarios"
        if scenarios_dir.is_dir():
            for path in scenarios_dir.iterdir():
                if path.is_dir() and ((path / "ScenarioProperties.xml").is_file()
                                      or next(_loose_sources(path), None) is not None):
                    return True
    except (OSError, _SourceFailure):
        # If loose evidence cannot be ruled out, keep the existing source choice.
        return True
    return False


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
        has_metadata = discovery_failed = False
        try:
            try:
                has_metadata = S_ISREG(properties.stat().st_mode)
            except FileNotFoundError:
                pass
            if has_metadata:
                xml = _read_metadata(properties)
        except OSError:
            discovery_failed = has_metadata = True
        scenarios = 0
        scenarios_dir = directory / "Scenarios"
        if scenarios_dir.is_dir():
            try:
                scenarios = sum(1 for p in scenarios_dir.iterdir() if p.is_dir())
            except OSError:
                scenarios = 0
        routes[directory.name.casefold()] = Route(
            route_id=directory.name, name=_display_name(xml) or display_name(directory.name) or "Unknown route",
            path=str(directory), is_packed=False, scenarios=scenarios,
            metadata=str(properties) if has_metadata else "", discovery_failed=discovery_failed,
        )
    for archive in routes_dir.rglob("*.ap"):
        route_id = archive.parent.name
        key = route_id.casefold()
        existing = routes.get(key)
        if existing and (existing.is_packed or _has_loose_scan_sources(existing)):
            continue
        props = None
        try:
            with zipfile.ZipFile(archive) as zf:
                props = next((e for e in zf.namelist()
                              if e.replace("\\", "/").rsplit("/", 1)[-1].casefold() == "routeproperties.xml"), None)
                if props is None:
                    continue
                xml = _read_packed_metadata(zf, props)
                scenario_ids = set()
                for entry in zf.namelist():
                    parts = entry.replace("\\", "/").split("/")
                    for i, part in enumerate(parts[:-1]):
                        if part.casefold() == "scenarios" and i + 1 < len(parts) - 1:
                            scenario_ids.add(parts[i + 1].casefold())
                routes[key] = Route(
                    route_id=route_id, name=_display_name(xml) or display_name(route_id) or "Unknown route",
                    path=str(archive), is_packed=True, scenarios=len(scenario_ids),
                    metadata=archive.name + "|" + props,
                )
        except PACKED_READ_ERRORS:
            # An unreadable archive in a placeholder is not proof that the
            # route is empty. A later verified archive can still replace it.
            if existing:
                existing.discovery_failed = True
            elif props is not None:
                routes[key] = Route(route_id, display_name(route_id) or "Unknown route",
                                    str(archive), False, discovery_failed=True)
    return sorted(routes.values(), key=lambda r: r.name.casefold())


def list_scenarios(root: str, route: Route) -> list[Scenario]:
    return _discover_scenarios(route) or []


def _discover_scenarios(route: Route) -> list[Scenario] | None:
    """Return the verified scan scopes, or None if enumeration failed."""
    if route.discovery_failed:
        return None
    scenarios: dict[str, Scenario] = {}
    if not route.is_packed:
        route_dir = Path(route.path)
        directory = route_dir / "Scenarios"
        try:
            scenario_dirs = list(directory.iterdir())
        except FileNotFoundError:
            # No Scenarios directory is a valid empty result only if the route
            # itself still exists after listing routes.
            try:
                return [] if S_ISDIR(route_dir.stat().st_mode) else None
            except OSError:
                return None
        except OSError:
            return None
        try:
            for scenario_dir in scenario_dirs:
                if not S_ISDIR(scenario_dir.stat().st_mode):
                    continue
                props = scenario_dir / "ScenarioProperties.xml"
                try:
                    has_metadata = S_ISREG(props.stat().st_mode)
                except FileNotFoundError:
                    # A loose scenario can legitimately lack properties.
                    has_metadata = False
                xml = _read_metadata(props) if has_metadata else ""
                scenarios[scenario_dir.name.casefold()] = Scenario(
                    scenario_dir.name, _display_name(xml, context="scenario") or display_name(scenario_dir.name) or "Unknown scenario",
                    _scenario_type(xml), str(scenario_dir), False, metadata_found=has_metadata,
                )
        except OSError:
            return None
    else:
        try:
            with zipfile.ZipFile(route.path) as zf:
                for entry in zf.namelist():
                    norm = entry.replace("\\", "/")
                    parts = norm.split("/")
                    if parts[-1].casefold() != "scenarioproperties.xml":
                        continue
                    idx = next((i for i, p in enumerate(parts) if p.casefold() == "scenarios"), None)
                    if idx is None or idx + 1 >= len(parts) - 1:
                        continue
                    scenario_id = parts[idx + 1]
                    xml = _read_packed_metadata(zf, entry)
                    scenarios[scenario_id.casefold()] = Scenario(
                        scenario_id, _display_name(xml, context="scenario") or display_name(scenario_id) or "Unknown scenario", _scenario_type(xml),
                        route.path + "|" + "/".join(parts[:idx + 2]), True,
                    )
        except PACKED_READ_ERRORS:
            return None
    return sorted(scenarios.values(), key=lambda s: s.name.casefold())


def _route_sources(route: Route):
    if not route.is_packed:
        root = Path(route.path)
        for folder in ROUTE_FOLDERS:
            yield from _loose_sources(root / folder, optional=True)
        yield from _loose_properties(root, "RouteProperties.xml", required=bool(route.metadata))
        return
    archive = route.path
    try:
        with zipfile.ZipFile(archive) as zf:
            for entry in zf.namelist():
                norm = entry.replace("\\", "/")
                parts = norm.split("/")
                if norm.casefold().endswith(".bin") and any(p.casefold() in {f.casefold() for f in ROUTE_FOLDERS} for p in parts[:-1]):
                    yield ("zip", archive, entry, ".bin")
    except PACKED_READ_ERRORS as exc:
        raise _SourceFailure(SOURCE_WARNING) from exc


def _scenario_sources(scenario: Scenario):
    if not scenario.is_packed:
        root = Path(scenario.path)
        yield from _loose_sources(root)
        yield from _loose_properties(root, "ScenarioProperties.xml", required=scenario.metadata_found)
        return
    archive, prefix = scenario.path.split("|", 1)
    prefix = prefix.rstrip("/") + "/"
    try:
        with zipfile.ZipFile(archive) as zf:
            for entry in zf.namelist():
                norm = entry.replace("\\", "/")
                if norm.casefold().startswith(prefix.casefold()) and norm.casefold().endswith(".bin"):
                    yield ("zip", archive, entry, ".bin")
    except PACKED_READ_ERRORS as exc:
        raise _SourceFailure(SOURCE_WARNING) from exc


def _loose_sources(root: Path, *, optional: bool = False):
    def onerror(exc):
        raise exc

    try:
        if optional:
            try:
                if not S_ISDIR(root.stat().st_mode):
                    return
            except FileNotFoundError:
                return
        # Path.rglob can suppress filesystem errors, which would turn an
        # unreadable directory into a falsely verified empty source scope.
        for directory, _, filenames in os.walk(root, onerror=onerror):
            for name in filenames:
                if name.casefold().endswith(".bin"):
                    path = Path(directory) / name
                    if S_ISREG(path.stat().st_mode):
                        yield ("loose", str(path), None, ".bin")
    except OSError as exc:
        raise _SourceFailure(SOURCE_WARNING) from exc


def _loose_properties(root: Path, filename: str, *, required: bool = False):
    path = root / filename
    try:
        if not S_ISDIR(root.stat().st_mode):
            raise _SourceFailure(SOURCE_WARNING)
        try:
            if S_ISREG(path.stat().st_mode):
                yield ("loose", str(path), None, ".xml")
            elif required:
                raise _SourceFailure(SOURCE_WARNING)
        except FileNotFoundError:
            if required:
                raise
    except OSError as exc:
        raise _SourceFailure(SOURCE_WARNING) from exc


def _read_source(source, serz: str | None, temp_dir: str | None, warnings: list[str]) -> str | None:
    try:
        if source[0] == "loose":
            data = Path(source[1]).read_bytes()
        else:
            archive, entry = source[1], source[2]
            with zipfile.ZipFile(archive) as zf:
                data = zf.read(entry)
    except PACKED_READ_ERRORS as exc:
        raise _SourceFailure(SOURCE_WARNING) from exc
    if source[3] == ".xml":
        # Legacy metadata naming deliberately accepts recoverable fragments.
        return decode_text(data)
    text = decode_text(data)
    if text.lstrip().startswith("<"):
        return _verify_payload_xml(text)
    if not data or not data.strip():
        raise _SourceFailure(SOURCE_WARNING)
    if not serz:
        # Unsupported by this installation, not an input that failed to read.
        name = display_name(ntpath.basename(source[2] or source[1])) or "binary input"
        warnings.append(f"SERZ conversion skipped (serz.exe not found in RailWorks root): {name}")
        return None
    if not temp_dir:
        with tempfile.TemporaryDirectory(prefix="tscmm-scan-") as directory:
            return _serz_convert(data, serz, directory)
    return _serz_convert(data, serz, temp_dir)


def _verify_payload_xml(text: str) -> str:
    # The extractor supports XML fragments with sibling elements. Validate
    # their structure without building a second tree or resolving entities.
    body = XML_DECLARATION.sub("", text, count=1)
    parser = expat.ParserCreate()
    try:
        parser.Parse("<scan>", False)
        parser.Parse(body, False)
        parser.Parse("</scan>", True)
    except expat.ExpatError as exc:
        raise _SourceFailure(SOURCE_WARNING) from exc
    if not body.lstrip().startswith("<"):
        raise _SourceFailure(SOURCE_WARNING)
    return text


def _serz_convert(data: bytes, serz: str, directory: str) -> str:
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
            raise _SourceFailure(f"serz.exe failed (exit {proc.returncode}). " + SOURCE_WARNING)
        return _verify_payload_xml(decode_text(output_path.read_bytes()))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _SourceFailure("serz.exe failed. " + SOURCE_WARNING) from exc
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
                  temp_dir: str | None, warnings: list[str]) -> dict:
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


def _scan_route_records(route, scenarios, root, archive_index, serz, temp_dir, warnings, *,
                        progress, step, total_steps):
    records: list[dict] = []
    if progress:
        progress(step, total_steps, f"Route: {route.name}")
    route_result = _scan_sources(
        _route_sources(route), root, archive_index, serz, temp_dir, warnings,
    )
    records.append(_scan_record(kind=0, route_id=route.route_id, scenario_id="",
                                 scope_name=f"Route: {route.name}", result=route_result))
    step += 1
    if progress:
        progress(step, total_steps, f"Scanned route: {route.name}")

    if scenarios:
        scenario_results = []
        for scenario in scenarios:
            if progress:
                progress(step, total_steps, f"Scenario: {route.name} / {scenario.name}")
            result = _scan_sources(
                _scenario_sources(scenario), root, archive_index, serz, temp_dir, warnings,
            )
            records.append(_scan_record(kind=1, route_id=route.route_id,
                                         scenario_id=scenario.scenario_id,
                                         scope_name=f"Scenario: {scenario.name}", result=result))
            scenario_results.append(result)
            step += 1
        merged = _merge_assets(scenario_results)
        records.append(_scan_record(kind=2, route_id=route.route_id, scenario_id="",
                                     scope_name=f"All scenarios: {route.name}",
                                     result={"files": sum(r["files"] for r in scenario_results),
                                             "refs": sum(r["refs"] for r in scenario_results),
                                             "assets": merged}))
        if progress:
            progress(step, total_steps, f"Scanned scenarios: {route.name}")
    return records, step


def scan_routes(store, root: str, route_ids: list[str] | None = None, *,
                include_scenarios: bool = True, progress=None) -> dict:
    """Replace only verified route snapshots. Total 0 means unknown."""
    routes = list_routes(root)
    if route_ids is not None:
        wanted = {str(r).strip().casefold() for r in route_ids if str(r).strip()}
        routes = [r for r in routes if r.route_id.casefold() in wanted]
    if not routes:
        raise ValueError("No matching routes found under Content/Routes.")
    warnings: list[str] = []
    work: list[tuple[Route, list[Scenario]]] = []
    for route in routes:
        if route.discovery_failed:
            warnings.append(ROUTE_DISCOVERY_WARNING)
            continue
        if include_scenarios and progress:
            progress(0, 0, f"Preparing scan: {route.name}")
        scenarios = _discover_scenarios(route) if include_scenarios else []
        if scenarios is None:
            warnings.append(SCENARIO_DISCOVERY_WARNING)
            continue
        work.append((route, scenarios))
    skipped_routes = len(routes) - len(work)
    # Use the same verified scopes for counting and scanning. Route.scenarios
    # is a discovery hint and can include packed directories without metadata.
    total_steps = 0 if skipped_routes else sum(1 + len(scenarios) for _, scenarios in work)
    serz = find_serz(root)
    archive_index = ArchiveIndex(root)
    step = 0
    total_files = total_refs = 0
    scanned_scenarios = 0
    saved_route_ids = []

    with tempfile.TemporaryDirectory(prefix="tscmm-scan-") as temp_dir:
        for route, scenarios in work:
            route_warnings: list[str] = []
            try:
                records, next_step = _scan_route_records(
                    route, scenarios, root, archive_index, serz, temp_dir, route_warnings,
                    progress=progress, step=step, total_steps=total_steps,
                )
            except _SourceFailure as exc:
                # Keep the entire last saved snapshot, not just its failed scope.
                warnings.append(str(exc))
                skipped_routes += 1
                total_steps = 0
                if progress:
                    progress(step, total_steps, "Skipped an unverifiable route")
                continue
            warnings.extend(route_warnings)
            step = next_step
            store.replace_route_scans(route.route_id, records)
            saved_route_ids.append(route.route_id)
            scanned_scenarios += len(scenarios)
            total_files += sum(record["files_inspected"] for record in records if record["kind"] != 2)
            total_refs += sum(record["references_found"] for record in records if record["kind"] != 2)

    saved_routes = len(saved_route_ids)
    store.log("scanner.gui", f"Saved {saved_routes} route(s), {scanned_scenarios} scenario(s), "
                             f"{total_files} files, {total_refs} references" +
              (f", {skipped_routes} route(s) skipped" if skipped_routes else "") +
              (f", {len(warnings)} warnings" if warnings else ""),
              "warn" if warnings else "info")
    return {
        "partial": bool(skipped_routes), "saved_routes": saved_routes, "skipped_routes": skipped_routes,
        "routes": saved_routes, "scenarios": scanned_scenarios,
        "files": total_files, "references": total_refs,
        "warnings": warnings[:100], "warning_count": len(warnings),
        "serz": bool(serz), "route_ids": saved_route_ids,
    }
