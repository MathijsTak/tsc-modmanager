"""Fresh Start: clean setup checklist and archive-before-reset support."""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .store import Store


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")


def is_fresh(store) -> bool:
    return str(store.get_setting("fresh_start", "0")).strip().lower() in ("1", "true", "yes", "on")


def checklist(store) -> list[dict]:
    """Compute the clean-setup checklist from current state (never cached)."""
    root_valid = bool(config.inspect_railworks(store.get_setting("railworks_root", ""))["valid"])
    baseline_done = bool(store.list_scans())
    library_configured = bool(
        config.parse_library_roots(store.get_setting("library_roots", "[]"))
    )
    active_mods = store.list_mods()
    has_adopted = any(m.get("source_type") == "folder-manual" for m in active_mods)
    first_installed = any(
        m.get("source_type") != "folder-manual" and _counts_as_installed_package(store, m)
        for m in active_mods
    )
    return [
        {
            "id": "railworks_root_valid",
            "label": "RailWorks folder is valid",
            "done": root_valid,
            "target": "settings",
        },
        {
            "id": "baseline_scan_done",
            "label": "Baseline scan complete",
            "done": baseline_done,
            "target": "scanner",
        },
        {
            "id": "library_root_configured",
            "label": "Package library folder configured",
            "done": library_configured,
            "target": "settings",
        },
        {
            "id": "no_legacy_adopted_mods",
            "label": "No legacy adopted mods",
            "done": not has_adopted,
            "target": "mods",
        },
        {
            "id": "first_package_installed",
            "label": "First package installed",
            "done": first_installed,
            "target": "install",
        },
    ]


def _counts_as_installed_package(store, mod: dict) -> bool:
    """Whether a mod row proves a package was actually installed.

    Installed mods always count. A ``partial`` mod counts only when it has at
    least one tracked file for EXE run-and-capture installs, so a cancelled EXE
    installer run (which records a ``partial`` row before running the vendor
    installer, with zero captured files) does not satisfy the checklist.
    """
    status = mod.get("status")
    if status == "installed":
        return True
    if status != "partial":
        return False
    if mod.get("source_type") == "exe-run":
        return bool(store.mod_files(mod["id"]))
    return True


def _create_private_dir(path: Path) -> None:
    path.mkdir()
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def create_archive_dir(data_dir: str | Path, *, now: datetime | None = None) -> Path:
    """Create a unique ``archive-YYYYMMDD-HHMMSS`` directory (UTC)."""
    base = Path(data_dir)
    base.mkdir(parents=True, exist_ok=True)
    base_name = f"archive-{_stamp(now)}"
    for suffix in range(0, 1000):
        name = base_name if suffix == 0 else f"{base_name}-{suffix + 1}"
        candidate = base / name
        try:
            _create_private_dir(candidate)
        except FileExistsError:
            continue
        return candidate
    raise OSError(f"Could not create a unique archive directory under {base}")


def _archive_sources(db_path: Path, data_dir: Path) -> list[Path]:
    """Items moved into the archive, in a safe order (DB last)."""
    items = [data_dir / "staging", data_dir / "backups", data_dir / "trash"]
    items.append(db_path.parent / (db_path.name + "-journal"))
    items.append(db_path.parent / (db_path.name + "-wal"))
    items.append(db_path.parent / (db_path.name + "-shm"))
    items.append(db_path)
    return items


def _move_into_archive(items: list[Path], archive_dir: Path) -> None:
    moved: list[tuple[Path, Path]] = []
    try:
        for src in items:
            if not src.exists() and not src.is_symlink():
                continue
            dst = archive_dir / src.name
            shutil.move(str(src), str(dst))
            moved.append((src, dst))
    except Exception as exc:
        rollback_errors: list[str] = []
        for src, dst in reversed(moved):
            try:
                if dst.exists() or dst.is_symlink():
                    shutil.move(str(dst), str(src))
            except Exception as rollback_exc:  # keep every item we can restore
                rollback_errors.append(f"{src.name}: {rollback_exc}")
        if rollback_errors:
            raise OSError(
                f"Archiving failed ({exc}); rollback also failed for: "
                + "; ".join(rollback_errors)
            ) from exc
        raise OSError(f"Archiving failed ({exc}); all moved items were restored.") from exc


def _paths_overlap(first: Path, second: Path) -> bool:
    a = first.resolve()
    b = second.resolve()
    return a == b or a in b.parents or b in a.parents


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def reset(store, *, keep_settings: bool, keep_keys: bool, now: datetime | None = None) -> dict:
    """Archive manager data and create a clean database at the original path.

    The caller must have checked that no scan job is running. The passed store
    is closed before any file is moved; no game/RailWorks path is ever touched.
    The replacement database is built at ``modmanager.db.new`` and carried over
    before anything is archived, then swapped in with an atomic replace.
    """
    db_path = Path(store.path)
    data_dir = db_path.parent
    railworks_setting = str(store.get_setting("railworks_root", "") or "").strip()
    if railworks_setting:
        if _paths_overlap(data_dir, Path(railworks_setting)):
            raise ValueError(
                "The manager data directory overlaps the RailWorks folder. "
                "Use a data directory that is separate from the game folder; no changes were made."
            )

    prior_settings = store.stored_settings() if keep_settings else {}
    prior_keys = store.list_keys() if keep_keys else []
    store.close()

    archive_dir = create_archive_dir(data_dir, now=now)
    tmp_db = db_path.parent / (db_path.name + ".new")
    _remove_db_files(tmp_db)
    try:
        new_store = Store(tmp_db)
        try:
            if keep_settings:
                for key, value in sorted(prior_settings.items()):
                    if key == "fresh_start":
                        continue
                    new_store.set_setting(key, value)
            new_store.set_setting("fresh_start", "1")
            if keep_keys:
                for row in prior_keys:
                    new_store.add_key(
                        row.get("label", "key"),
                        row.get("value", ""),
                        row.get("section", ""),
                        row.get("note", ""),
                    )
            detail = (
                f"Archived manager data to {archive_dir}; "
                f"kept_settings={bool(keep_settings)}; kept_keys={bool(keep_keys)}"
            )
            if keep_keys:
                detail += f" ({len(prior_keys)} key entries)"
            new_store.log("fresh.reset", detail)
        finally:
            new_store.close()
    except Exception:
        _remove_db_files(tmp_db)
        raise

    try:
        _move_into_archive(_archive_sources(db_path, data_dir), archive_dir)
    except Exception:
        _remove_db_files(tmp_db)
        raise

    try:
        os.replace(tmp_db, db_path)
    except Exception as exc:
        raise OSError(
            f"Could not activate the fresh database ({exc}); old data is preserved in {archive_dir}"
        ) from exc

    return {
        "archive_path": str(archive_dir),
        "database_path": str(db_path),
        "kept_settings": bool(keep_settings),
        "kept_keys": bool(keep_keys),
    }
