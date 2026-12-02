# SPDX-License-Identifier: Apache-2.0
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
from threading import Barrier, Event, Thread
from zipfile import ZipFile

import pytest

from server import ai, group, symbolize, web
from server.model import Frame

FIXTURES = Path(__file__).parent / "fixtures" / "web"
KEY = "bench01:case01"
UPLOAD = "/api/v1/capsules"


def note(kind, data):
    return struct.pack("<III", 4, len(data), kind) + b"QNX\0" + data + bytes(-len(data) % 4)


def capsule(crash_id="case01", tail=None, variant="route"):
    demo = json.loads((FIXTURES / "report.json").read_text(encoding="utf-8"))
    info = bytearray(108)
    struct.pack_into("<I", info, 104, 2)
    statuses = []
    for tid, pc, reason in [(3, 0x1100, 0), (7, 0x1200 if variant == "route" else 0x1500, 1)]:
        status = bytearray(240)
        struct.pack_into("<I", status, 4, tid)
        struct.pack_into("<H", status, 12, reason)
        struct.pack_into("<QQ", status, 16, pc, 0xA000)
        if reason:
            struct.pack_into("<ii", status, 200, 11, 1)
            struct.pack_into("<Q", status, 232, 0)
        statuses.append(note(8, status))
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("meta.json", json.dumps({
            "version": "0.1", "device_id": "bench01", "crash_id": crash_id,
            "arch": "x86_64", "mode": "full", "stacks": [],
        }))
        archive.writestr("notes.bin", note(7, info) + b"".join(statuses))
        archive.writestr("modules.json", json.dumps(demo["modules"]))
        archive.writestr("log.txt", demo["log"] if tail is None else tail)
    return stream.getvalue()


@pytest.fixture
def demo_integrations(monkeypatch):
    demo = json.loads((FIXTURES / "report.json").read_text(encoding="utf-8"))
    frames = {int(pc, 16): Frame(int(pc, 16), *fields) for pc, fields in demo["frames"].items()}

    def symbolize_fixture(crash, store):
        assert store == FIXTURES
        for thread in crash.threads:
            pc = thread.registers.pc
            thread.frames = [frames.get(pc, Frame(pc))]
        return crash

    def record_fixture(crash, connection):
        assert connection.in_transaction
        frame = next(t.frames[0] for t in crash.threads if t.tid == crash.fault_tid)
        connection.execute("CREATE TABLE IF NOT EXISTS counted (key TEXT PRIMARY KEY, grp TEXT)")
        seen = connection.execute("SELECT 1 FROM counted WHERE grp = ?", (frame.function,)).fetchone()
        connection.execute("INSERT INTO counted VALUES (?, ?)", (crash.idempotency_key, frame.function))
        return frame.function, seen is None

    monkeypatch.setattr(symbolize, "symbolize", symbolize_fixture)
    monkeypatch.setattr(group, "record", record_fixture)
    monkeypatch.setattr(ai, "explain", lambda crash, excerpt: demo["guess"] if "next->" in excerpt else None)


@contextmanager
def running(database):
    ready = Event()
    state = {}

    def on_ready(server):
        state["server"] = server
        ready.set()

    def start():
        try:
            web.serve("127.0.0.1", 0, database, FIXTURES, on_ready=on_ready)
        except Exception as error:
            state["error"] = error
            ready.set()

    thread = Thread(target=start, daemon=True)
    thread.start()
    assert ready.wait(5), "server did not start"
    if "error" in state:
        raise state["error"]
    server = state["server"]
    try:
        yield server.server_port
    finally:
        server.shutdown()
        thread.join(5)
        assert not thread.is_alive()


