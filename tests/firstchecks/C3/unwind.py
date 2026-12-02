import argparse
import sys
from pathlib import Path

from elftools.dwarf.callframe import FDE
from elftools.elf.elffile import ELFFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "C2"))
from readcore import Core


def source_location(dwarf, pc):
    for unit in dwarf.iter_CUs():
        lines = dwarf.line_program_for_CU(unit)
        if lines is None:
            continue
        previous = None
        for entry in lines.get_entries():
            state = entry.state
            if state is None:
                continue
            if previous and previous.address <= pc < state.address:
                index_base = int(lines.header.version < 5)
                file = lines.header.file_entry[previous.file - index_base]
                return file.name.decode(errors="replace"), previous.line
            previous = None if state.end_sequence else state
    return "?", "?"


def caller(core, frame, pc, regs):
    row = next(row for row in reversed(frame.get_decoded().table) if row["pc"] <= pc)
    cfa = row["cfa"]
    if cfa.expr is not None:
        raise ValueError("unsupported call frame address expression")
    stack = regs[cfa.reg] + cfa.offset
    previous = {**regs, 7: stack}
    for reg in row.keys() & (regs.keys() | {16}):
        rule = row[reg]
        if rule.type == "OFFSET":
            previous[reg] = core.word(stack + rule.arg)
        elif rule.type == "VAL_OFFSET":
            previous[reg] = stack + rule.arg
        elif rule.type == "REGISTER":
            previous[reg] = regs[rule.arg]
        elif rule.type == "UNDEFINED":
            previous.pop(reg, None)
        elif rule.type != "SAME_VALUE":
            raise ValueError(f"unsupported call frame rule {rule.type}")
    return_reg = frame.cie["return_address_register"]
    if return_reg not in row:
        raise ValueError("no return address rule")
    previous[16] = previous.get(return_reg, 0)
    return previous


def unwind(core, binary):
    fault = core.fault()
    if fault is None:
        raise ValueError("no faulting thread in the core")
    base = 0
    if binary.header.e_type == "ET_DYN":
        name = Path(binary.stream.name).name
        matches = [base for base, path in core.modules if Path(path).name == name or path == "PIE"]
        if not matches and core.process_base is not None:
            matches = [core.process_base]
        if len(matches) != 1:
            raise ValueError(f"cannot locate the loaded base for {name}")
        base, = matches

    dwarf = binary.get_dwarf_info()
    frames = dwarf.EH_CFI_entries() if dwarf.has_EH_CFI() else []
    if dwarf.has_CFI():
        frames += dwarf.CFI_entries()
    frames = [frame for frame in frames if isinstance(frame, FDE)]
    functions = [sym for sym in binary.get_section_by_name(".symtab").iter_symbols()
                 if sym["st_info"]["type"] == "STT_FUNC" and sym["st_size"]]

    regs = fault["regs"]
    seen = set()
    for index in range(64):
        state = (regs[16], regs[7])
        if state in seen:
            raise ValueError("repeated frame")
        seen.add(state)
        pc = regs[16] - base - (index > 0)
        symbol = next((sym for sym in functions
                       if sym["st_value"] <= pc < sym["st_value"] + sym["st_size"]), None)
        if symbol is None:
            return
        frame = next((fde for fde in frames if fde["initial_location"] <= pc
                      < fde["initial_location"] + fde["address_range"]), None)
        if frame is None:
            return
        file, line = source_location(dwarf, pc)
        yield f"#{index} {symbol.name} {file}:{line}"
        regs = caller(core, frame, pc, regs)
        if not regs[16]:
            return
    raise ValueError("frame limit reached")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("core", type=Path)
    options = parser.parse_args()
    with options.binary.open("rb") as stream:
        frames = list(unwind(Core(options.core), ELFFile(stream)))
    if not frames:
        parser.exit(1, "No frames resolved in the supplied binary.\n")
    print(*frames, sep="\n")


if __name__ == "__main__":
    main()
