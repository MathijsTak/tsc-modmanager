"""Mod installation, update, verification and uninstall engine.

The installer works on a *plan* produced by `analyze()`: every file is mapped
to a path relative to the RailWorks root, shown to the user, and only then
committed. Nothing is written into the game folder before commit.

Safety properties:
  * staging extraction never escapes its temp directory
  * any file replaced is backed up first and restored on uninstall
  * original base-game files are never deleted by uninstall
  * locked files (NAS sync / antivirus) are retried with a delay, exactly like
    the original installer.py, and reported as LOCKED if they still fail
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from . import config
from .containers import (
    CONTAINER_EXTS,
    DOC_EXTS,
    TEXT_DOC_EXTS,
    ArchivePreviewError,
    Entry,
    collect_docs,
    detect_strip_prefix,
    extract_exe_with_7z,
    extract_rar_to,
    extract_zip_to,
    folder_entries,
    has_payload_tree,
    find_nested_containers,
    license_hints,
    pick_readme,
    remove_staging_tree,
    suggest_metadata,
    sniff,
    strip_prefix,
)
from .naming import UnsafePath, fold, fs_path, nfc, normalize_rel, sanitize_component, safe_join, is_link
from .scanner import ArchiveIndex, build_overview

MARKERS = {"assets", "content", "manuals", "packageinfo"}
DOC_EXCLUDE_EXTS = TEXT_DOC_EXTS | {".doc", ".docx", ".pdf"}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(fs_path(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _staging_token_dir(token: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid install plan token.")
    return config.staging_dir() / token


def _source_kind(source: str) -> str:
    kind = sniff(source)
    suffix = Path(source).suffix.casefold()
    if suffix == ".rar" and kind not in {"dir", "missing"}:
        # A damaged or unsupported RAR should still receive RAR diagnostics.
        return "rar"
    if kind == "unknown":
        if suffix in CONTAINER_EXTS:
            return "unknown-container"
    return kind


def analyze(store, source: str, *, overrides: dict | None = None) -> dict:
    """Inspect a package and return an install plan (stored on disk)."""
    source_path = Path(source).expanduser()
    if is_link(source_path):
        raise ValueError("Choose a direct package or directory, not a link.")
    source = str(source_path.resolve())
    if not Path(source).exists():
        raise FileNotFoundError(f"Source not found: {source}")

    token = uuid.uuid4().hex
    token_dir = _staging_token_dir(token)
    token_dir.mkdir(mode=0o700)
    try:
        return _build_preview(store, source, token, token_dir, overrides or {})
    except BaseException:
        remove_staging_tree(token_dir)
        raise


def _build_preview(store, source: str, token: str, token_dir: Path, overrides: dict) -> dict:
    original_source = source
    outer_entries = []
    extract_dir = token_dir / "root"
    warnings: list[str] = []

    kind = _source_kind(source)
    source_sha = ""
    package_key = str(overrides.get("password") or "") or None

    if kind == "dir":
        entries = folder_entries(Path(source))
        effective_kind = "folder"
    elif kind == "rar":
        result = extract_rar_to(Path(source), extract_dir, config.find_sevenzip(store, for_rar=True), password=package_key)
        if result.error_reason is not None:
            raise ArchivePreviewError(result.error_reason)
        entries, source_sha, effective_kind = result.entries, result.archive_sha256, "rar"
    else:
        source_sha = sha256_file(source)
        if kind == "zip":
            result = extract_zip_to(Path(source), extract_dir, encoding=overrides.get("zip_encoding") or None, password=package_key)
            entries = result.entries
            warnings.extend(result.warnings)
            effective_kind = Path(source).suffix.casefold().lstrip(".") or "zip"
            if result.error:
                raise ValueError(result.error)
        elif kind == "exe" and Path(source).suffix.casefold() == ".exe":
            entries = []
            effective_kind = "exe"
            sevenzip = config.find_sevenzip(store)
            if sevenzip:
                result = extract_exe_with_7z(Path(source), extract_dir, sevenzip, password=package_key)
                warnings.extend(result.warnings)
                if result.error:
                    if "password" in result.error.casefold() or "encrypted" in result.error.casefold():
                        raise ValueError(result.error)
                    warnings.append(result.error)
                elif result.entries and has_payload_tree(result.entries):
                    entries = result.entries
                    effective_kind = "exe-unpacked"
                    warnings.append(
                        "Installer payload was read with 7-Zip and will be installed as files; the vendor installer will NOT run. "
                        "Registry entries, license/serial steps and installer dependencies are skipped."
                    )
                    if package_key:
                        warnings.append("The supplied key/password was used only to read this package; it is not stored.")
                else:
                    entries = []
            else:
                warnings.append("7-Zip is not configured, so the EXE can only be launched in run-and-capture mode. Set 7-Zip in Settings to scan the installer contents.")
        else:
            raise ValueError("Format not verified. Extract it using the vendor’s instructions, then choose the extracted folder. For a native RWP, use RailWorks Utilities if direct preview fails.")

    nested_depth = 0
    while not has_payload_tree(entries) and nested_depth < 3:
        nested = find_nested_containers(entries)
        if not nested:
            break
        if len(nested) != 1:
            warnings.append("Multiple nested packages: extract them separately and choose one at a time.")
            entries = []
            break
        child = nested[0]
        outer_entries.extend(e for e in entries if Path(e.rel).suffix.casefold() in DOC_EXTS)
        nested_depth += 1
        nested_dir = token_dir / f"nested{nested_depth}"
        child_kind = _source_kind(child.src)
        if child_kind == "zip":
            result = extract_zip_to(Path(child.src), nested_dir, encoding=overrides.get("zip_encoding") or None, password=package_key)
            if result.error:
                raise ValueError(result.error)
            entries = result.entries
            effective_kind = Path(child.rel).suffix.casefold().lstrip(".")
        elif child_kind == "rar":
            result = extract_rar_to(Path(child.src), nested_dir, config.find_sevenzip(store, for_rar=True), password=package_key)
            if result.error_reason is not None:
                raise ArchivePreviewError(result.error_reason)
            entries, effective_kind = result.entries, "rar"
        elif child_kind == "exe" and Path(child.rel).suffix.casefold() == ".exe":
            sevenzip = config.find_sevenzip(store)
            if sevenzip:
                result = extract_exe_with_7z(Path(child.src), nested_dir, sevenzip, password=package_key)
                if result.error:
                    if "password" in result.error.casefold() or "encrypted" in result.error.casefold():
                        raise ValueError(result.error)
                    warnings.append(result.error)
                if result.entries and has_payload_tree(result.entries):
                    entries = result.entries
                    effective_kind = "exe-unpacked"
                    warnings.append("Nested installer payload was read with the supplied key/password. The key is not stored.")
                    continue
            source = child.src
            effective_kind, entries = "exe", []
            break
        else:
            raise ValueError("Nested package format not verified; extract it separately using the vendor instructions.")

    needs_run = effective_kind == "exe" and not entries
    if needs_run:
        if not Path(source).is_file() or Path(source).suffix.casefold() != ".exe":
            raise ValueError("Could not locate the executable to run.")
        entries = []

    # Docs & readme
    docs = collect_docs(entries)
    outer_docs = collect_docs(outer_entries)
    readme = pick_readme(docs + outer_docs)
    readme_text = readme["text"] if readme else ""
    license_snippets = license_hints(readme_text)
    for doc in docs:
        if not readme_text and doc.get("text") and license_hints(doc["text"]):
            license_snippets = license_hints(doc["text"])
            break

    requested_prefix = overrides.get("strip_prefix")
    prefix = (normalize_rel(requested_prefix.rstrip("/\\")) + "/" if requested_prefix else detect_strip_prefix(entries)) if entries else ""
    meta = suggest_metadata(source, entries, prefix) if entries else {
        "name": Path(source).stem or "mod", "version": "", "provider": "", "product": "", "category": "freeware",
    }
    if overrides.get("name"):
        meta["name"] = overrides["name"]
    if overrides.get("version") is not None and overrides.get("version") != "":
        meta["version"] = overrides["version"]
    if overrides.get("provider"):
        meta["provider"] = overrides["provider"]
    if overrides.get("product"):
        meta["product"] = overrides["product"]

    fallback_provider = sanitize_component(meta.get("provider") or "Imported")
    fallback_product = sanitize_component(meta.get("product") or meta.get("name") or "Mod")
    auto_asset_root = ""
    if entries:
        stripped_sample = []
        for e in entries[:50]:
            s = strip_prefix(e.rel, prefix)
            if s:
                stripped_sample.append(s)
        if not any(s.split("/")[0].casefold() in MARKERS for s in stripped_sample):
            auto_asset_root = f"Assets/{fallback_provider}/{fallback_product}"

    asset_root = overrides.get("asset_root") or ""
    if auto_asset_root and not asset_root:
        warnings.append("No unambiguous RailWorks layout. Set an explicit target folder after reading the instructions, then preview again.")
    if asset_root and normalize_rel(asset_root.rstrip("/\\")).split("/")[0].casefold() not in MARKERS:
        raise ValueError("Explicit destinations must start with Assets, Content, Manuals or PackageInfo.")
    target_map, map_warnings = map_files(entries, prefix, asset_root, docs)
    warnings.extend(map_warnings)

    root = store.get_setting("railworks_root", "")
    root_ok = bool(root) and Path(root).is_dir()
    if not root_ok:
        warnings.append(f"RailWorks folder not found: {root or '(not set)'} — set it in Settings.")

    owners = _owner_map(store)
    files_public = []
    for item in target_map["files"]:
        conflict = {"exists": False, "owner": None, "owner_mod_id": None, "same_size": False}
        if root_ok:
            try:
                target_path = safe_join(root, item["target"])
                if target_path.is_file():
                    conflict["exists"] = True
                    conflict["same_size"] = target_path.stat().st_size == item["size"]
                    owner = owners.get(fold(item["target"]))
                    if owner:
                        conflict["owner"] = owner["mod_name"]
                        conflict["owner_mod_id"] = owner["mod_id"]
            except (OSError, UnsafePath) as exc:
                conflict["blocked"] = str(exc)
        files_public.append({
            "source": item["source"],
            "target": item["target"],
            "size": item["size"],
            "conflict": conflict,
        })

    case_map: dict[str, str] = {}
    duplicates: list[str] = []
    for f in files_public:
        key = fold(f["target"])
        if key in case_map and case_map[key] != f["target"]:
            duplicates.append(f"{case_map[key]} / {f['target']}")
        case_map[key] = f["target"]
    if duplicates:
        warnings.append("Targets differ only by case (Windows collision): " + "; ".join(duplicates[:10]))

    update_info = None
    if overrides.get("update_mod_id"):
        target_mod = store.get_mod(int(overrides["update_mod_id"]))
        if target_mod and target_mod["status"] not in ("removed", "uninstalled"):
            target_set = {fold(f["target"]) for f in files_public}
            withdraw = [
                f["rel_path"] for f in store.mod_files(target_mod["id"])
                if f["state"] in ("installed", "preexisting") and fold(f["rel_path"]) not in target_set
            ]
            update_info = {
                "mod_id": target_mod["id"],
                "name": target_mod["name"],
                "installed_version": target_mod.get("version", ""),
                "new_version": meta.get("version", ""),
                "withdraw": withdraw,
            }

    created = time.strftime("%Y-%m-%dT%H:%M:%S")
    plan = {
        "token": token,
        "created_at": created,
        "source": original_source,
        "exe_path": source if needs_run else "",
        "exe_sha256": sha256_file(source) if needs_run else "",
        "railworks_root": str(Path(root).resolve()) if root_ok else "",
        "source_type": effective_kind,
        "source_sha256": source_sha,
        "nested_depth": nested_depth,
        "needs_run": needs_run,
        "entries": [{"rel": e.rel, "src": e.src, "size": e.size, "sha256": sha256_file(e.src)} for e in entries],
        "docs": [{"path": d["path"], "name": d["name"], "score": d["score"], "binary": d.get("binary", False)}
                 for d in docs + outer_docs],
        "readme": readme_text,
        "readme_name": readme["name"] if readme else "",
        "license_required": bool(license_snippets),
        "license_snippets": license_snippets,
        "strip_prefix": prefix,
        "auto_asset_root": auto_asset_root,
        "asset_root": asset_root or "",
        "detected": meta,
        "files": files_public,
        "excluded": target_map["excluded"],
        "warnings": warnings,
        "update": update_info,
        "total_size": sum(f["size"] for f in files_public),
        "file_count": len(files_public),
    }
    (token_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return plan


def load_plan(token: str) -> dict:
    path = _staging_token_dir(token) / "plan.json"
    if not path.is_file():
        raise FileNotFoundError("Install plan expired or not found; analyse the package again.")
    return json.loads(path.read_text(encoding="utf-8"))


def discard_plan(token: str) -> None:
    remove_staging_tree(_staging_token_dir(token))


def _owner_map(store) -> dict[str, dict]:
    owners: dict[str, dict] = {}
    for row in store.all_active_mod_files():
        key = fold(row["rel_path"])
        existing = owners.get(key)
        if existing is None or (existing["state"] != "installed" and row["state"] == "installed"):
            owners[key] = row
    return owners


def map_files(entries: list[Entry], prefix: str, asset_root: str, docs: list[dict]) -> tuple[dict, list[str]]:
    """Map extracted entries to RailWorks-relative targets."""
    warnings: list[str] = []
    doc_paths = set()
    for doc in docs:
        stripped = strip_prefix(doc["path"], prefix) if prefix else doc["path"]
        if stripped is not None:
            doc_paths.add(stripped)
    files = []
    excluded = []
    for entry in entries:
        stripped = strip_prefix(entry.rel, prefix) if prefix else entry.rel
        if stripped is None:
            excluded.append({"source": entry.rel, "reason": "outside strip prefix"})
            continue
        if stripped in doc_paths and stripped.count("/") == 0:
            excluded.append({"source": entry.rel, "reason": "readme / documentation (kept in mod notes)"})
            continue
        parts = stripped.split("/")
        if parts[0].casefold() in MARKERS:
            target = stripped
        else:
            if not asset_root:
                excluded.append({"source": entry.rel, "reason": "no target folder rule"})
                continue
            target = asset_root.rstrip("/") + "/" + stripped
        try:
            target = normalize_rel(target)
        except UnsafePath as exc:
            excluded.append({"source": entry.rel, "reason": f"unsafe target: {exc}"})
            continue
        files.append({"source": entry.rel, "src": entry.src, "target": target, "size": entry.size})
    files.sort(key=lambda f: f["target"].casefold())
    return {"files": files, "excluded": excluded}, warnings


def _copy_with_retry(src: str, dst: Path, max_retries: int, retry_delay: int,
                     sleep_func=time.sleep) -> tuple[bool, str, int]:
    tmp = dst.parent / f".tscmm-{uuid.uuid4().hex}.tmp"
    attempt = 0
    while True:
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fs_path(src), fs_path(tmp))
            os.replace(fs_path(tmp), fs_path(dst))
            return True, "COPIED", attempt
        except (PermissionError, OSError) as exc:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            retryable = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (32, 33) or exc.errno in (errno.EAGAIN, errno.EBUSY)
            if not retryable or attempt >= max_retries:
                status = f"LOCKED ({exc.__class__.__name__})" if retryable else f"ERROR ({exc})"
                return False, status, attempt
            attempt += 1
            sleep_func(max(0, retry_delay))


def _backup_destination(mod_id: int, rel: str) -> Path:
    base = config.backups_dir() / str(mod_id)
    return base / rel.replace("/", os.sep)


def commit(store, token: str, overrides: dict | None = None) -> dict:
    """Execute a plan: copy files with retries, back up replaced files, record everything."""
    overrides = overrides or {}
    plan = load_plan(token)
    root = store.get_setting("railworks_root", "")
    if not root or not (Path(root) / "Assets").is_dir():
        raise ValueError(f"RailWorks folder does not exist: {root or '(not set)'}")
    root_path = Path(root).resolve()
    if plan["railworks_root"] != str(root_path):
        raise ValueError("RailWorks folder changed since preview. Preview again.")
    if any(f["conflict"].get("blocked") for f in plan["files"]):
        raise ValueError("Preview contains a blocked destination.")
    if any(overrides.get(k, plan.get(k)) != plan.get(k) for k in ("asset_root", "strip_prefix")):
        raise ValueError("A different destination requires a new preview.")

    if plan.get("needs_run"):
        if os.name != "nt" or overrides.get("run_confirmed") is not True:
            raise ValueError("EXE installers require Windows and explicit confirmation.")
        if overrides.get("update_mod_id"):
            raise ValueError("Run vendor updates outside the manager; EXE updates cannot be safely reconciled here.")
        return _commit_run_capture(store, plan, overrides)

    provider = sanitize_component(overrides.get("provider") or plan["detected"].get("provider") or "")
    product = sanitize_component(overrides.get("product") or plan["detected"].get("product") or "")
    meta = dict(plan["detected"])
    meta.update({
        "name": overrides.get("name") or meta.get("name") or "mod",
        "version": overrides.get("version") if overrides.get("version") is not None else meta.get("version", ""),
        "provider": provider,
        "product": product,
        "category": overrides.get("category") or "freeware",
    })
    prefix = overrides.get("strip_prefix") if overrides.get("strip_prefix") is not None else plan["strip_prefix"]
    asset_root = overrides.get("asset_root")
    if asset_root is None:
        asset_root = plan.get("asset_root") or ""
    docs = [{"path": d["path"]} for d in plan.get("docs", [])]
    entries = [Entry(rel=e["rel"], src=e["src"], size=e["size"]) for e in plan["entries"]]
    mapped, map_warnings = map_files(entries, prefix or "", asset_root or "", docs)
    if len({fold(f["target"]) for f in mapped["files"]}) != len(mapped["files"]):
        raise ValueError("Preview contains duplicate destination paths.")
    for item in mapped["files"]:
        safe_join(root_path, item["target"])
    source_digests = {e["src"]: e["sha256"] for e in plan["entries"]}
    if not mapped["files"]:
        raise ValueError("The plan contains no files to install.")

    overwrite = overrides.get("overwrite")
    if overwrite is None:
        overwrite = store.get_setting("overwrite_on_install", "0") == "1"
    overwrite = bool(overwrite)

    update_mod_id = overrides.get("update_mod_id")
    existing_mod = store.get_mod(int(update_mod_id)) if update_mod_id else None
    if not update_mod_id and plan.get("source_sha256"):
        for candidate in store.list_mods():
            if candidate["source_sha256"] != plan["source_sha256"] or candidate["source_type"]!=plan["source_type"]:
                continue
            targets = {fold(f["target"]) for f in mapped["files"]}
            tracked = {fold(f["rel_path"]) for f in store.mod_files(candidate["id"])}
            if tracked and tracked <= targets:
                existing_mod = candidate
                break
    if update_mod_id and (existing_mod is None or existing_mod["status"] in ("removed", "uninstalled")):
        raise ValueError("Mod to update no longer exists")

    if existing_mod is None:
        mod_id = store.create_mod(
            uid=uuid.uuid4().hex,
            name=meta["name"],
            provider=provider,
            product=product,
            version=meta.get("version", ""),
            category=meta["category"],
            source_path=plan["source"],
            source_type=plan["source_type"],
            source_sha256=plan.get("source_sha256", ""),
            status="installing",
            readme=plan.get("readme", ""),
            readme_name=plan.get("readme_name", ""),
            notes=overrides.get("notes", ""),
            license_required=1 if overrides.get("license_required", plan.get("license_required")) else 0,
            key_id=overrides.get("key_id") or None,
            install_log="",
        )
    else:
        # Do not advance version/source metadata until every replacement succeeds.
        # A zero-write or mixed failure keeps the old identity and update retryable.
        mod_id = int(existing_mod["id"])

    owners = _owner_map(store)
    shared = {}
    for row in store.all_active_mod_files():
        shared.setdefault(fold(row["rel_path"]), set()).add(row["mod_id"])
    max_retries = min(50, max(0, store.int_setting("max_retries")))
    retry_delay = min(600, max(0, store.int_setting("retry_delay")))
    trash_on = store.get_setting("trash_on_uninstall", "1") == "1"

    log_lines: list[str] = []
    result_files: list[dict] = []
    failures: list[dict] = []
    existing_file_rows = {fold(f["rel_path"]): f for f in store.mod_files(mod_id)}
    copied_count = skipped_count = 0
    total_installed_size = 0
    installed_targets: set[str] = set()
    new_targets_fold: set[str] = set()

    backup_rows = {fold(b["rel_path"]): b for b in store.backups(mod_id)}
    for item in mapped["files"]:
        target = item["target"]
        new_targets_fold.add(fold(target))
        src = item["src"]
        dst = safe_join(root_path, target)
        owner = owners.get(fold(target))
        current_row = existing_file_rows.get(fold(target))
        if current_row:
            target = current_row["rel_path"]
            dst = safe_join(root_path, target)
        new_backup = None

        try:
            src_sha = sha256_file(src)
            if is_link(Path(src)) or src_sha != source_digests[src]:
                raise OSError("Source changed after preview")
        except OSError as exc:
            failures.append({"target": target, "status": f"ERROR reading source ({exc})"})
            log_lines.append(f"[FAILED] {target}: cannot read source ({exc})")
            continue

        if dst.is_file():
            try:
                dst_sha = sha256_file(dst)
                dst_size = dst.stat().st_size
            except OSError as exc:
                failures.append({"target": target, "status": f"LOCKED ({exc.__class__.__name__})"})
                log_lines.append(f"[FAILED] {target}: {exc}")
                continue

            if dst_sha == src_sha:
                state = "installed" if owner and owner["mod_id"] == mod_id and owner["state"] == "installed" else "preexisting"
                store.add_mod_file(mod_id, target, src_sha, dst_size, state)
                installed_targets.add(fold(target))
                total_installed_size += dst_size
                skipped_count += 1
                if owner is not None and owner["mod_id"] != mod_id:
                    log_lines.append(f"[SHARED] {target}: identical file already provided by {owner['mod_name']}")
                else:
                    log_lines.append(f"[EXISTS] {target}")
                result_files.append({"target": target, "status": "EXISTS"})
                continue

            same_owner = owner is not None and owner["mod_id"] == mod_id
            if same_owner and dst_sha != owner["sha256"]:
                failures.append({"target": target, "status": "Modified since install; kept"})
                log_lines.append(f"[KEPT USER CHANGE] {target}")
                continue
            if (shared.get(fold(target), set()) - {mod_id}) or (not overwrite and not same_owner):
                skipped_count += 1
                reason = f"owned by {owner['mod_name']}" if owner else "existing file"
                log_lines.append(f"[SKIPPED] {target}: {reason}")
                result_files.append({"target": target, "status": "SKIPPED_EXISTING"})
                failures.append({"target": target, "status": "Skipped conflicting existing file"})
                continue

            # Back up the file being replaced (only the first time for this mod/path).
            # Owned adopted files came from the user's existing install and have no
            # package source to recover from, so always back them up on update.
            adopted_owned = bool(same_owner and owner and existing_mod and existing_mod.get("source_type") == "folder-manual")
            if fold(target) not in backup_rows and (adopted_owned or not (same_owner and owner["state"] == "installed")):
                backup_path = _backup_destination(mod_id, target)
                try:
                    backup_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, fs_path(backup_path))
                    store.add_backup(
                        mod_id, target, backup_path.relative_to(config.data_dir()).as_posix(),
                        dst_sha, dst_size,
                        previous_mod_id=owner["mod_id"] if owner and owner["mod_id"] != mod_id else None,
                    )
                    new_backup = backup_path
                    log_lines.append(f"[BACKUP] {target} ({'from ' + owner['mod_name'] if owner else 'base/unmanaged file'})")
                except OSError as exc:
                    failures.append({"target": target, "status": f"BACKUP FAILED ({exc})"})
                    log_lines.append(f"[FAILED] {target}: could not back up ({exc})")
                    continue

        ok, status, attempts = _copy_with_retry(src, dst, max_retries, retry_delay)
        if not ok:
            if new_backup is not None:
                store.delete_backup(mod_id, target)
                try:
                    new_backup.unlink()
                except OSError:
                    pass
            failures.append({"target": target, "status": status})
            log_lines.append(f"[FAILED] {target}: {status} after {attempts} retries")
            result_files.append({"target": target, "status": status})
            continue
        try:
            size = dst.stat().st_size
        except OSError:
            size = item["size"]
        store.add_mod_file(mod_id, target, src_sha, size, "installed")
        installed_targets.add(fold(target))
        total_installed_size += size
        copied_count += 1
        log_lines.append(f"[COPIED] {target}" + (f" (after {attempts} retries)" if attempts else ""))
        result_files.append({"target": target, "status": "COPIED"})

    # Update semantics: remove files that belonged to the old version but are gone now.
    removed_old = 0
    removed_old_stopped = False
    if existing_mod is not None and not failures:
        for old in store.mod_files(mod_id):
            if old["state"] not in ("installed", "preexisting"):
                continue
            if fold(old["rel_path"]) in new_targets_fold:
                continue
            try:
                removed, restored = _withdraw_file(store, mod_id, root_path, old, trash_on, max_retries, retry_delay)
            except (OSError, UnsafePath) as exc:
                failures.append({"target": old["rel_path"], "status": str(exc)})
                removed_old_stopped = True
                log_lines.append(f"[KEPT OLD] {old['rel_path']}: {exc}")
                continue
            removed_old += int(removed)
            store.remove_mod_file(mod_id, old["rel_path"])
            log_lines.append(f"[WITHDRAWN OLD] {old['rel_path']}")

    final_files = store.mod_files(mod_id)
    if existing_mod is not None and (failures or removed_old_stopped):
        store.update_mod(
            mod_id,
            status="partial",
            size_bytes=sum(f["size"] for f in final_files),
            file_count=len(final_files),
            install_log="\n".join(log_lines)[-8000:],
        )
    elif existing_mod is not None:
        store.update_mod(
            mod_id,
            name=meta["name"], provider=provider, product=product,
            version=meta.get("version", existing_mod.get("version", "")),
            category=meta["category"], source_path=plan["source"],
            source_type=plan["source_type"], source_sha256=plan.get("source_sha256", ""),
            readme=plan.get("readme", existing_mod.get("readme", "")),
            readme_name=plan.get("readme_name", existing_mod.get("readme_name", "")),
            notes=overrides.get("notes", existing_mod.get("notes", "")),
            license_required=1 if overrides.get("license_required", plan.get("license_required")) else 0,
            key_id=overrides.get("key_id", existing_mod.get("key_id")),
            status="installed",
            size_bytes=sum(f["size"] for f in final_files),
            file_count=len(final_files),
            install_log="\n".join(log_lines)[-8000:],
        )
    else:
        store.update_mod(
            mod_id,
            status="partial" if failures else "installed",
            size_bytes=sum(f["size"] for f in final_files),
            file_count=len(final_files),
            install_log="\n".join(log_lines)[-8000:],
        )
    if existing_mod and not failures:
        store.clear_update(mod_id)
    ArchiveIndex.invalidate(root)
    store.log(
        "install" + ("-update" if existing_mod else ""),
        f"{meta['name']} v{meta.get('version','')}: {copied_count} copied, {skipped_count} skipped, "
        f"{len(failures)} failed" + (f", {removed_old} old files removed" if removed_old else ""),
        "warn" if failures else "info",
    )
    discard_plan(token)
    return {
        "mod_id": mod_id,
        "name": meta["name"],
        "status": "partial" if failures else "installed",
        "copied": copied_count,
        "skipped": skipped_count,
        "removed_old": removed_old,
        "failed": failures,
        "files": result_files,
        "log": "\n".join(log_lines),
        "warnings": plan.get("warnings", []) + map_warnings,
    }


def _remove_or_trash(root_path: Path, rel: str, trash_on: bool, mod_id: int) -> None:
    dst = safe_join(root_path, rel)
    if trash_on:
        destination = safe_join(config.trash_dir(), f"{mod_id}/{uuid.uuid4().hex}/{rel}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(fs_path(dst), fs_path(destination))
    else:
        dst.unlink()


def _withdraw_file(store, mod_id, root_path, row, trash_on, max_retries, retry_delay, force=False):
    rel = row["rel_path"]
    dst = safe_join(root_path, rel)
    backup = next((b for b in store.backups(mod_id) if fold(b["rel_path"]) == fold(rel)), None)
    if row["state"] != "installed" and not backup:
        return False, False
    if dst.exists() and not dst.is_file():
        raise OSError("Destination is not a regular file; kept")
    present = dst.is_file()
    if present:
        current = sha256_file(dst)
        if current != row["sha256"] and not force:
            raise OSError("Modified since install; kept")
        if any(f["mod_id"] != mod_id and fold(f["rel_path"]) == fold(rel)
               for f in store.all_active_mod_files()):
            raise OSError("Shared with another tracked mod; remove its reference first")
    if backup:
        old = safe_join(config.data_dir(), backup["backup_rel"])
        if not old.is_file() or sha256_file(old) != backup["sha256"]:
            raise OSError("Backup missing or damaged; destination kept")
        # Replace atomically: never delete the current file before a restore attempt.
        ok, status, _ = _copy_with_retry(str(old), dst, max_retries, retry_delay)
        if not ok:
            raise OSError(f"Restore failed: {status}")
        store.delete_backup(mod_id, backup["rel_path"])
        try:
            old.unlink()
        except OSError:
            pass
        return present, True
    if present:
        _remove_or_trash(root_path, rel, trash_on, mod_id)
    return present, False


def verify_mod(store, mod_id: int) -> dict:
    root = store.get_setting("railworks_root", "")
    if not root or not (Path(root) / "Assets").is_dir():
        raise ValueError("Select an available RailWorks folder before verifying files.")
    root_path = Path(root)
    results = []
    for row in store.mod_files(mod_id):
        if row["state"] not in ("installed", "preexisting", "captured_changed"):
            continue
        try:
            dst = safe_join(root_path, row["rel_path"])
        except (OSError, UnsafePath):
            results.append({"rel_path": row["rel_path"], "status": "unreadable", "state": row["state"]})
            continue
        if not dst.is_file():
            status = "missing"
        else:
            try:
                actual = sha256_file(dst)
                status = "ok" if actual == row["sha256"] else "modified"
            except OSError:
                status = "unreadable"
        results.append({"rel_path": row["rel_path"], "status": status, "state": row["state"]})
    return {
        "mod_id": mod_id,
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "missing": sum(1 for r in results if r["status"] == "missing"),
        "modified": sum(1 for r in results if r["status"] == "modified"),
        "files": results,
    }


def uninstall(store, mod_id: int, *, force: bool = False) -> dict:
    mod = store.get_mod(mod_id)
    if mod is None or mod["status"] in ("removed", "uninstalled"):
        raise ValueError("Mod is not installed")
    root = store.get_setting("railworks_root", "")
    if not root or not (Path(root) / "Assets").is_dir():
        raise ValueError(f"RailWorks folder does not exist: {root or '(not set)'}")
    root_path = Path(root)
    trash_on = store.get_setting("trash_on_uninstall", "1") == "1"
    max_retries = min(50, max(0, store.int_setting("max_retries")))
    retry_delay = min(600, max(0, store.int_setting("retry_delay")))

    removed_count = 0
    restored_count = 0
    skipped: list[dict] = []
    errors: list[dict] = []
    log_lines: list[str] = []

    for row in store.mod_files(mod_id):
        rel = row["rel_path"]
        if row["state"] == "overwritten":
            # Another installed mod owns this path now; leave both file and backup.
            continue
        if row["state"] == "preexisting":
            log_lines.append(f"[KEPT] {rel}: pre-existing identical file")
            store.set_mod_file_state(mod_id, rel, "removed")
            continue
        if row["state"] == "captured_changed":
            skipped.append({"path": rel, "reason": "Pre-existing file changed by vendor installer; restore through vendor tools"})
            continue
        if row["state"] != "installed":
            continue
        try:
            removed, restored = _withdraw_file(store, mod_id, root_path, row, trash_on, max_retries, retry_delay, force)
        except (OSError, UnsafePath) as exc:
            errors.append({"path": rel, "status": str(exc)})
            continue
        removed_count += int(removed)
        restored_count += int(restored)
        log_lines.append(f"[{'RESTORED' if restored else 'REMOVED' if removed else 'ALREADY GONE'}] {rel}")
        store.set_mod_file_state(mod_id, rel, "removed")

    store.update_mod(mod_id, status="partial" if errors or skipped else "removed", install_log="\n".join(log_lines)[-8000:])
    ArchiveIndex.invalidate(root)
    store.log(
        "uninstall",
        f"{mod['name']}: {removed_count} removed, {restored_count} restored, "
        f"{len(skipped)} skipped, {len(errors)} errors",
        "warn" if skipped or errors else "info",
    )
    return {
        "mod_id": mod_id,
        "removed": removed_count,
        "restored": restored_count,
        "skipped": skipped,
        "errors": errors,
        "log": "\n".join(log_lines),
    }


# ---------------------------------------------------------------------------
# EXE run-and-capture mode


def _snapshot_tree(root: Path, subdirs: list[str]) -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    for sub in subdirs:
        base = root / sub
        if is_link(base) or not base.is_dir():
            continue
        for dirpath, dirs, filenames in os.walk(base):
            dirs[:] = [d for d in dirs if not is_link(Path(dirpath) / d)]
            for filename in filenames:
                full = Path(dirpath) / filename
                try:
                    if is_link(full) or not full.is_file():
                        continue
                    stat = full.stat()
                    rel = full.relative_to(root).as_posix()
                    snap[fold(rel)] = (stat.st_size, stat.st_mtime_ns)
                except OSError:
                    continue
    return snap


def _commit_run_capture(store, plan: dict, overrides: dict) -> dict:
    """Launch the vendor installer, then record whatever it added/changed.

    The user interacts with the installer window. We diff the game folder
    before and after so the mod stays uninstallable and its dependencies known.
    No pre-copy backups exist for files the vendor installer overwrites.
    """
    exe_path = plan["exe_path"]
    if not Path(exe_path).is_file() or is_link(Path(exe_path)) or sha256_file(exe_path) != plan["exe_sha256"]:
        raise ValueError(f"Installer executable not found: {exe_path}")
    root = store.get_setting("railworks_root", "")
    if not root or not (Path(root) / "Assets").is_dir():
        raise ValueError(f"RailWorks folder does not exist: {root or '(not set)'}")
    root_path = Path(root)
    subdirs = ["Assets", "Content", "Manuals", "PackageInfo"]
    before = _snapshot_tree(root_path, subdirs)

    command = [exe_path]
    timeout = max(60, store.int_setting("exe_timeout"))
    store.log("exe.run", f"Launching {exe_path} {' '.join(command[1:])}".strip())
    try:
        proc = subprocess.Popen(command, cwd=str(root_path))
    except OSError as exc:
        raise ValueError(f"Could not start installer: {exc}")
    try:
        returncode = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        returncode = None
        store.log("exe.run", "Installer still running at capture timeout; use vendor tools to manage its files.", "warn")
        raise ValueError(f"Installer is still running after {timeout} seconds. No changes were registered; use the vendor tools after it finishes.")

    after = _snapshot_tree(root_path, subdirs)
    changed = [
        key for key, meta in after.items()
        if key not in before or before[key] != meta
    ]

    meta_fields = {
        "name": overrides.get("name") or plan["detected"].get("name") or "mod",
        "version": overrides.get("version") if overrides.get("version") is not None else plan["detected"].get("version", ""),
        "provider": overrides.get("provider") or plan["detected"].get("provider") or "",
        "product": overrides.get("product") or plan["detected"].get("product") or "",
        "category": overrides.get("category") or "freeware",
    }
    update_mod_id = overrides.get("update_mod_id")
    existing = store.get_mod(int(update_mod_id)) if update_mod_id else None
    if existing is None:
        mod_id = store.create_mod(
            uid=uuid.uuid4().hex,
            name=meta_fields["name"], provider=meta_fields["provider"], product=meta_fields["product"],
            version=meta_fields["version"], category=meta_fields["category"],
            source_path=plan["source"], source_type="exe-run", source_sha256=plan.get("source_sha256", ""),
            status="partial", readme=plan.get("readme", ""), readme_name=plan.get("readme_name", ""),
            notes=overrides.get("notes", ""),
            license_required=1 if overrides.get("license_required", plan.get("license_required")) else 0,
            key_id=overrides.get("key_id") or None,
        )
    else:
        mod_id = int(existing["id"])
        store.update_mod(
            mod_id,
            name=meta_fields["name"], provider=meta_fields["provider"], product=meta_fields["product"],
            version=meta_fields["version"], category=meta_fields["category"],
            source_path=plan["source"], source_type="exe-run", source_sha256=plan.get("source_sha256", ""),
            status="partial", readme=plan.get("readme", ""),
            key_id=overrides.get("key_id", existing.get("key_id")),
        )

    total = 0
    log_lines = []
    # Reverse map fold->real rel path from the after snapshot.
    real: dict[str, str] = {}
    for sub in subdirs:
        base = root_path / sub
        if is_link(base) or not base.is_dir():
            continue
        for dirpath, dirs, filenames in os.walk(base):
            dirs[:] = [d for d in dirs if not is_link(Path(dirpath) / d)]
            for filename in filenames:
                full = Path(dirpath) / filename
                try:
                    real[fold(full.relative_to(root_path).as_posix())] = full.relative_to(root_path).as_posix()
                except OSError:
                    continue
    for key in changed:
        rel = real.get(key)
        if not rel:
            continue
        if Path(rel).suffix.casefold() == ".ap":
            log_lines.append(f"[ARCHIVE] {rel}: packaged asset archive created by installer")
        full = root_path / rel.replace("/", os.sep)
        try:
            size = full.stat().st_size
            digest = sha256_file(full)
        except OSError:
            continue
        store.add_mod_file(mod_id, rel, digest, size, "captured_changed" if key in before else "installed")
        total += size
        log_lines.append(f"[CAPTURED] {rel}")

    if not changed:
        discard_plan(plan["token"])
        store.update_mod(mod_id, status="partial", install_log="No files changed; installer may have been cancelled.")
        store.log("exe.run", f"{exe_path}: no file changes detected", "warn")
        return {
            "mod_id": mod_id, "name": meta_fields["name"], "status": "partial",
            "copied": 0, "skipped": 0, "failed": [], "files": [],
            "log": "No files under Assets/Content/Manuals/PackageInfo changed. Installer cancelled?",
            "warnings": ["Run-and-capture mode cannot create pre-install backups for overwritten files."],
        }

    store.update_mod(
        mod_id, status="installed" if returncode == 0 else "partial", size_bytes=total,
        file_count=len(store.mod_files(mod_id)),
        install_log="\n".join(log_lines)[-8000:],
    )
    ArchiveIndex.invalidate(root)
    store.log("exe.run", f"{meta_fields['name']}: captured {len(changed)} changed files (exit {returncode})")
    discard_plan(plan["token"])
    return {
        "mod_id": mod_id, "name": meta_fields["name"], "status": "installed" if returncode == 0 else "partial",
        "copied": len(changed), "skipped": 0, "failed": [],
        "files": [{"target": r, "status": "CAPTURED"} for r in sorted(real.get(k, k) for k in changed)],
        "log": "\n".join(log_lines),
        "warnings": [
            "Run-and-capture mode: files were installed by the vendor installer. "
            "Overwritten base files cannot be backed up automatically.",
            f"Installer exit code: {returncode}",
        ],
    }
