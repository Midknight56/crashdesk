# SPDX-License-Identifier: Apache-2.0
"""Index build files and fill the shared crash report with named frames."""
from contextlib import ExitStack
from dataclasses import dataclass
from types import SimpleNamespace
from functools import cached_property
from pathlib import Path

from elftools.common.exceptions import DWARFError
from elftools.dwarf.callframe import FDE
from elftools.dwarf.descriptions import describe_form_class

from ..model import Crash, Frame
from .store import READ_ERRORS, executable_ranges, images, push as push
from .unwind import MappedImage, PC, SP, SavedMemory, caller

_DEBUG_ERRORS = (DWARFError, NotImplementedError, OverflowError, *READ_ERRORS)
_MAX_FRAMES = 512


@dataclass
class SymbolFrame(Frame):
    """A frame with its module path and an optional missing symbol message."""

    module_path: str | None = None
    symbol_error: str | None = None


def _call_frames(dwarf):
    for section, read in ((dwarf.eh_frame_sec, dwarf.EH_CFI_entries),
                          (dwarf.debug_frame_sec, dwarf.CFI_entries)):
        if section is None:
            continue
        try:
            yield from (entry for entry in read() if isinstance(entry, FDE))
        except _DEBUG_ERRORS:
            continue


def _location(dwarf, pc):
    for unit in dwarf.iter_CUs():
        lines = dwarf.line_program_for_CU(unit)
        if lines is None:
            continue
        previous = None
        for entry in lines.get_entries():
            state = entry.state
            if state is None:
                continue
            if previous is not None and previous.address <= pc < state.address:
                index = previous.file - int(lines.header.version < 5)
                if 0 <= index < len(lines.header.file_entry) and previous.line:
                    name = lines.header.file_entry[index].name.decode(errors="replace")
                    return name, previous.line, unit
            previous = None if state.end_sequence else state
    return None, None, None


def _function_name(unit, pc):
    if unit is None:
        return None
    for die in unit.iter_DIEs():
        attrs = die.attributes
        if die.tag != "DW_TAG_subprogram" or not {"DW_AT_low_pc", "DW_AT_high_pc"} <= attrs.keys():
            continue
        low, high = attrs["DW_AT_low_pc"].value, attrs["DW_AT_high_pc"]
        end = high.value if describe_form_class(high.form) == "address" else low + high.value
        if low <= pc < end and "DW_AT_name" in attrs:
            return attrs["DW_AT_name"].value.decode(errors="replace")
    return None


def _frames_from_file(elfs, base):
    """Map a stored image that has no frame sections, as device images often are.

    The loadable segments still hold the frame table that PT_GNU_EH_FRAME points to.
    Laid out at the module base, they read like the module's pages in a dump.
    """
    for elf in elfs:
        if elf.get_section_by_name(".eh_frame") or elf.get_section_by_name(".debug_frame"):
            return None
    for elf in elfs:
        try:
            bias = base if elf.header.e_type == "ET_DYN" else 0
            regions = [SimpleNamespace(address=bias + segment["p_vaddr"], data=segment.data())
                       for segment in elf.iter_segments(type="PT_LOAD") if segment["p_filesz"]]
            return MappedImage(SavedMemory(regions), base)
        except (ValueError, *_DEBUG_ERRORS):
            continue
    return None


