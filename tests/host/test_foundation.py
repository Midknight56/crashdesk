# SPDX-License-Identifier: Apache-2.0
import json
import struct
from zipfile import ZipFile

import pytest

from server.capsule import read_capsule
from server.corefile import read_notes
from server.model import Crash, Module


def note(kind, desc):
    header = struct.pack("<III", 4, len(desc), kind)
    return header + b"QNX\0" + desc + bytes(-len(desc) % 4)


def sample(path, version="0.1", mode="full"):
    info = bytearray(108)
    struct.pack_into("<I", info, 104, 1)
    status = bytearray(240)
    struct.pack_into("<I", status, 4, 7)
    struct.pack_into("<H", status, 12, 1)
    struct.pack_into("<QQ", status, 16, 8192, 4096)
    struct.pack_into("<i", status, 200, 11)
    with ZipFile(path, "w") as archive:
        archive.writestr("meta.json", json.dumps({
            "version": version, "device_id": "node-1", "crash_id": "case_2",
            "arch": "x86_64", "mode": mode,
            "stacks": [{"tid": 7, "address": 4096, "file": "stacks/7.bin"}],
        }))
        archive.writestr("notes.bin", note(7, info) + note(8, status))
        archive.writestr("modules.json", json.dumps([
            {"path": "/app", "base": 8192, "build_id": "abcd"},
        ]))
        archive.writestr("stacks/7.bin", b"stack")
        archive.writestr("log.txt", "last line\n")


def test_capsule(tmp_path):
    path = tmp_path / "a.zip"
    sample(path)
    crash = read_capsule(path)
    assert isinstance(crash, Crash)
    assert (crash.signal, crash.thread_count, crash.fault_tid) == (11, 1, 7)
    assert crash.idempotency_key == "node-1:case_2"
    assert crash.threads[0].registers.pc == 8192
    assert crash.memory[0].data == b"stack"
    assert crash.modules == [Module("/app", 8192, "abcd")]
    assert crash.log_tail == "last line\n"


def test_fault_thread_with_shared_signal_info():
    info = bytearray(108)
    struct.pack_into("<I", info, 104, 2)
    statuses = []
    for tid, reason in [(1, 0), (2, 1)]:
        status = bytearray(240)
        struct.pack_into("<I", status, 4, tid)
        struct.pack_into("<H", status, 12, reason)
        struct.pack_into("<ii", status, 200, 11, 1)
        statuses.append(note(8, status))
    crash = read_notes(note(7, info) + b"".join(statuses), "x86_64")
    assert (crash.signal, crash.thread_count, crash.fault_tid) == (11, 2, 2)


@pytest.mark.parametrize(("version", "mode"), [("0.2", "full"), ("0.1", "trace")])
def test_reject_incompatible_or_private_stack(tmp_path, version, mode):
    path = tmp_path / "bad.zip"
    sample(path, version, mode)
    with pytest.raises(ValueError):
        read_capsule(path)


def test_crasher_manifest():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "samples/crashers"
    rows = json.loads((root / "expected.json").read_text())
    assert {r["name"] for r in rows} == {
        "null_write", "stack_overflow", "abort_call", "bad_free", "divide_zero",
        "second_thread", "shared_library", "cpp_throw", "kill_signal",
    }
    for row in rows:
        lines = (root / row["file"]).read_text().splitlines()
        assert row["statement"] in lines[row["line"] - 1]
        assert any(row["function"] + "(" in line for line in lines[:row["line"]])
