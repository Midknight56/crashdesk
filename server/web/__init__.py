# SPDX-License-Identifier: Apache-2.0
"""HTTP upload and group views. Package F implements the capsule wire contract."""
from pathlib import Path


def ingest(body: bytes, key: str, database: Path) -> tuple[str, bool]:
    """Durably accept a capsule. Return its receipt and whether it was first seen."""
    raise NotImplementedError


def serve(host: str, port: int, database: Path, store: Path) -> None:
    """Serve the upload route and group pages until stopped."""
    raise NotImplementedError
