# SPDX-License-Identifier: Apache-2.0
"""Read an x86_64 core. Package A extends note and memory coverage for T1."""
from pathlib import Path
from struct import unpack_from

from elftools.elf.elffile import ELFFile

from ..model import Crash, Registers, Thread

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


def read_notes(data: bytes, arch: str) -> Crash:
    """Decode the same packed note records from either input. Skip unknown kinds."""
    if arch != "x86_64":
        raise ValueError(f"unsupported note architecture: {arch}")
    count = None
    threads = []
    signals = []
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
                signals.append((tid, signal, address if code > 0 else None))
        elif kind == 9 and threads:
            if len(desc) < 152:
                raise ValueError("short register note")
            values = dict(zip(_GREG_ORDER, unpack_from("<16Q", desc)))
            values[7], = unpack_from("<Q", desc, 144)
            threads[-1].registers = Registers(values[16], values[7], values)
    if not count or len(threads) != count or len({t.tid for t in threads}) != count:
        raise ValueError("missing or inconsistent thread notes")
    if len(signals) != 1:
        raise ValueError("expected one signalled thread")
    tid, signal, address = signals[0]
    return Crash(arch, signal, count, tid, address, threads)


def read_core(path: Path) -> Crash:
    """Read saved notes. Package A adds module build IDs and mapped memory."""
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
    return read_notes(b"".join(parts), "x86_64")
