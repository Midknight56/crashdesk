# SPDX-License-Identifier: Apache-2.0
import json
import os
from pathlib import Path
import re
import subprocess

from elftools.elf.elffile import ELFFile
import pytest

from server.corefile import read_core
from server.model import Memory


MANIFEST = Path(__file__).resolve().parents[2] / "samples/crashers/expected.json"
SAMPLES = [entry["name"] for entry in json.loads(MANIFEST.read_text())]


@pytest.fixture(scope="module")
def fixtures():
    return Path(os.environ["CRASHDESK_FIXTURES"])


def debugger(fixtures, name):
    commands = [
        "info threads",
        'printf "Signal %d %d %#lx\n", $_siginfo.si_signo, $_siginfo.si_code, '
        "(unsigned long) $_siginfo.__data.__fault.__addr",
        "thread apply all info registers rip rsp",
    ]
    args = [value for command in commands for value in ("-ex", command)]
    output = subprocess.check_output(
        ["ntox86_64-gdb", "-nx", "-batch", *args, str(fixtures / name),
         str(fixtures / f"{name}.core")],
        text=True, stderr=subprocess.STDOUT,
    )
    threads = re.findall(r"^(\*| )\s+\d+\s+pid \d+ tid (\d+)\s", output, re.M)
    fault_tid, = (int(tid) for current, tid in threads if current == "*")
    signal, code, address = re.search(r"^Signal (\d+) (-?\d+) (\w+)$", output, re.M).groups()
    registers = {
        int(tid): (int(pc, 16), int(sp, 16))
        for tid, pc, sp in re.findall(
            r"^Thread \d+ \(pid \d+ tid (\d+)\):\nrip\s+(0x\w+).*\nrsp\s+(0x\w+)",
            output, re.M,
        )
    }
    assert set(registers) == {int(tid) for _, tid in threads}
    return int(signal), len(threads), fault_tid, int(address, 0) if int(code) > 0 else None, registers


@pytest.mark.parametrize("name", SAMPLES)
def test_fresh_crash_matches_debugger(fixtures, name):
    signal, count, tid, address, registers = debugger(fixtures, name)
    crash = read_core(fixtures / f"{name}.core")
    assert crash.arch == "x86_64"
    assert (crash.signal, crash.thread_count, crash.fault_tid, crash.fault_address) == (
        signal, count, tid, address,
    )
    assert {thread.tid: (thread.registers.pc, thread.registers.sp)
            for thread in crash.threads} == registers
    assert {thread.tid: (thread.registers.dwarf[16], thread.registers.dwarf[7])
            for thread in crash.threads} == registers


def test_fresh_core_only_reports_saved_memory(fixtures, tmp_path):
    core = fixtures / "stack_overflow.core"
    data = core.read_bytes()
    with core.open("rb") as stream:
        segments = [segment.header for segment in ELFFile(stream).iter_segments(type="PT_LOAD")]
    saved = [segment for segment in segments if segment.p_filesz]
    shortened = tmp_path / "short.core"
    end = max(segment.p_offset + segment.p_filesz for segment in saved)
    shortened.write_bytes(data[:end - 1])
    for path in (core, shortened):
        size = path.stat().st_size
        crash = read_core(path)
        assert crash.memory == [
            Memory(segment.p_vaddr, data[segment.p_offset:min(size, segment.p_offset + segment.p_filesz)])
            for segment in saved if segment.p_offset < size
        ]
        address = crash.fault_address
        assert any(s.p_vaddr <= address < s.p_vaddr + s.p_memsz for s in segments)
        assert all(not (m.address <= address < m.address + len(m.data)) for m in crash.memory)
