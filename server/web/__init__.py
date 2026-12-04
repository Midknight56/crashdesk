# SPDX-License-Identifier: Apache-2.0
"""Receive crash capsules and show reports through a local HTTP service."""
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .. import capsule, group, symbolize
from . import page

KEY = re.compile(r"[A-Za-z0-9_-]{1,64}:[A-Za-z0-9_-]{1,64}")
UPLOAD = "/api/v1/capsules"


class UploadError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _connect(database):
    connection = sqlite3.connect(database, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def _prepare(database):
    with closing(_connect(database)) as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS web_receipts (
                id TEXT PRIMARY KEY,
                digest BLOB NOT NULL,
                group_key TEXT NOT NULL,
                received TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                capsule BLOB NOT NULL,
                report TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS web_receipts_group ON web_receipts (group_key);
        """)


def _is_replay(connection, key, digest):
    row = connection.execute("SELECT digest FROM web_receipts WHERE id = ?", (key,)).fetchone()
    if row is None:
        return False
    if row["digest"] != digest:
        raise UploadError(HTTPStatus.CONFLICT, "Key already names different bytes")
    return True


def _record(crash, connection):
    try:
        key, _ = group.record(crash, connection)
    except NotImplementedError:
        # Before grouping is installed, match fault addresses relative to loaded modules.
        fault = next(thread for thread in crash.threads if thread.tid == crash.fault_tid)
        modules = sorted(crash.modules, key=lambda module: module.base, reverse=True)
        pcs = [frame.pc for frame in fault.frames] or [fault.registers.pc]
        locations = []
        for pc in pcs[:4]:
            module = next((module for module in modules if module.base <= pc), None)
            locations.append((module.path, pc - module.base) if module else ("", pc))
        identity = json.dumps([crash.arch, crash.signal, locations]).encode()
        key = "raw-" + sha256(identity).hexdigest()[:32]
    return key


def _ingest(body, key, database, store):
    if not key or not KEY.fullmatch(key):
        raise UploadError(HTTPStatus.BAD_REQUEST, "Invalid idempotency key")
    if len(body) > capsule.LIMIT:
        raise UploadError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Capsule exceeds size limit")
    digest = sha256(body).digest()
    with closing(_connect(database)) as connection:
        if _is_replay(connection, key, digest):
            return key, False
        try:
            with TemporaryDirectory() as work:
                path = Path(work) / "capsule.zip"
                path.write_bytes(body)
                crash = capsule.read_capsule(path)
        except ValueError as error:
            raise UploadError(HTTPStatus.BAD_REQUEST, "Invalid capsule") from error
        if key != crash.idempotency_key:
            raise UploadError(HTTPStatus.BAD_REQUEST, "Key does not match capsule")
        if store is not None:
            try:
                crash = symbolize.symbolize(crash, store)
            except NotImplementedError:
                pass
        report = asdict(replace(crash, memory=[]))
        del report["memory"]
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if _is_replay(connection, key, digest):
                return key, False
            group_key = _record(crash, connection)
            connection.execute(
                "INSERT INTO web_receipts (id, digest, group_key, capsule, report) VALUES (?, ?, ?, ?, ?)",
                (key, digest, group_key, body, json.dumps(report)),
            )
    return key, True


def ingest(body: bytes, key: str, database: Path) -> tuple[str, bool]:
    """Store a capsule and its occurrence. Return the receipt ID and first receipt flag."""
    _prepare(database)
    return _ingest(body, key, database, None)


def _group_rows(connection):
    """One row per crash group, newest group first, with its latest and first report."""
    return connection.execute("""
        SELECT latest.group_key, latest.report, summary.count, first.report AS first_report
        FROM (
            SELECT min(rowid) AS first_row, max(rowid) AS last_row, count(*) AS count
            FROM web_receipts GROUP BY group_key
        ) AS summary
        JOIN web_receipts AS latest ON latest.rowid = summary.last_row
        JOIN web_receipts AS first ON first.rowid = summary.first_row
        ORDER BY summary.first_row DESC
    """).fetchall()


def _handler(database, store):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def setup(self):
            self.request.settimeout(15)
            super().setup()

        def respond(self, status, body, media="text/html; charset=utf-8", location=None):
            data = body.encode("utf-8", errors="replace")
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'self'; script-src 'self'; "
                             "base-uri 'none'; frame-ancestors 'none'")
            if location is not None:
                self.send_header("Location", location)
            self.end_headers()
            self.wfile.write(data)

        def problem(self, status, message):
            self.respond(status, json.dumps({"error": message}), "application/json")

        def do_POST(self):
            if self.path != UPLOAD:
                self.problem(HTTPStatus.NOT_FOUND, "Unknown upload route")
                return
            try:
                if self.headers.get_content_type() != "application/zip":
                    raise UploadError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Expected application/zip")
                lengths = self.headers.get_all("Content-Length", [])
                keys = self.headers.get_all("Idempotency-Key", [])
                if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                        or not re.fullmatch(r"[0-9]{1,20}", lengths[0])):
                    raise UploadError(HTTPStatus.BAD_REQUEST, "Invalid content length")
                length = int(lengths[0])
                if length > capsule.LIMIT:
                    raise UploadError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Capsule exceeds size limit")
                if len(keys) != 1 or not KEY.fullmatch(keys[0]):
                    raise UploadError(HTTPStatus.BAD_REQUEST, "Invalid idempotency key")
                body = self.rfile.read(length)
                if len(body) != length:
                    raise UploadError(HTTPStatus.BAD_REQUEST, "Incomplete capsule")
                key, first = _ingest(body, keys[0], database, store)
            except UploadError as error:
                self.problem(error.status, str(error))
                return
            except TimeoutError:
                self.problem(HTTPStatus.REQUEST_TIMEOUT, "Upload timed out")
                return
            except (OSError, sqlite3.Error):
                self.problem(HTTPStatus.SERVICE_UNAVAILABLE, "Report storage unavailable")
                return
            self.respond(HTTPStatus.CREATED if first else HTTPStatus.OK,
                         json.dumps({"id": key}), "application/json",
                         "/receipts/" + quote(key, safe=":"))

        def do_GET(self):
            target = urlsplit(self.path)
            if target.path == "/report.css":
                self.respond(HTTPStatus.OK, page.CSS, "text/css; charset=utf-8")
                return
            if target.path == "/report.js":
                self.respond(HTTPStatus.OK, page.JS, "text/javascript; charset=utf-8")
                return
            kind, _, value = target.path.lstrip("/").partition("/")
            key = unquote(value)
            try:
                with closing(_connect(database)) as connection:
                    body = self.render(connection, kind, key, target.query)
            except sqlite3.Error:
                self.problem(HTTPStatus.SERVICE_UNAVAILABLE, "Report storage unavailable")
                return
            if body is None:
                self.problem(HTTPStatus.NOT_FOUND, "Report not found")
                return
            self.respond(HTTPStatus.OK, body)

        def render(self, connection, kind, key, query):
            if not kind and not key:
                return page.index(_group_rows(connection), store)
            if kind == "receipts":
                row = connection.execute(
                    "SELECT id, group_key, report FROM web_receipts WHERE id = ?", (key,)
                ).fetchone()
                if row is not None:
                    return page.receipt(row)
            if kind == "groups":
                entries = connection.execute("""
                    SELECT id, received FROM web_receipts
                    WHERE group_key = ? ORDER BY rowid DESC
                """, (key,)).fetchall()
                if entries:
                    try:
                        chosen = parse_qs(query, max_num_fields=32).get("receipt", [entries[0]["id"]])[0]
                    except ValueError:
                        return None
                    row = connection.execute(
                        "SELECT id, report FROM web_receipts WHERE group_key = ? AND id = ?", (key, chosen)
                    ).fetchone()
                    if row is not None:
                        first = connection.execute(
                            "SELECT report FROM web_receipts WHERE id = ?", (entries[-1]["id"],)
                        ).fetchone()
                        return page.report(entries, row, first["report"], key, store,
                                           _group_rows(connection))
            return None

    return Handler


def serve(host: str, port: int, database: Path, store: Path, *, on_ready=None) -> None:
    """Serve capsule uploads and report pages until stopped.

    Pass a SQLite file and the symbol store directory. An optional on_ready
    callback receives the bound server before it starts handling requests.
    """
    _prepare(database)
    with ThreadingHTTPServer((host, port), _handler(database, Path(store))) as server:
        if on_ready is not None:
            on_ready(server)
        server.serve_forever(poll_interval=0.1)
