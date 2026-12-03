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
from zipfile import ZipFile

from elftools.elf.elffile import ELFFile
import pytest

from server import ai
from server.ai import explain
from server.capsule import read_capsule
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

    answer = "null_pointer. The write through <next> used address zero."
    reply["body"] = json.dumps({
        "response": json.dumps({"kind": "null_pointer", "clue": "The write through <next> used address zero."}),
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

CASES = {
    "null_pointer": ("null_write", "stack_overflow"),
    "bad_address": ("stack_overflow", "null_write"),
    "stack_overflow": ("stack_overflow", "null_write"),
    "divide_by_zero": ("divide_zero", "null_write"),
    "abort": ("abort_call", "divide_zero"),
    "bad_free": ("bad_free", "divide_zero"),
    "uncaught_exception": ("cpp_throw", "divide_zero"),
    "signal_sent": ("kill_signal", "null_write"),
    "other": ("abort_call", "null_write"),
}


@pytest.fixture(scope="module")
def sample_cores(tmp_path_factory):
    path = os.environ.get("CRASHDESK_FIXTURES")
    if not path:
        pytest.skip("set CRASHDESK_FIXTURES to the shared core directory")
    fixtures = Path(path)
    store = tmp_path_factory.mktemp("note_symbols")
    assert push(fixtures, store) == 10
    return fixtures, store


def test_fixed_kinds():
    assert set(ai.KINDS) == set(CASES)


@pytest.mark.parametrize(("kind", "names"), CASES.items())
def test_checker_on_saved_cores(sample_cores, kind, names):
    fixtures, store = sample_cores
    for name, expected in zip(names, (True, False)):
        crash = symbolize(read_core(fixtures / f"{name}.core"), store)
        ok, reason = ai.check_guess(crash, kind)
        assert ok is expected, (name, kind, reason)
        assert isinstance(reason, str) and reason


def test_wrong_reply_keeps_page_plain(sample_cores, local_provider, monkeypatch, tmp_path):
    fixtures, store = sample_cores
    crash = symbolize(read_core(fixtures / "null_write.core"), store)
    plain = render(crash, tmp_path)
    received, reply = local_provider
    reply["body"] = provider_reply("divide_by_zero", "The divisor was zero.")
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", "fixture")
    page = render(crash, tmp_path)
    assert len(received) == 1
    assert "Optional guess" not in page
    assert page == plain


def provider_reply(kind, clue):
    return json.dumps({
        "response": json.dumps({"kind": kind, "clue": clue}),
        "done": True,
    }).encode()


def source_excerpt(crash):
    fault = next(thread for thread in crash.threads if thread.tid == crash.fault_tid)
    frame = next(frame for frame in fault.frames if frame.file and frame.line)
    lines = (SAMPLE_DIR / Path(frame.file).name).read_text().splitlines()
    return "\n".join(lines[max(0, frame.line - 4):frame.line + 3])


@pytest.mark.parametrize("name", ("kill_signal", "divide_zero"))
def test_hidden_request_has_only_source_and_call_names(sample_cores, local_provider, monkeypatch, name):
    fixtures, store = sample_cores
    crash = symbolize(read_core(fixtures / f"{name}.core"), store)
    excerpt = source_excerpt(crash)
    address = hex(crash.fault_address) if crash.fault_address is not None else None
    excerpt += f"\n/* signal {crash.signal} {address or ''} */"
    received, reply = local_provider
    reply["body"] = provider_reply("other", "A call stopped the program.")
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", "fixture")

    ai.request_guess(crash, excerpt, level="hidden")

    prompt = received[0][1]["prompt"]
    evidence = json.loads(prompt)
    assert set(evidence) == {"source", "calls"}
    assert "SIG" not in prompt and "signal" not in prompt.lower()
    assert not re.search(rf"\b{crash.signal}\b", prompt)
    if address is not None:
        assert address not in prompt
    assert ("getpid()" if name == "kill_signal" else "numerator / denominator") in evidence["source"]
    assert ("send_quit" if name == "kill_signal" else "divide_sample") in evidence["calls"]


@pytest.mark.parametrize(("name", "kind"), (("kill_signal", "signal_sent"), ("stack_overflow", "stack_overflow")))
def test_capsule_keeps_checker_facts(sample_cores, tmp_path, name, kind):
    fixtures, _ = sample_cores
    path = fixtures / f"{name}.core"
    raw = read_core(path)
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        notes = b"".join(segment.data() for segment in elf.iter_segments(type="PT_NOTE"))
    capsule_path = tmp_path / "sample.zip"
    with ZipFile(capsule_path, "w") as capsule:
        capsule.writestr("notes.bin", notes)
        capsule.writestr("meta.json", json.dumps({
            "version": "0.1", "mode": "trace", "arch": raw.arch,
            "device_id": "fixture", "crash_id": name, "stacks": [],
        }))
        capsule.writestr("modules.json", "[]")
        capsule.writestr("log.txt", "")
    saved = read_capsule(capsule_path)
    assert saved.signal_code == raw.signal_code and raw.signal_code is not None
    assert (saved.stack_low, saved.stack_high) == (raw.stack_low, raw.stack_high)
    assert raw.stack_low < raw.stack_high
    assert ai.check_guess(saved, kind) == ai.check_guess(raw, kind)
    assert ai.check_guess(saved, kind)[0]


def test_unknown_facts_do_not_reject_legacy_report(crash):
    crash.signal = 3
    crash.fault_address = None
    assert ai.check_guess(crash, "signal_sent")[0]
    crash.signal = 11
    assert ai.check_guess(crash, "null_pointer")[0]
    crash.fault_address = 0x10000
    assert ai.check_guess(crash, "stack_overflow")[0]


def test_local_model_crashers(sample_cores, monkeypatch):
    model = os.environ.get("CRASHDESK_TEST_MODEL")
    if not model:
        pytest.skip("set CRASHDESK_TEST_MODEL to score a running local model")
    monkeypatch.setenv("CRASHDESK_LOCAL_MODEL", model)
    monkeypatch.setenv("CRASHDESK_LOCAL_PORT", os.environ.get("CRASHDESK_TEST_PORT", "11434"))
    fixtures, store = sample_cores
    samples = json.loads((SAMPLE_DIR / "expected.json").read_text())
    assert len(samples) == 9
    missing = []
    for level in ("full", "hidden"):
        right = rejected = 0
        for sample in samples:
            name = sample["name"]
            planted = sample["kind"]
            crash = symbolize(read_core(fixtures / f"{name}.core"), store)
            guess = ai.request_guess(crash, source_excerpt(crash), level=level)
            kind = guess[0] if guess else None
            accepted = kind is not None and ai.check_guess(crash, kind)[0]
            if guess is None:
                missing.append((level, name))
            rejected += guess is not None and not accepted
            right += kind == planted
            verdict = "accepted" if accepted else "rejected" if guess else "no reply"
            print(f"{name} {level}: {kind or 'no kind'}, {verdict}, planted {planted}")
        print(f"{level.title()}: inferred right {right}/{len(samples)}, checker rejected {rejected}")
    assert not missing, f"No valid reply for {missing}"
