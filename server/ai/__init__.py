# SPDX-License-Identifier: Apache-2.0
"""Optional explanation. Package H keeps guesses apart from observed frames."""
from ..model import Crash


def explain(crash: Crash, source_excerpt: str) -> str | None:
    """Return a labelled guess, or None if no provider is configured."""
    raise NotImplementedError
