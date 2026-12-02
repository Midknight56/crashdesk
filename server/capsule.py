# SPDX-License-Identifier: Apache-2.0
"""Read the 0.1 capsule defined in docs/CAPSULE.md. No files are extracted."""
import json
import re
from pathlib import Path
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from .corefile import read_notes
from .model import Crash, Frame, Memory, Module

LIMIT = 16 * 1024 * 1024
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
FIXED = {"meta.json", "notes.bin", "modules.json", "log.txt"}


def _uint(value):
    if type(value) is not int or not 0 <= value < 2**64:
        raise ValueError("expected an unsigned 64 bit integer")
    return value


def _json(archive, name, kind):
    value = json.loads(archive.read(name).decode("utf-8"))
    if not isinstance(value, kind):
        raise ValueError(f"invalid JSON shape in {name}")
    return value


def _decode(archive):
    members = archive.infolist()
    names = {entry.filename for entry in members}
    if (len(names) != len(members) or not FIXED <= names
            or any(m.compress_type != ZIP_STORED or m.flag_bits & 1 for m in members)
            or sum(m.file_size for m in members) > LIMIT):
        raise ValueError("invalid capsule member table")
    meta = _json(archive, "meta.json", dict)
    if meta["version"] != "0.1" or meta["mode"] not in ("full", "trace"):
        raise ValueError("unsupported version or collection mode")
    if not all(ID.fullmatch(meta[k]) for k in ("device_id", "crash_id")):
        raise ValueError("invalid capsule identity")

    crash = read_notes(archive.read("notes.bin"), meta["arch"])
    crash.device_id, crash.crash_id = meta["device_id"], meta["crash_id"]
    crash.log_tail = archive.read("log.txt").decode("utf-8")
    stacks = meta["stacks"]
    if not isinstance(stacks, list):
        raise ValueError("expected a stack list")
    if meta["mode"] == "trace" and (stacks or crash.log_tail):
        raise ValueError("trace mode excludes raw stacks and log text")
    threads = {thread.tid: thread for thread in crash.threads}
    used = FIXED.copy()
    for stack in stacks:
        tid = _uint(stack["tid"])
        address = _uint(stack["address"])
        name = stack["file"]
        if tid not in threads or name != f"stacks/{tid}.bin" or name in used:
            raise ValueError("invalid stack reference")
        data = archive.read(name)
        if address + len(data) > 2**64:
            raise ValueError("stack address overflow")
        used.add(name)
        crash.memory.append(Memory(address, data))
    if used != names:
        raise ValueError("unexpected capsule member")
    for tid, pcs in meta.get("frames", {}).items():
        if str(int(tid)) != tid or int(tid) not in threads or not isinstance(pcs, list):
            raise ValueError("invalid frame list")
        threads[int(tid)].frames = [Frame(_uint(pc)) for pc in pcs]
    for row in _json(archive, "modules.json", list):
        path, build_id = row["path"], row["build_id"]
        if not isinstance(path, str) or not path:
            raise ValueError("missing module path")
        if build_id is not None and not re.fullmatch(r"(?:[0-9a-f]{2})+", build_id):
            raise ValueError("invalid module build ID")
        crash.modules.append(Module(path, _uint(row["base"]), build_id))
    return crash


def read_capsule(path: Path) -> Crash:
    """Return the same Crash type as read_core. Invalid capsules raise ValueError."""
    with Path(path).open("rb") as stream:
        if stream.seek(0, 2) > LIMIT:
            raise ValueError("capsule too large")
        try:
            with ZipFile(stream) as archive:
                return _decode(archive)
        except (BadZipFile, KeyError, TypeError, AttributeError, RecursionError) as error:
            raise ValueError(f"invalid capsule: {error}") from error
