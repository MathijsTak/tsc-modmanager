#!/usr/bin/env python3
"""Prepare the private S8-01 Windows release input stage; never run Windows code.

Requires Linux x86-64 and Python 3.10+. Downloads only fixed official assets.
The pinned native Linux extractor is used solely in a private temporary directory
on the pinned embedded archive (not on the installer itself). Neither build tool
nor SFX is included in the stage or distributed with ModManager.
"""
from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import platform
import stat
import subprocess
import tarfile
import tempfile
import urllib.request

from make_release import (BUNDLE_PINS, SOURCE_NAME, SOURCE_PIN, UPSTREAM_RELEASE, WINDOWS_DIR,
                          checked_stat, read_windows_stage, verify_pin)

SFX_NAME = "7z2606-x64.exe"
SFX_PIN = (1_659_704, "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec")
SFX_PAYLOAD_OFFSET = 45_568
NATIVE_NAME = "7z2606-linux-x64.tar.xz"
NATIVE_PIN = (1_575_552, "2b539cf067b2ad48e1baa5093dbaa8818b73542d1222a0ffde9dc5f2922ea62e")
NATIVE_EXE_PIN = (2_878_024, "f94066e93f9a807547a3bff1021b3ec79d5ea4f57dfead018e9698182ad283b5")
WINDOWS_MEMBERS = ("7z.exe", "7z.dll", "License.txt")
SOURCE_MEMBERS = {
    "DOC/copying.txt": "vendor/7zip/LGPL-2.1.txt",
    "DOC/unRarLicense.txt": "vendor/7zip/unRarLicense.txt",
}


def download(name: str, pin: tuple[int, str]) -> bytes:
    request = urllib.request.Request(f"{UPSTREAM_RELEASE}/{name}", headers={"User-Agent": "TSC-ModManager-S8-01"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read(pin[0] + 1)
    except OSError as exc:
        raise SystemExit(f"cannot retrieve official upstream asset {name}: {exc}") from None
    verify_pin(data, pin, name)
    return data


def tar_members(data: bytes, mapping: dict[str, tuple[int, str]]) -> dict[str, bytes]:
    """Read only exact, unique, regular members; never extract tar paths to disk."""
    found: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as archive:
            for entry in archive:
                if entry.name not in mapping:
                    continue
                pin = mapping[entry.name]
                if entry.name in found or not entry.isfile() or entry.size != pin[0]:
                    raise SystemExit(f"unexpected pinned tar member: {entry.name}")
                with archive.extractfile(entry) as stream:
                    payload = stream.read(pin[0] + 1)
                verify_pin(payload, pin, entry.name)
                found[entry.name] = payload
    except tarfile.TarError as exc:
        raise SystemExit(f"invalid upstream tar archive: {exc}") from None
    if found.keys() != mapping.keys():
        raise SystemExit("missing exact pinned tar members")
    return found


def extract_windows(sfx: bytes, extractor: bytes, scratch: Path) -> dict[str, bytes]:
    # Strip the PE wrapper before the *Linux* executable sees the 7z stream as data.
    stream = sfx[SFX_PAYLOAD_OFFSET:]
    if not stream.startswith(b"7z\xbc\xaf'\x1c"):
        raise SystemExit("expected the pinned embedded 7z stream at its exact offset")
    payload = scratch / "embedded.7z"
    payload.write_bytes(stream)
    tool = scratch / "7zz"
    fd = os.open(tool, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(fd, "wb") as output:
        output.write(extractor)
    result: dict[str, bytes] = {}
    for member in WINDOWS_MEMBERS:
        try:
            proc = subprocess.run([str(tool), "x", "-so", "-t7z", "-bd", "-bb0", "-y", "-spd", "-ssc",
                                   "--", str(payload), member], cwd=scratch, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=30, check=True,
                                  env={"LANG": "C", "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError):
            raise SystemExit(f"trusted Linux extractor could not read exact member {member}") from None
        rel = f"{WINDOWS_DIR}/{member}"
        verify_pin(proc.stdout, BUNDLE_PINS[rel], rel)
        result[rel] = proc.stdout
    return result


def prepare(stage: Path) -> None:
    if platform.system() != "Linux" or platform.machine() not in {"x86_64", "AMD64"}:
        raise SystemExit("7-Zip release staging requires a Linux x86-64 build host")
    stage = Path.cwd() / stage
    if ".." in stage.parts or os.path.lexists(stage):
        raise SystemExit("choose a new Windows staging directory under an existing private parent")
    for ancestor in reversed(stage.parents):
        checked_stat(ancestor, stat.S_ISDIR, "staging parent")
    with tempfile.TemporaryDirectory(prefix=".prepare-7zip-", dir=stage.parent) as work:
        scratch = Path(work)
        scratch.chmod(0o700)
        sfx = download(SFX_NAME, SFX_PIN)
        source = download(SOURCE_NAME, SOURCE_PIN)
        native = download(NATIVE_NAME, NATIVE_PIN)
        extractor = tar_members(native, {"7zz": NATIVE_EXE_PIN})["7zz"]
        inputs = extract_windows(sfx, extractor, scratch)
        inputs.update({SOURCE_MEMBERS[name]: value for name, value in tar_members(
            source, {name: BUNDLE_PINS[rel] for name, rel in SOURCE_MEMBERS.items()}).items()})
        inputs[SOURCE_NAME] = source
        pending = scratch / "stage"
        pending.mkdir(mode=0o700)
        pending.chmod(0o700)
        for rel, data in inputs.items():
            path = pending / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        read_windows_stage(pending)
        pending.rename(stage)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-dir", type=Path, required=True, help="new private input directory")
    args = parser.parse_args()
    prepare(args.stage_dir)
    print(f"Verified official 7-Zip Windows x64 inputs and {SOURCE_NAME} in the private stage.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
