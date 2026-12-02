# SPDX-License-Identifier: Apache-2.0
"""Read reports, serve them locally and check incoming crashes."""
import argparse
from pathlib import Path
import sqlite3
from urllib.parse import quote

from elftools.common.exceptions import ELFError

from . import capsule, group, symbolize, web
from .corefile import read_core

DATABASE = Path("crashdesk.db")
STORE = Path("symbols")
HOST = "127.0.0.1"
PORT = 8000


def _check(args):
    known = group.baseline(args.database)
    new = False
    for report in args.reports:
        reader = capsule.read_capsule if report.suffix.lower() == ".zip" else read_core
        crash = symbolize.symbolize(reader(report), args.store)
        key = group.signature(crash)
        if key in known:
            print(f"Known group {key} {report}")
        else:
            print(f"New group {key} {report}")
            new = True
    return int(args.fail_on_new and new)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="crashdesk")
    commands = parser.add_subparsers(dest="command", required=True)
    read = commands.add_parser("read", help="show the signal and thread count")
    read.add_argument("core", type=Path)

    symbols = commands.add_parser("symbols", help="manage local symbol files")
    symbol_commands = symbols.add_subparsers(dest="symbol_command", required=True)
    push = symbol_commands.add_parser("push", help="index build files")
    push.add_argument("build_dir", type=Path)
    push.add_argument("--store", type=Path, default=STORE)

    serve = commands.add_parser("serve", help="receive capsules and show reports")
    serve.add_argument("--host", default=HOST)
    serve.add_argument("--port", type=int, default=PORT)
    serve.add_argument("--database", type=Path, default=DATABASE)
    serve.add_argument("--store", type=Path, default=STORE)

    open_report = commands.add_parser("open", help="print the local link for a receipt or group")
    open_report.add_argument("id")
    open_report.add_argument("--port", type=int, default=PORT)

    ci = commands.add_parser("ci", help="check cores or capsule ZIP files against saved groups")
    ci.add_argument("--fail-on-new", action="store_true", help="return exit code 1 for a new group")
    ci.add_argument("--database", type=Path, default=DATABASE)
    ci.add_argument("--store", type=Path, default=STORE)
    ci.add_argument("reports", type=Path, nargs="+")

    args = parser.parse_args(argv)
    try:
        if args.command == "read":
            crash = read_core(args.core)
            print(f"Signal: {crash.signal}")
            print(f"Threads: {crash.thread_count}")
        elif args.command == "symbols":
            count = symbolize.push(args.build_dir, args.store)
            print(f"Indexed {count} symbol file(s)")
        elif args.command == "serve":
            web.serve(args.host, args.port, args.database, args.store)
        elif args.command == "open":
            kind = "receipts" if web.KEY.fullmatch(args.id) else "groups"
            print(f"http://{HOST}:{args.port}/{kind}/{quote(args.id, safe=':')}")
        elif args.command == "ci":
            return _check(args)
    except (OSError, ValueError, ELFError, sqlite3.Error) as error:
        parser.exit(1, f"crashdesk: {error}\n")
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
