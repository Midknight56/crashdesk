# SPDX-License-Identifier: Apache-2.0
"""Recover x86_64 caller registers from saved memory and call frame rules."""
from bisect import bisect_right
from io import BytesIO
from struct import Struct, iter_unpack, unpack_from

from elftools.dwarf.callframe import CallFrameInfo, FDE, RegisterRule
from elftools.dwarf.structs import DWARFStructs


SP = 7
PC = 16
ELF_HEADER = Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = Struct("<II6Q")
MAX_FRAME_TABLE = 16 * 1024 * 1024


class SavedMemory:
    def __init__(self, regions):
        self.regions = sorted((region for region in regions if region.data),
                              key=lambda region: region.address)
        self.starts = [region.address for region in self.regions]

    def read(self, address, size):
        """Read across adjacent regions and reject holes."""
        index = bisect_right(self.starts, address) - 1
        parts = []
        while size and 0 <= index < len(self.regions):
            region = self.regions[index]
            offset = address - region.address
            if not 0 <= offset < len(region.data):
                break
            part = region.data[offset:offset + size]
            parts.append(part)
            address += len(part)
            size -= len(part)
            index += 1
        if size:
            raise ValueError("address has no saved bytes")
        return b"".join(parts)

    def word(self, address):
        return int.from_bytes(self.read(address, 8), "little")


class MappedImage:
    """Read load bounds and call frame tables from an ELF image in the dump."""

    def __init__(self, memory, base):
        self.memory = memory
        header = ELF_HEADER.unpack(memory.read(base, ELF_HEADER.size))
        ident, kind, machine, _, _, offset, _, _, _, size, count, *_ = header
        if (ident[:6] != b"\x7fELF\x02\x01" or kind not in (2, 3) or machine != 62
                or size != PROGRAM_HEADER.size or not 0 < count <= 128):
            raise ValueError("unsupported saved ELF header")
        self.bias = base if kind == 3 else 0
        table = memory.read(base + offset, size * count)
        self.ranges = []
        self.frame_header = None
        for kind, flags, _, vaddr, _, file_size, mem_size, _ in PROGRAM_HEADER.iter_unpack(table):
            if kind == 1 and flags & 1:
                self.ranges.append((vaddr, vaddr + file_size, vaddr + mem_size))
            if kind == 0x6474E550:  # PT_GNU_EH_FRAME
                self.frame_header = (vaddr, file_size)

    def frames(self):
        if self.frame_header is None:
            return []
        address, size = self.frame_header
        if not 12 <= size <= MAX_FRAME_TABLE:
            return []
        data = self.memory.read(self.bias + address, size)
        # Version 1, signed PC relative pointer, unsigned count, signed data relative table.
        if data[:4] != b"\x01\x1b\x03\x3b":
            return []
        delta, count = unpack_from("<iI", data, 4)
        if not count or count > (size - 12) // 8:
            return []
        start = address + 4 + delta
        last = address + max(offset for _, offset in iter_unpack("<ii", data[12:12 + count * 8]))
        if not any(lo <= start <= last <= hi - 4 for lo, hi, _ in self.ranges):
            return []
        length, = unpack_from("<I", self.memory.read(self.bias + last, 4))
        end = last + 4 + length
        if (not 0 < end - start <= MAX_FRAME_TABLE
                or not any(lo <= start < end <= hi for lo, hi, _ in self.ranges)):
            return []
        records = self.memory.read(self.bias + start, end - start)
        info = CallFrameInfo(BytesIO(records), len(records), start,
                             DWARFStructs(little_endian=True, dwarf_format=32, address_size=8),
                             for_eh_frame=True)
        return [entry for entry in info.get_entries() if isinstance(entry, FDE)]


def caller(entry, pc, registers, memory):
    row = next((row for row in reversed(entry.get_decoded().table) if row["pc"] <= pc), None)
    if row is None:
        raise ValueError("no call frame row")
    cfa = row["cfa"]
    if cfa.expr is not None:
        raise ValueError("unsupported stack address expression")
    stack = registers[cfa.reg] + cfa.offset
    previous = {**registers, SP: stack}
    return_reg = entry.cie["return_address_register"]
    if return_reg not in row:
        raise ValueError("no return address rule")
    for reg, rule in row.items():
        if not isinstance(reg, int):
            continue
        try:
            if rule.type == RegisterRule.OFFSET:
                previous[reg] = memory.word(stack + rule.arg)
            elif rule.type == RegisterRule.VAL_OFFSET:
                previous[reg] = stack + rule.arg
            elif rule.type == RegisterRule.REGISTER:
                previous[reg] = registers[rule.arg]
            elif rule.type == RegisterRule.SAME_VALUE:
                previous[reg] = registers[reg]
            else:
                previous.pop(reg, None)
        except (KeyError, ValueError):
            previous.pop(reg, None)
    previous[PC] = previous.get(return_reg, 0)
    return previous
