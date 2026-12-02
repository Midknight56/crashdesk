# SPDX-License-Identifier: Apache-2.0
"""Command entry point. Package C adds symbols, open, serve and CI commands."""
import argparse
from pathlib import Path

from elftools.common.exceptions import ELFError

from .corefile import read_core


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="crashdesk")
    commands = parser.add_subparsers(dest="command", required=True)
    read = commands.add_parser("read", help="show the signal and thread count")
    read.add_argument("core", type=Path)
    args = parser.parse_args(argv)
    try:
        crash = read_core(args.core)
    except (OSError, ValueError, ELFError) as error:
        parser.exit(1, f"crashdesk: {error}\n")
    print(f"Signal: {crash.signal}")
    print(f"Threads: {crash.thread_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