class _LoadedModule:
    def __init__(self, module, elfs, memory):
        self.module = module
        self.elfs = elfs
        self.mapped = None
        try:
            self.mapped = MappedImage(memory, module.base)
        except ValueError:
            pass
        if not self.mapped:
            self.mapped = _frames_from_file(elfs, module.base)
        if self.mapped:
            self.bias = self.mapped.bias
            self.ranges = [(start, end) for start, _, end in self.mapped.ranges]
        else:
            self.bias = 0 if elfs and elfs[0].header.e_type == "ET_EXEC" else module.base
            self.ranges = [bounds for elf in elfs for bounds in executable_ranges(elf)]
        self.locations = {}

    @cached_property
    def dwarf(self):
        result = []
        for elf in self.elfs:
            try:
                result.append(elf.get_dwarf_info(follow_links=False))
            except _DEBUG_ERRORS:
                continue
        return result

    @cached_property
    def functions(self):
        return [
            (sym["st_value"], sym["st_value"] + sym["st_size"], sym.name)
            for elf in self.elfs
            for kind in ("SHT_SYMTAB", "SHT_DYNSYM")
            for section in elf.iter_sections(type=kind)
            for sym in section.iter_symbols()
            if sym["st_info"]["type"] == "STT_FUNC" and sym["st_shndx"] != "SHN_UNDEF"
            and sym["st_size"]
        ]

    def describe(self, pc, lookup):
        relative = lookup - self.bias
        if relative not in self.locations:
            function = file = line = None
            for dwarf in self.dwarf:
                try:
                    file, line, unit = _location(dwarf, relative)
                    function = _function_name(unit, relative)
                except _DEBUG_ERRORS:
                    continue
                if file is not None:
                    break
            if function is None:
                try:
                    function = next((name for lo, hi, name in self.functions if lo <= relative < hi),
                                    None)
                except _DEBUG_ERRORS:
                    pass
            self.locations[relative] = function, file, line
        function, file, line = self.locations[relative]
        error = None
        if file is None or function is None:
            identity = self.module.build_id or "unknown"
            error = f"symbols missing for {self.module.path} (build ID {identity})"
        return SymbolFrame(pc, function, file, line, self.module.path, error)

    @cached_property
    def file_frames(self):
        return [entry for dwarf in self.dwarf for entry in _call_frames(dwarf)]

    @cached_property
    def saved_frames(self):
        try:
            return self.mapped.frames() if self.mapped else []
        except _DEBUG_ERRORS:
            return []

    def _entries(self):
        yield from self.file_frames
        yield from self.saved_frames

    def parent(self, lookup, registers, memory):
        relative = lookup - self.bias
        for entry in self._entries():
            start = entry["initial_location"]
            if start <= relative < start + entry["address_range"]:
                try:
                    return caller(entry, relative, registers, memory)
                except _DEBUG_ERRORS:
                    continue
        return None


def _module_at(modules, address):
    return next((module for module in modules if any(
        start <= address - module.bias < end for start, end in module.ranges
    )), None)


def _unwind(thread, modules, memory):
    registers = {**thread.registers.dwarf, PC: thread.registers.pc, SP: thread.registers.sp}
    seen = set()
    for index in range(_MAX_FRAMES):
        pc = registers[PC]
        state = (pc, registers[SP])
        if state in seen:
            break
        seen.add(state)
        # A caller's return address points after the call instruction.
        lookup = pc - (index > 0 and pc > 0)
        module = _module_at(modules, lookup)
        yield module.describe(pc, lookup) if module else SymbolFrame(pc)
        if module is None:
            break
        registers = module.parent(lookup, registers, memory)
        if not registers or not registers[PC]:
            break


def symbolize(crash: Crash, store: Path) -> Crash:
    """Fill each thread's frames in place and return the supplied crash.

    Stored trace addresses are resolved in their existing order. Otherwise, walk
    the saved registers and stack. The first frame always keeps its original PC.
    Frames from known modules carry a module_path and use symbol_error when
    source information is missing. An address without a mapped module stays raw.
    """
    memory = SavedMemory(crash.memory)
    with ExitStack() as stack:
        modules = [
            _LoadedModule(module, images(Path(store), module.build_id, stack), memory)
            for module in crash.modules
        ]
        for thread in crash.threads:
            if thread.frames:
                frames = []
                for index, frame in enumerate(thread.frames):
                    lookup = frame.pc - (index > 0 and frame.pc > 0)
                    module = _module_at(modules, lookup)
                    if module is None:
                        frames.append(SymbolFrame(frame.pc, frame.function, frame.file, frame.line))
                    else:
                        frames.append(module.describe(frame.pc, lookup))
                thread.frames = frames
            elif crash.arch == "x86_64":
                thread.frames = list(_unwind(thread, modules, memory))
            else:
                thread.frames = [SymbolFrame(thread.registers.pc)]
    return crash
