# SPDX-License-Identifier: Apache-2.0
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from server import cli, group, symbolize, web
from server.corefile import read_core
from test_web import KEY, capsule


def command(*args):
    return subprocess.run([sys.executable, "-m", "server.cli", *map(str, args)],
                          capture_output=True, text=True)


def test_ci_passes_known_reports_and_fails_new_reports(tmp_path):
    database = tmp_path / "baseline.db"
    known = tmp_path / "known.zip"
    known.write_bytes(capsule())
    assert web.ingest(known.read_bytes(), KEY, database) == (KEY, True)
    assert web.ingest(known.read_bytes(), KEY, database) == (KEY, False)
    before = database.read_bytes()
    args = ["ci", "--fail-on-new", "--database", database, "--store", tmp_path / "symbols"]
    result = command(*args, known, known)
    assert result.returncode == 0, result.stderr
    assert "Known group" in result.stdout

    new = tmp_path / "new.zip"
    new.write_bytes(capsule(crash_id="case02", variant="other"))
    for _ in range(2):
        result = command(*args, known, new)
        assert result.returncode == 1, result.stderr
        assert "New group" in result.stdout
        assert database.read_bytes() == before

    missing = tmp_path / "missing.db"
    result = command("ci", "--fail-on-new", "--database", missing, known)
    assert result.returncode == 1
    assert "New group" in result.stdout
    assert not missing.exists()


def test_serve_and_open_use_local_report_routes(tmp_path, monkeypatch, capsys):
    database, store = tmp_path / "reports.db", tmp_path / "symbols"
    called = []
    monkeypatch.setattr(web, "serve", lambda *args: called.append(args))
    assert cli.main(["serve", "--database", str(database), "--store", str(store),
                     "--port", "8123"]) == 0
    assert called == [("127.0.0.1", 8123, database, store)]
    assert cli.main(["open", "bench01:case01", "--port", "8123"]) == 0
    assert capsys.readouterr().out.strip() == "http://127.0.0.1:8123/receipts/bench01:case01"
    assert cli.main(["open", "a/b"]) == 0
    assert capsys.readouterr().out.strip() == "http://127.0.0.1:8000/groups/a%2Fb"


def test_read_and_symbols_push(tmp_path):
    fixture = os.environ.get("CRASHDESK_FIXTURES")
    if not fixture:
        pytest.skip("set CRASHDESK_FIXTURES to the foundation core directory")
    fixture_dir = Path(fixture)
    result = command("read", fixture_dir / "null_write.core")
    assert result.returncode == 0
    assert result.stdout.splitlines() == ["Signal: 11", "Threads: 1"]
    store = tmp_path / "symbols"
    result = command("symbols", "push", fixture_dir, "--store", store)
    assert result.returncode == 0, result.stderr
    assert len(list(store.glob("*/image"))) == 10

    database = tmp_path / "baseline.db"
    known = fixture_dir / "null_write.core"
    new = fixture_dir / "second_thread.core"
    crash = symbolize.symbolize(read_core(known), store)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        key, first = group.record(crash, connection)
        assert first
    args = ["ci", "--fail-on-new", "--database", database, "--store", store]
    result = command(*args, known)
    assert result.returncode == 0, result.stderr
    assert f"Known group {key}" in result.stdout
    result = command(*args, new)
    assert result.returncode == 1, result.stderr
    assert "New group" in result.stdout
