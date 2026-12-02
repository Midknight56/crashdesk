# SPDX-License-Identifier: Apache-2.0
"""Persistent crash groups. Package C owns group identity and CI baselines."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import sqlite3
from sqlite3 import Connection

from .model import Crash, Frame


def signature(crash: Crash) -> str:
    """Stable key from the signal and first named application frames."""
    fault = next(thread for thread in crash.threads if thread.tid == crash.fault_tid)
    frames = fault.frames or [Frame(fault.registers.pc)]
    named = [frame for frame in frames if frame.function]
    application = [frame for frame in named if not
                   (getattr(frame, "module_path", None) or "").startswith("/proc/boot/")]
    if named:
        locations = list(dict.fromkeys(
            (PurePosixPath(frame.file or "").name, frame.function)
            for frame in (application or named)
        ))[:4]
    else:
        # A load offset survives relocation when no function name is available.
        # A PC with no module cannot identify the same location at a new address.
        modules = sorted(crash.modules, key=lambda module: module.base, reverse=True)
        locations = []
        for frame in frames[:4]:
            path = getattr(frame, "module_path", None)
            module = next((module for module in modules
                           if module.base <= frame.pc and (path is None or module.path == path)),
                          None)
            if module is not None:
                locations.append((PurePosixPath(module.path).name, frame.pc - module.base))
    identity = json.dumps([crash.signal, "named" if named else crash.arch, locations])
    return sha256(identity.encode()).hexdigest()


def record(crash: Crash, connection: Connection) -> tuple[str, bool]:
    """Add an occurrence in the caller's transaction. Return group key and novelty."""
    if not connection.in_transaction:
        raise ValueError("record requires an open transaction")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS crash_occurrences (
            id INTEGER PRIMARY KEY,
            receipt_id TEXT UNIQUE,
            group_key TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS crash_occurrences_group
        ON crash_occurrences (group_key)
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS crash_group_builds (
            group_key TEXT NOT NULL,
            build_id TEXT NOT NULL,
            PRIMARY KEY (group_key, build_id)
        )
    """)

    receipt = crash.idempotency_key
    if receipt is not None:
        existing = connection.execute(
            "SELECT group_key FROM crash_occurrences WHERE receipt_id = ?", (receipt,)
        ).fetchone()
        if existing is not None:
            return existing[0], False

    key = signature(crash)
    known = connection.execute(
        "SELECT 1 FROM crash_occurrences WHERE group_key = ? LIMIT 1", (key,)
    ).fetchone()
    connection.execute(
        "INSERT INTO crash_occurrences (receipt_id, group_key) VALUES (?, ?)", (receipt, key)
    )
    connection.executemany(
        "INSERT OR IGNORE INTO crash_group_builds (group_key, build_id) VALUES (?, ?)",
        ((key, module.build_id) for module in crash.modules if module.build_id),
    )
    return key, known is None


def baseline(database: Path) -> set[str]:
    """Read the accepted group keys without creating or updating the database."""
    try:
        database.stat()
    except FileNotFoundError:
        return set()
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        table = connection.execute("""
            SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'crash_occurrences'
        """).fetchone()
        if table is None:
            return set()
        return {row[0] for row in connection.execute(
            "SELECT DISTINCT group_key FROM crash_occurrences"
        )}
