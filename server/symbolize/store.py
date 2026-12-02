# SPDX-License-Identifier: Apache-2.0
"""Store verified ELF files by build ID."""
import re
from contextlib import ExitStack
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile


ELF_TYPES = {"ET_DYN", "ET_EXEC"}
SLOTS = ("debug", "image", "debug-table", "symbols", "runtime")
READ_ERRORS = (ELFError, ValueError, IndexError, KeyError, AssertionError, TypeError)
BUILD_ID = re.compile(r"(?:[0-9a-f]{2})+")


def build_id(elf):
    for section in elf.iter_sections(type="SHT_NOTE"):
        for note in section.iter_notes():
            if note.n_name == "GNU" and note.n_type == "NT_GNU_BUILD_ID":
                return note.n_desc
    return None


def executable_ranges(elf):
    return [
        (segment["p_vaddr"], segment["p_vaddr"] + segment["p_memsz"])
        for segment in elf.iter_segments(type="PT_LOAD")
        if segment["p_flags"] & 1 and segment["p_memsz"]
    ]


def _slot(elf):
    loadable = any(
        segment["p_flags"] & 1 and segment["p_filesz"]
        for segment in elf.iter_segments(type="PT_LOAD")
    )
    has_debug = elf.has_dwarf_info(strict=True)
    has_symbols = elf.has_section(".symtab")
    if loadable:
        if has_debug:
            return "image"
        return "symbols" if has_symbols else "runtime"
    if has_debug:
        return "debug"
    return "debug-table" if has_symbols else None


def _verified(path, identity, stack=None):
    try:
        with ExitStack() as opened:
            elf = ELFFile(opened.enter_context(path.open("rb")))
            if elf.header.e_type in ELF_TYPES and build_id(elf) == identity:
                if stack is None:
                    return True
                stack.enter_context(opened.pop_all())
                return elf
    except (FileNotFoundError, IsADirectoryError, *READ_ERRORS):
        return None


def images(store, identity, stack):
    if not identity or not BUILD_ID.fullmatch(identity):
        return []
    return [
        elf for slot in SLOTS
        if (elf := _verified(store / identity / slot, identity, stack)) is not None
    ]


def push(build_dir: Path, store: Path) -> int:
    """Index ELF executables, libraries and split debug files under their build IDs.

    Repeated pushes of the same file add zero entries. Split debug and runtime
    files can arrive in either order. Returns the number of entries published.
    """
    build_dir, store = Path(build_dir).resolve(), Path(store).resolve()
    if not build_dir.is_dir():
        raise NotADirectoryError(build_dir)
    if build_dir == store:
        raise ValueError("build directory and symbol store must differ")
    count = 0
    for root, dirs, files in build_dir.walk():
        dirs[:] = [name for name in sorted(dirs) if root / name != store]
        for name in sorted(files):
            source = root / name
            if not source.is_file():
                continue
            with source.open("rb") as stream:
                try:
                    elf = ELFFile(stream)
                    if elf.header.e_type not in ELF_TYPES:
                        continue
                    identity = build_id(elf)
                    slot = _slot(elf) if identity else None
                except READ_ERRORS:
                    continue
                if slot is None or not BUILD_ID.fullmatch(identity):
                    continue
                target = store / identity / slot
                if _verified(target, identity):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=target.parent, delete=False) as pending:
                    staged = Path(pending.name)
                    try:
                        stream.seek(0)
                        copyfileobj(stream, pending)
                        pending.close()
                        if _verified(staged, identity):
                            staged.replace(target)
                            count += 1
                    finally:
                        staged.unlink(missing_ok=True)
    return count
