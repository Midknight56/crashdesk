# SPDX-License-Identifier: Apache-2.0
"""Symbol store and stack reader. Package B implements both operations."""
from pathlib import Path

from ..model import Crash


def push(build_dir: Path, store: Path) -> int:
    """Index debug files by ELF build ID. Return the count added."""
    raise NotImplementedError


def symbolize(crash: Crash, store: Path) -> Crash:
    """Fill frames in fault to caller order. Preserve PCs when symbols are missing."""
    raise NotImplementedError
