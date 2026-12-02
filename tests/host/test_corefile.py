# SPDX-License-Identifier: Apache-2.0
import json
import os
from pathlib import Path

import pytest
from elftools.elf.elffile import ELFFile

from server.corefile import read_core
from server.model import Crash, Memory


# Debugger signal info, thread list and selected thread for the foundation cores.
# User sent signals have no fault address.
REFERENCE = {
    "abort_call": (6, 1, 1, None),
    "bad_free": (6, 1, 1, None),
    "cpp_throw": (6, 1, 1, None),
    "divide_zero": (8, 1, 1, 0x138AD1970A),
    "kill_signal": (3, 1, 1, None),
    "null_write": (11, 1, 1, 0),
    "second_thread": (11, 2, 2, 0),
    "shared_library": (11, 1, 1, 0),
    "stack_overflow": (11, 1, 1, 0x156B049A7C),
}
MANIFEST = Path(__file__).resolve().parents[2] / "samples/crashers/expected.json"


@pytest.fixture
def fixtures():
    path = os.environ.get("CRASHDESK_FIXTURES")
    if not path:
        pytest.skip("set CRASHDESK_FIXTURES to the foundation core directory")
    return Path(path)


@pytest.mark.parametrize("name", REFERENCE)
def test_debugger_reference(fixtures, name):
    crash = read_core(fixtures / f"{name}.core")
    assert isinstance(crash, Crash)
    assert crash.arch == "x86_64"
    assert (crash.signal, crash.thread_count, crash.fault_tid, crash.fault_address) == REFERENCE[name]


def test_reference_covers_manifest():
    assert set(REFERENCE) == {row["name"] for row in json.loads(MANIFEST.read_text())}


def test_registers_belong_to_each_thread(fixtures):
    crash = read_core(fixtures / "second_thread.core")
    assert {
        thread.tid: (thread.registers.pc, thread.registers.sp, thread.registers.dwarf[16],
                     thread.registers.dwarf[7])
        for thread in crash.threads
    } == {
        1: (0x4900EB57F8, 0x5212885AE8, 0x4900EB57F8, 0x5212885AE8),
        2: (0x1CF96F4835, 0x52128C7DC0, 0x1CF96F4835, 0x52128C7DC0),
    }


def test_module_paths_and_build_ids(fixtures):
    crash = read_core(fixtures / "shared_library.core")
    modules = {module.path: module for module in crash.modules}
    assert "/proc/boot/libc.so.6" in modules
    for name in ("shared_library", "libfixture.so"):
        module, = (module for path, module in modules.items() if Path(path).name == name)
        with (fixtures / name).open("rb") as stream:
            note, = (note for note in ELFFile(stream).get_section_by_name(".note.gnu.build-id").iter_notes())
        assert module.build_id == note.n_desc
        assert module.base > 0


def test_only_saved_bytes_are_reported(fixtures, tmp_path):
    source = fixtures / "stack_overflow.core"
    data = source.read_bytes()
    with source.open("rb") as stream:
        loads = [segment.header for segment in ELFFile(stream).iter_segments(type="PT_LOAD")]
    saved = [header for header in loads if header.p_filesz]
    last = max(saved, key=lambda header: header.p_offset + header.p_filesz)
    cut = last.p_offset + last.p_filesz - 1
    short_core = tmp_path / "short.core"
    short_core.write_bytes(data[:cut])

    for core in (source, short_core):
        size = core.stat().st_size
        crash = read_core(core)
        assert crash.memory == [
            Memory(header.p_vaddr, data[header.p_offset:min(size, header.p_offset + header.p_filesz)])
            for header in saved if header.p_offset < size
        ]
        # The debugger reports the fault in a mapped page with no saved bytes.
        address = REFERENCE["stack_overflow"][3]
        assert any(header.p_vaddr <= address < header.p_vaddr + header.p_memsz for header in loads)
        assert not any(region.address <= address < region.address + len(region.data)
                       for region in crash.memory)
