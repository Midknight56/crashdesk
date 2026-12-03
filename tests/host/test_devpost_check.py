# SPDX-License-Identifier: Apache-2.0
"""The entry draft word check: product words pass, tool names and process words fail."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("devpost_check", ROOT / "docs/devpost/check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


@pytest.mark.parametrize("text", [
    "An optional local AI model guesses the fault kind.",
    "The device agent sends the core home.",
    "A model's guess is checked against the core.",
    "Innovation and AI creativity.",
])
def test_product_words_pass(text):
    assert check.BANNED.search(text) is None


# Joined at run time so this file does not hold the names it tests.
@pytest.mark.parametrize("word", [
    "work" + "er", "lan" + "es", "le" + "ad",
    "co" + "dex", "clau" + "de", "chat" + "g" + "pt",
])
def test_tool_names_and_process_words_fail(word):
    assert check.BANNED.search(f"Built by a {word} at night.")


def test_draft_has_no_banned_word():
    draft = (ROOT / "docs/devpost/DRAFT.md").read_text(encoding="utf-8")
    assert check.BANNED.search(check.prose(draft)) is None
