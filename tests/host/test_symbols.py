# SPDX-License-Identifier: Apache-2.0
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from elftools.elf.elffile import ELFFile

from server.corefile import read_core
from server.model import Frame
from server.symbolize import push, symbolize


MANIFEST = Path(__file__).resolve().parents[2] / "samples/crashers/expected.json"
SAMPLES = json.loads(MANIFEST.read_text())
APPLICATION_FILES = {row["file"] for row in SAMPLES} | {"shared_library.c"}
RUNTIME_FRAMES = {
    "abort_call": ["libc.so.6"] * 2,
    "bad_free": ["libc.so.6"] * 3,
    "cpp_throw": ["libc.so.6"] * 2 + ["libc++.so.2"] * 4,
    "kill_signal": ["libc.so.6"],
}


@pytest.fixture(scope="module")
def fixtures():
    path = os.environ.get("CRASHDESK_FIXTURES")
    if not path:
        pytest.skip("set CRASHDESK_FIXTURES to the foundation core directory")
    return Path(path)


@pytest.fixture(scope="module")
def store(fixtures, tmp_path_factory):
    path = tmp_path_factory.mktemp("symbols")
    assert push(fixtures, path) == 10
    assert push(fixtures, path) == 0
    return path


def fault_frames(crash):
    return next(thread.frames for thread in crash.threads if thread.tid == crash.fault_tid)


@pytest.mark.parametrize("sample", SAMPLES, ids=[row["name"] for row in SAMPLES])
def test_first_application_frame(fixtures, store, sample):
    crash = read_core(fixtures / f"{sample['name']}.core")
    assert symbolize(crash, store) is crash
    for thread in crash.threads:
        assert thread.frames[0].pc == thread.registers.pc
    frames = fault_frames(crash)
    frame = next(frame for frame in frames if frame.file in APPLICATION_FILES)
    assert (frame.function, frame.file, frame.line) == (
        sample["function"], sample["file"], sample["line"]
    )
    prefix = frames[:frames.index(frame)]
    assert [Path(item.module_path).name for item in prefix] == RUNTIME_FRAMES.get(sample["name"], [])
    assert all(item.function is None and "symbols missing" in item.symbol_error for item in prefix)
    if sample["name"] == "second_thread":
        assert crash.fault_tid == 2
        assert frame is frames[0]
    if sample["name"] == "shared_library":
        library, = (module for module in crash.modules if Path(module.path).name == "libfixture.so")
        with (fixtures / "libfixture.so").open("rb") as stream:
            table = ELFFile(stream).get_section_by_name(".symtab")
            symbol, = table.get_symbol_by_name("library_store")
            assert symbol["st_value"] <= frame.pc - library.base < (
                symbol["st_value"] + symbol["st_size"]
            )
        assert frame is frames[0]
        assert frames[1].file == "shared_library.c"
    if sample["name"] == "stack_overflow":
        assert len([item for item in frames if item.function == frame.function]) > 64
        assert any(item.function == "main" for item in frames)


@pytest.mark.parametrize("misplaced", [False, True], ids=["missing", "mismatched"])
def test_wrong_file_never_names_frames(fixtures, tmp_path, misplaced):
    crash = read_core(fixtures / "shared_library.core")
    library, = (module for module in crash.modules if Path(module.path).name == "libfixture.so")
    build = tmp_path / "build"
    build.mkdir()
    shutil.copyfile(fixtures / "null_write", build / "libfixture.so")
    shutil.copyfile(fixtures / "shared_library", build / "shared_library")
    index = tmp_path / "store"
    assert push(build, index) == 2
    if misplaced:
        wrong_id, = (module.build_id for module in read_core(fixtures / "null_write.core").modules
                     if Path(module.path).name == "null_write")
        wrong = index / wrong_id / "image"
        target = index / library.build_id / "image"
        target.parent.mkdir()
        shutil.copyfile(wrong, target)

    symbolize(crash, index)
    frame = fault_frames(crash)[0]
    assert frame.pc == next(t.registers.pc for t in crash.threads if t.tid == crash.fault_tid)
    assert (frame.function, frame.file, frame.line) == (None, None, None)
    assert "symbols missing" in frame.symbol_error
    assert library.build_id in frame.symbol_error
    assert library.path in frame.symbol_error
    assert fault_frames(crash)[1].function == "main"


@pytest.mark.parametrize("debug_first", [False, True], ids=["image-first", "debug-first"])
def test_split_debug_file(fixtures, tmp_path, debug_first):
    image = tmp_path / "image"
    debug = tmp_path / "debug"
    image.mkdir()
    debug.mkdir()
    source = fixtures / "null_write"
    subprocess.run(["objcopy", "--strip-all", source, image / "null_write"], check=True)
    subprocess.run(["objcopy", "--only-keep-debug", source, debug / "renamed.debug"], check=True)
    store = tmp_path / "store"
    for build in reversed((image, debug)) if debug_first else (image, debug):
        assert push(build, store) == 1
        assert push(build, store) == 0
    crash = symbolize(read_core(fixtures / "null_write.core"), store)
    first, second, *_ = fault_frames(crash)
    assert (first.function, first.file, first.line) == ("null_store", "null_write.c", 5)
    assert second.function == "main"


def test_symbol_table_only_can_be_upgraded(fixtures, tmp_path):
    partial = tmp_path / "partial"
    partial.mkdir()
    subprocess.run(["objcopy", "--strip-debug", fixtures / "null_write", partial / "null_write"],
                   check=True)
    store = tmp_path / "store"
    assert push(partial, store) == 1
    crash = symbolize(read_core(fixtures / "null_write.core"), store)
    frame = fault_frames(crash)[0]
    assert frame.function == "null_store"
    assert frame.file is None
    assert "symbols missing" in frame.symbol_error

    assert push(fixtures, store) == 10
    symbolize(crash, store)
    frame = fault_frames(crash)[0]
    assert (frame.function, frame.file, frame.line, frame.symbol_error) == (
        "null_store", "null_write.c", 5, None
    )


def test_resolve_saved_trace_without_stack(fixtures, store):
    crash = symbolize(read_core(fixtures / "shared_library.core"), store)
    pcs = [frame.pc for frame in fault_frames(crash)]
    crash.memory.clear()
    thread, = crash.threads
    thread.frames = [Frame(pc) for pc in [*pcs, 0x123]]
    symbolize(crash, store)
    assert [frame.pc for frame in thread.frames] == [*pcs, 0x123]
    assert [frame.function for frame in thread.frames] == ["library_store", "main", "_start", None]


def test_frame_table_from_segments_when_sections_are_gone(fixtures):
    """Device images keep PT_GNU_EH_FRAME but often drop the section headers."""
    from unittest.mock import patch

    from server.symbolize import _frames_from_file

    crash = read_core(fixtures / "null_write.core")
    module = next(module for module in crash.modules if Path(module.path).name == "null_write")
    pc = next(thread for thread in crash.threads if thread.tid == crash.fault_tid).registers.pc
    with (fixtures / "null_write").open("rb") as stream:
        elf = ELFFile(stream)
        assert _frames_from_file([elf], module.base) is None  # a normal image keeps its own path
        with patch.object(ELFFile, "get_section_by_name", return_value=None):
            mapped = _frames_from_file([elf], module.base)
        assert mapped is not None
        relative = pc - mapped.bias
        assert any(entry["initial_location"] <= relative < entry["initial_location"] + entry["address_range"]
                   for entry in mapped.frames())