def request(port, method, path, body=None, headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode()
    finally:
        connection.close()


def upload(port, body, key=KEY, media="application/zip"):
    return request(port, "POST", UPLOAD, body, {"Content-Type": media, "Idempotency-Key": key})


def test_receipt_links_to_group_thread_and_source_after_restart(tmp_path, demo_integrations):
    database = tmp_path / "web.db"
    body = capsule()
    with running(database) as port:
        status, headers, response = upload(port, body)
        assert status == 201
        assert json.loads(response) == {"id": KEY}
    with running(database) as port:
        status, replay_headers, replay = upload(port, body)
        assert (status, replay) == (200, response)
        assert replay_headers["Location"] == headers["Location"]
        status, _, receipt = request(port, "GET", headers["Location"])
        assert status == 200
        assert 'href="/groups/route_update?receipt=bench01%3Acase01#thread-7"' in receipt
        status, _, page = request(port, "GET", "/groups/route_update?receipt=bench01%3Acase01")
        assert status == 200
        assert "Null address fault in route_update()" in page
        assert "nav.c line 212" in page and 'id="line-212"' in page
        assert "next-&gt;speed" in page
        assert 'id="thread-7"' in page and 'id="thread-3"' in page
        assert "Faulting thread" in page and "0x1100" in page
        assert "Build ID" in page and "a17c9e02" in page and "Missing symbols" in page
        assert "&lt;route&gt;" in page
        assert "Copy gdb command" in page and "ntox86_64-gdb" in page
        assert "Optional guess" in page and "Route allocation may have returned null." in page
        assert "Seen 1 time" in page
        status, _, home = request(port, "GET", "/")
        assert status == 200 and 'href="/groups/route_update"' in home
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT * FROM counted").fetchall() == [(KEY, "route_update")]


def test_simultaneous_uploads_and_conflicting_key(tmp_path, demo_integrations):
    database = tmp_path / "web.db"
    body = capsule()
    barrier = Barrier(6)
    with running(database) as port, ThreadPoolExecutor(6) as pool:
        def send(index):
            barrier.wait(5)
            return upload(port, body if index < 5 else capsule(tail="edited"))

        results = list(pool.map(send, range(6)))
        assert sorted(status for status, _, _ in results) in (
            [200, 200, 200, 200, 201, 409], [201, 409, 409, 409, 409, 409],
        )
        accepted = [(headers["Location"], payload) for status, headers, payload in results if status < 300]
        assert len(set(accepted)) == 1
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM counted").fetchone() == (1,)


def test_invalid_input_leaves_key_available(tmp_path, demo_integrations):
    database = tmp_path / "web.db"
    body = capsule()
    with running(database) as port:
        assert upload(port, b"invalid")[0] == 400
        assert upload(port, body, "bench01:wrong")[0] == 400
        assert upload(port, body, "")[0] == 400
        assert upload(port, body, media="text/plain")[0] == 415
        assert request(port, "POST", UPLOAD, b"", {
            "Content-Type": "application/zip", "Idempotency-Key": KEY,
            "Content-Length": str(16 * 1024 * 1024 + 1),
        })[0] == 413
        assert upload(port, body)[0] == 201


def test_ingest_without_optional_integrations(tmp_path):
    database = tmp_path / "web.db"
    body = capsule()
    assert web.ingest(body, KEY, database) == (KEY, True)
    assert web.ingest(body, KEY, database) == (KEY, False)
    with running(database) as port:
        status, headers, _ = upload(port, body)
        assert status == 200
        assert "Optional guess" not in request(port, "GET", headers["Location"])[2]


def test_receipt_rolls_back_with_occurrence(tmp_path, demo_integrations, monkeypatch):
    original_record = group.record

    def interrupted(crash, connection):
        original_record(crash, connection)
        raise sqlite3.OperationalError("interrupted")

    database = tmp_path / "web.db"
    body = capsule()
    with running(database) as port:
        monkeypatch.setattr(group, "record", interrupted)
        assert upload(port, body)[0] == 503
        assert request(port, "GET", "/receipts/" + KEY)[0] == 404
        monkeypatch.setattr(group, "record", original_record)
        assert upload(port, body)[0] == 201
        assert upload(port, body)[0] == 200


@pytest.mark.skipif(not os.environ.get("CRASHDESK_SCREENSHOT_BROWSER"), reason="headless capture not requested")
def test_capture_report_page(tmp_path, demo_integrations):
    target = Path(__file__).resolve().parents[2] / "evidence" / "packages" / "9-F-page.png"
    target.parent.mkdir(exist_ok=True)
    with running(tmp_path / "film.db") as port:
        for index in range(1, 15):
            crash_id = f"case{index:02}"
            assert upload(port, capsule(crash_id), f"bench01:{crash_id}")[0] == 201
        assert upload(port, capsule("case15", variant="rebuild"), "bench01:case15")[0] == 201
        status, _, html = request(port, "GET", "/groups/route_update")
        assert status == 200
        assert "Seen 14 times since build 0.7" in html
        subprocess.run([
            os.environ["CRASHDESK_SCREENSHOT_BROWSER"], "--headless", "--disable-gpu",
            "--no-sandbox", "--mute-audio", "--disable-background-networking",
            f"--user-data-dir={tmp_path / 'browser'}", "--window-size=1240,1000",
            f"--screenshot={target}", f"http://127.0.0.1:{port}/groups/route_update",
        ], capture_output=True, check=True, timeout=40)
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
