# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from contextlib import closing
import os
from pathlib import Path
import sqlite3

import pytest

from server.corefile import read_core
from server.group import record, signature
from server.model import Crash, Module, Registers, Thread
from server.symbolize import SymbolFrame, push, symbolize


def report(receipt, base=0x1000, build="abcd", function="run"):
    frames = [
        SymbolFrame(0x9200, "raise_signal", "signal.c", 12, "/proc/boot/libc.so.6"),
        SymbolFrame(base + 0x40, function, "/build/src/app.c", 8, "/tmp/app"),
    ]
    return Crash("x86_64", 11, 1, 1, None,
                 [Thread(1, Registers(frames[0].pc, 0), frames)],
                 [Module("/tmp/app", base, build),
                  Module("/proc/boot/libc.so.6", 0x9000, "ccdd")],
                 device_id="device", crash_id=receipt)


def test_signature_prefers_application_frames_and_survives_a_rebuild():
    before = report("first")
    after = report("second", base=0x2000, build="ef01")
    runtime, app = after.threads[0].frames
    runtime.function = "send_signal"
    app.pc += 12
    app.file = "/other/checkout/src/app.c"
    app.module_path = "/opt/app"
    app.line += 4
    assert signature(before) == signature(after)
    assert signature(before) != signature(report("third", function="other"))
    after.signal = 6
    assert signature(before) != signature(after)


def test_record_preserves_receipt_order_builds_and_replays(tmp_path):
    database = tmp_path / "groups.db"
    with closing(sqlite3.connect(database)) as writer, closing(sqlite3.connect(database)) as reader:
        writer.execute("BEGIN IMMEDIATE")
        first = report("z")
        key, new = record(first, writer)
        assert new
        assert reader.execute("SELECT name FROM sqlite_master WHERE name = 'crash_occurrences'").fetchone() is None
        writer.rollback()

        writer.execute("BEGIN IMMEDIATE")
        assert record(first, writer) == (key, True)
        second = report("a", build="ef01")
        assert record(second, writer) == (key, False)
        assert record(first, writer) == (key, False)
        assert record(report("z", function="other"), writer) == (key, False)
        writer.commit()
        assert reader.execute("""
            SELECT receipt_id FROM crash_occurrences WHERE group_key = ? ORDER BY id
        """, (key,)).fetchall() == [("device:z",), ("device:a",)]
        assert reader.execute("""
            SELECT build_id FROM crash_group_builds WHERE group_key = ? ORDER BY build_id
        """, (key,)).fetchall() == [("abcd",), ("ccdd",), ("ef01",)]


@pytest.mark.parametrize("total", [9, 50])
def test_captures_make_nine_groups(tmp_path, total):
    fixture = os.environ.get("CRASHDESK_FIXTURES")
    if not fixture:
        pytest.skip("set CRASHDESK_FIXTURES to the foundation core directory")
    fixture_dir = Path(fixture)
    originals = sorted(fixture_dir.glob("*.core"))
    assert len(originals) == 9
    extras = []
    if total == 50:
        captures = os.environ.get("CRASHDESK_GROUP_CAPTURES")
        if not captures:
            pytest.skip("set CRASHDESK_GROUP_CAPTURES to the fresh capture batches")
        extras = sorted(Path(captures).glob("*/*.core"))
        assert len(extras) == 41
        assert set(path.name for path in extras) == set(path.name for path in originals)

    store = tmp_path / "symbols"
    counts = Counter()
    keys_by_sample = {}
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("BEGIN IMMEDIATE")
        for directory in dict.fromkeys(path.parent for path in originals + extras):
            push(directory, store)
        for index, path in enumerate(originals + extras):
            crash = symbolize(read_core(path), store)
            crash.device_id, crash.crash_id = "capture", str(index)
            key, new = record(crash, connection)
            assert new == (path.name not in keys_by_sample)
            assert keys_by_sample.setdefault(path.name, key) == key
            counts[key] += 1
        assert len(counts) == 9 and sum(counts.values()) == total
        assert connection.execute("SELECT count(*) FROM crash_occurrences").fetchone() == (total,)
