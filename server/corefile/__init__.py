# SPDX-License-Identifier: Apache-2.0
"""Read saved QNX crash notes and memory from an x86_64 core."""
from pathlib import Path
from struct import iter_unpack, unpack_from

from elftools.elf.elffile import ELFFile

from ..model import Crash, Memory, Module, Registers, Thread

# Integer register order from the C2 fixture, indexed by DWARF register number.
_GREG_ORDER = (5, 4, 1, 10, 8, 9, 0, 3, 6, 2, 11, 12, 13, 14, 15, 16)


def _notes(data):
    cursor = 0
    while cursor < len(data):
        if len(data) - cursor < 12:
            raise ValueError("incomplete note header")
        namesz, descsz, kind = unpack_from("<III", data, cursor)
        start = cursor + 12
        desc = start + ((namesz + 3) & ~3)
        cursor = desc + ((descsz + 3) & ~3)
        if cursor > len(data):
            raise ValueError("incomplete note data")
        if data[start:start + namesz].rstrip(b"\0") == b"QNX":
            yield kind, data[desc:desc + descsz]


def _link_name(strings, offset):
    end = strings.find(b"\0", offset)
    if end == -1:
        raise ValueError("invalid link map string")
    return strings[offset:end]


def _build_ids(table):
    ids = []
    cursor = 0
    while cursor < len(table):
        if len(table) - cursor < 4:
            raise ValueError("short build ID header")
        kind, size = unpack_from("<HH", table, cursor)
        start = cursor + 4
        cursor = start + size
        if cursor > len(table):
            raise ValueError("short build ID")
        ids.append(table[start:cursor].hex() if kind == 0 and size else None)
    return ids


def _read_modules(desc):
    header_size = 32
    debug_size = 56
    map_size = 64
    if len(desc) < header_size:
        raise ValueError("short link map header")
    version, maps_size, strings_size, ids_size = unpack_from("<4I", desc)
    if version != 1:
        raise ValueError(f"unsupported link map version: {version}")
    maps_end = header_size + maps_size
    strings_end = maps_end + strings_size
    ids_start = (strings_end + 3) & ~3 if ids_size else strings_end
    ids_end = ids_start + ids_size
    if maps_size < debug_size or (maps_size - debug_size) % map_size or ids_end > len(desc):
        raise ValueError("invalid link map bounds")

    strings = desc[maps_end:strings_end]
    ids = _build_ids(desc[ids_start:ids_end])
    maps = desc[header_size + debug_size:maps_end]
    modules = []
    for slot, row in enumerate(iter_unpack("<8Q", maps)):
        base, name_offset, _, following, preceding, _, _, path_offset = row
        if following == preceding == 1:  # Unused slot.
            continue
        name = _link_name(strings, name_offset)
        path = _link_name(strings, path_offset)
        if path.endswith(b"/"):
            path += name
        build_id = ids[slot] if slot < len(ids) else None
        modules.append(Module((path or name).decode(errors="replace"), base, build_id))
    return modules


def _read_notes(data: bytes, arch: str, *, include_modules: bool) -> Crash:
    if arch != "x86_64":
        raise ValueError(f"unsupported note architecture: {arch}")
    count = None
    threads = []
    signals = []
    modules = []
    for kind, desc in _notes(data):
        if kind == 7:
            if len(desc) < 108:
                raise ValueError("short process note")
            count, = unpack_from("<I", desc, 104)
        elif kind == 8:
            if len(desc) < 240:
                raise ValueError("short thread note")
            tid, = unpack_from("<I", desc, 4)
            pc, sp = unpack_from("<QQ", desc, 16)
            registers = Registers(pc, sp, {16: pc, 7: sp})
            threads.append(Thread(tid, registers))
            reason, = unpack_from("<H", desc, 12)
            signal, code = unpack_from("<ii", desc, 200)
            # Other stopped threads can carry the same process signal information.
            if signal and reason in (1, 2):  # Signalled or faulted.
                address, = unpack_from("<Q", desc, 232)
                stack_base, = unpack_from("<Q", desc, 32)
                stack_size, = unpack_from("<I", desc, 48)
                has_stack = stack_base and stack_size and stack_base + stack_size <= 2**64
                signals.append((tid, signal, address if code > 0 else None, code,
                                stack_base if has_stack else None,
                                stack_base + stack_size if has_stack else None))
        elif kind == 9 and threads:
            if len(desc) < 152:
                raise ValueError("short register note")
            values = dict(zip(_GREG_ORDER, unpack_from("<16Q", desc)))
            values[7], = unpack_from("<Q", desc, 144)
            threads[-1].registers = Registers(values[16], values[7], values)
        elif kind == 11 and include_modules:
            modules.extend(_read_modules(desc))
    if not count or len(threads) != count or len({t.tid for t in threads}) != count:
        raise ValueError("missing or inconsistent thread notes")
    if len(signals) != 1:
        raise ValueError("expected one signalled thread")
    tid, signal, address, code, stack_low, stack_high = signals[0]
    return Crash(arch, signal, count, tid, address, threads, modules=modules,
                 signal_code=code, stack_low=stack_low, stack_high=stack_high)


def read_notes(data: bytes, arch: str) -> Crash:
    """Decode capsule notes. The capsule supplies modules in a separate member."""
    return _read_notes(data, arch, include_modules=False)


def read_core(path: Path) -> Crash:
    """Read crash notes and the bytes actually saved in load segments."""
    with Path(path).open("rb") as stream:
        elf = ELFFile(stream)
        if (elf.header.e_type != "ET_CORE" or elf.header.e_machine != "EM_X86_64"
                or elf.elfclass != 64 or not elf.little_endian):
            raise ValueError("expected a little endian x86_64 core")
        parts = []
        for segment in elf.iter_segments(type="PT_NOTE"):
            data = segment.data()
            if len(data) != segment.header.p_filesz:
                raise ValueError("truncated note segment")
            parts.append(data)
        crash = _read_notes(b"".join(parts), "x86_64", include_modules=True)
        size = stream.seek(0, 2)
        for segment in elf.iter_segments(type="PT_LOAD"):
            header = segment.header
            length = min(header.p_filesz, size - header.p_offset)
            if length <= 0:
                continue
            stream.seek(header.p_offset)
            data = stream.read(length)
            if data:
                crash.memory.append(Memory(header.p_vaddr, data))
    return crash
