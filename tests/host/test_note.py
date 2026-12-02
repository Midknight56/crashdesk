# SPDX-License-Identifier: Apache-2.0
from dataclasses import asdict
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
from socket import socket
from threading import Thread

import pytest

from server.ai import explain
from server.corefile import read_core
from server.model import Crash, Frame, Memory, Module, Registers
from server.model import Thread as CrashThread
from server.symbolize import push, symbolize
from server.web.page import report


@pytest.fixture(autouse=True)
def model_off(monkeypatch):
    monkeypatch.delenv("CRASHDESK_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("CRASHDESK_LOCAL_PORT", raising=False)


@pytest.fixture
def crash():
    return Crash(
        "x86_64", 11, 2, 7, 0,
        [
            CrashThread(3, Registers(0x1000, 0x2000), [Frame(0x1000, "idle")]),
            CrashThread(7, Registers(0x1234, 0x3000, {0: 0}),
                        [Frame(0x1234, "update", "nav.c", 2), Frame(0x1337, "main")]),
        ],
        modules=[Module("/bin/nav", 0x1000, "abc")],
        memory=[Memory(0x3000, b"private stack")],
        log_tail="private <log>", device_id="private-device", crash_id="private-crash",
    )


@pytest.fixture
def local_provider(monkeypatch):
    received = []
    reply = {"body": b"", "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(reply["status"])
            self.send_header("Content-Length", str(len(reply["body"])))
            self.end_headers()
            self.wfile.write(reply["body"])

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv("CRASHDESK_LOCAL_PORT", str(server.server_port))
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield received, reply
        finally:
            server.shutdown()
            thread.join()


def render(crash, store):
    data = asdict(crash)
    data.pop("memory")
    row = {"report": json.dumps(data), "id": "receipt", "received": "2026-12-02"}
    return report([row], row, row["report"], "sample", store)


def test_optional_guess_keeps_page_and_crash_facts(crash, local_provider, monkeypatch, tmp_path):
    received, reply = local_provider
    source = tmp_path / "sources"
    source.mkdir()
    excerpt = "void update(int *next) {\n    *next = 42;\n}"
    (source / "nav.c").write_text(excerpt)
    facts = asdict(crash)

    assert explain(crash, excerpt) is None
    plain = render(crash, tmp_path)
    assert received == []
    for marker in ("Source context", "Faulting thread", "Saved registers", "0x1337", "private &lt;log&gt;"):
        assert marker in plain

    answer = "Null pointer write. The write through <next> used address zero."
    reply["body"] = json.dumps({
        "response": json.dumps({"kind": "Null pointer write", "clue": "The write through <next> used address zero."}),
        "done": True,
    }).encode()
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", "fixture")
    with_guess = render(crash, tmp_path)
    aside = f'<aside class="panel guess"><h2>Optional guess</h2><p>Guess: {escape(answer)}</p></aside>'
    assert with_guess.count(aside) == 1
    assert with_guess.replace(aside, "", 1) == plain
    assert explain(crash, excerpt) == f"Guess: {answer}"
    assert asdict(crash) == facts

    path, request = received[0]
    assert path == "/api/generate"
    assert request["model"] == "fixture"
    assert request["stream"] is False
    prompt = request["prompt"]
    for marker in ("nav.c", "update", "main", "*next = 42"):
        assert marker in prompt
    assert "private" not in prompt


@pytest.mark.parametrize(("status", "body"), [
    (503, b""), (200, b"{"), (200, b'{"response": []}'),
    (200, b'{"response": "  ", "done": true}'),
    (200, b'{"response": "partial", "done": false}'),
    (200, b'{"response": "partial", "done": true, "done_reason": "length"}'),
    (200, b'{"response": "{\\"kind\\":\\"unsure\\",\\"clue\\":\\"\\\\ud800\\"}", "done": true}'),
    (200, b" " * 65537),
])
def test_bad_provider_reply_leaves_report_open(crash, local_provider, monkeypatch, tmp_path, status, body):
    _, reply = local_provider
    plain = render(crash, tmp_path)
    reply.update(status=status, body=body)
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", "fixture")
    assert explain(crash, "") is None
    assert render(crash, tmp_path) == plain


def test_invalid_port_is_ignored(crash, monkeypatch):
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", "fixture")
    monkeypatch.setenv("CRASHDESK_LOCAL_PORT", "https://example.invalid")
    assert explain(crash, "") is None


def test_unavailable_provider_leaves_report_open(crash, monkeypatch, tmp_path):
    plain = render(crash, tmp_path)
    with socket() as closed:
        closed.bind(("127.0.0.1", 0))
        monkeypatch.setenv("CRASHDESK_LOCAL_PORT", str(closed.getsockname()[1]))
        monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", "fixture")
        assert render(crash, tmp_path) == plain


SAMPLE_DIR = Path(__file__).resolve().parents[2] / "samples/crashers"
FAULT_WORDS = {
    "null_write": r"\bnull (?:pointer|dereferenc\w*)\b",
    "stack_overflow": r"\bstack overflow\b|\bstack exhaustion\b",
    "abort_call": r"\babort\b",
    "bad_free": r"\binvalid (?:free|(?:memory )?deallocation)\b|\bfree\b.{0,70}\b(?:non.heap|unallocated|invalid|address 1)\b",
    "divide_zero": r"\bdivis(?:ion|or) by zero\b|\bdivid\w* by zero\b|\bzero divisor\b",
    "second_thread": r"\bnull (?:pointer|dereferenc\w*)\b",
    "shared_library": r"\bnull (?:pointer|dereferenc\w*)\b",
    "cpp_throw": r"\b(?:uncaught|unhandled)\b.{0,30}\bexception\b",
    "kill_signal": r"\b(?:SIGQUIT|signal 3)\b",
}


def test_local_model_crashers(tmp_path, monkeypatch):
    model = os.environ.get("CRASHDESK_TEST_MODEL")
    if not model:
        pytest.skip("set CRASHDESK_TEST_MODEL to score a running local model")
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", model)
    monkeypatch.setenv("CRASHDESK_LOCAL_PORT", os.environ.get("CRASHDESK_TEST_PORT", "11434"))
    fixtures = Path(os.environ["CRASHDESK_FIXTURES"])
    store = tmp_path / "symbols"
    assert push(fixtures, store) == 10
    samples = json.loads((SAMPLE_DIR / "expected.json").read_text())
    missed = []
    for sample in samples:
        name = sample["name"]
        crash = symbolize(read_core(fixtures / f"{name}.core"), store)
        fault, = (thread for thread in crash.threads if thread.tid == crash.fault_tid)
        frame = next(frame for frame in fault.frames if frame.file and frame.line)
        lines = (SAMPLE_DIR / Path(frame.file).name).read_text().splitlines()
        excerpt = "\n".join(lines[max(0, frame.line - 4):frame.line + 3])
        note = explain(crash, excerpt)
        print(f"{name}: {note}")
        diagnosis = note.removeprefix("Guess: ") if note else ""
        kind = diagnosis.split(". ", 1)[0]
        matched = re.search(FAULT_WORDS[name], kind, re.IGNORECASE)
        # A named self signal can be split across the kind and its supporting clause.
        if name == "kill_signal" and not matched:
            matched = re.search(r"^signal (?:delivery|sent)\b.*\bsends\b.*\bSIGQUIT\b.*\bitself\b",
                                diagnosis, re.IGNORECASE)
        if not matched:
            missed.append(name)
    assert len(samples) == len(FAULT_WORDS) == 9
    print(f"Fault kinds matched: {len(samples) - len(missed)}/{len(samples)}")
    assert not missed
