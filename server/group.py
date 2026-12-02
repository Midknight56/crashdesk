# SPDX-License-Identifier: Apache-2.0
"""Persistent crash groups. Package C owns group identity and CI baselines."""
from sqlite3 import Connection

from .model import Crash


def signature(crash: Crash) -> str:
    """Stable key from the signal and first named application frames."""
    raise NotImplementedError


def record(crash: Crash, connection: Connection) -> tuple[str, bool]:
    """Add an occurrence in the caller's transaction. Return group key and novelty."""
    raise NotImplementedError
