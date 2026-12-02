# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import sqlite3
import sys
from threading import Event, Thread
from time import monotonic, sleep
from urllib.request import urlopen

from server.symbolize import push
from server.web import serve


def host(root):
    store = root / "symbols"
    assert push(root / "samples", store) == 1
    # Reserve the service port without listening. The guest has no route to a
    # listening service at the reserved address until the test restores it.
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        port = unavailable.getsockname()[1]
        (root / "port").write_text(str(port))
        (root / "outage").touch()
        while not (root / "restore").exists():
            sleep(0.2)
    serve("127.0.0.1", port, root / "reports.sqlite", store,
          on_ready=lambda _: (root / "online").touch())


def set_link(root, up):
    with socket.socket(socket.AF_UNIX) as monitor:
        monitor.settimeout(5)
        monitor.connect(str(root / "monitor.sock"))
        with monitor.makefile("rwb") as stream:
            assert "QMP" in json.loads(stream.readline())
            for request in (
                {"execute": "qmp_capabilities"},
                {"execute": "set_link", "arguments": {"name": "net0", "up": up}},
            ):
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                reply = json.loads(stream.readline())
                while "event" in reply:
                    reply = json.loads(stream.readline())
                assert "return" in reply, reply


def outage(root):
    set_link(root, False)
    deadline = monotonic() + 3600
    (root / "link-down").touch()
    try:
        while (remaining := deadline - monotonic()) > 0:
            sleep(min(remaining, 30))
    finally:
        set_link(root, True)


def delivery_host(root):
    store = root / "symbols"
    assert push(root / "samples", store) == 1
    ready = Event()

    def origin_ready(server):
        (root / "origin").write_text(str(server.server_port))
        ready.set()

    Thread(target=serve, args=("127.0.0.1", 0, root / "reports.sqlite", store),
           kwargs={"on_ready": origin_ready}, daemon=True).start()
    assert ready.wait(10)
    original = None

    class LostReply(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal original
            self.connection.settimeout(10)
            size = int(self.headers["Content-Length"])
            key = self.headers["Idempotency-Key"]
            capsule = self.rfile.read(size)
            assert len(capsule) == size
            with closing(HTTPConnection("127.0.0.1", int((root / "origin").read_text()), timeout=10)) as conn:
                conn.request("POST", self.path, capsule, {
                    "Content-Type": self.headers["Content-Type"], "Idempotency-Key": key,
                })
                response = conn.getresponse()
                status, receipt = response.status, response.read()
            assert json.loads(receipt) == {"id": key}
            if original is None:
                assert status == 201
                original = key, capsule
                self.close_connection = True
                return
            assert status == 200 and original == (key, capsule)
            (root / "queued").write_text(key)
            (root / "replayed").touch()
            self.send_response(status)
            self.send_header("Content-Length", str(len(receipt)))
            self.end_headers()
            self.wfile.write(receipt)

    with HTTPServer(("127.0.0.1", 0), LostReply) as server:
        (root / "port").write_text(str(server.server_port))
        (root / "online").touch()
        server.serve_forever()


def verify(root):
    expected = Counter(map(int, (root / "pids").read_text().split()))
    queued = Counter((root / "queued").read_text().split())
    with closing(sqlite3.connect(root / "reports.sqlite")) as db:
        receipts = Counter(row[0] for row in db.execute("SELECT id FROM web_receipts"))
        occurrences = Counter(row[0] for row in db.execute(
            "SELECT receipt_id FROM crash_occurrences"
        ))
    received = Counter()
    for key, count in receipts.items():
        device, crash_id = key.split(":")
        assert device == "faults"
        received[int(crash_id.split("_")[1], 16)] += count
    lost = sum((expected - received).values())
    doubled = max(sum((received - expected).values()), sum((occurrences - receipts).values()))
    print(f"Application counts: {expected.total()} crashes, {receipts.total()} receipts, "
          f"{lost} lost, {doubled} doubled")
    assert not lost and not doubled
    assert receipts == occurrences
    assert not queued - receipts


def verify_delivery(root):
    verify(root)
    key = (root / "queued").read_text()
    origin = f"http://127.0.0.1:{(root / 'origin').read_text()}"
    with urlopen(f"{origin}/receipts/{key}", timeout=5) as receipt:
        page = receipt.read().decode()
    group = page.split('href="/groups/', 1)[1].split('"', 1)[0]
    with urlopen(f"{origin}/groups/{group}", timeout=5) as report:
        page = report.read().decode()
    assert all(part in page for part in (
        "null_store", "null_write.c:5", "*address = 42;", "Receipts (1)",
    ))
    print("PASS 1 receipt, 1 planted source line, 1 replay")


if __name__ == "__main__":
    action, directory = sys.argv[1:]
    {"host": host, "outage": outage, "verify": verify, "delivery-host": delivery_host,
     "verify-delivery": verify_delivery}[action](Path(directory))
