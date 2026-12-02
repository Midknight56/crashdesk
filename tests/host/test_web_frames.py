# SPDX-License-Identifier: Apache-2.0
"""Stored reports keep the symbol reader's extra frame fields."""
import json

from server.web import page


def test_stored_symbol_frames_load_and_show_the_missing_file():
    report = {
        "arch": "x86_64", "signal": 11, "thread_count": 1, "fault_tid": 1, "fault_address": 0,
        "threads": [{"tid": 1, "registers": {"pc": 4096, "sp": 8192, "dwarf": {"16": 4096}},
                     "frames": [{"pc": 4096, "function": None, "file": None, "line": None,
                                 "module_path": "/opt/app/nav",
                                 "symbol_error": "symbols missing for /opt/app/nav, build ID a17c"}]}],
        "modules": [],
    }
    crash = page._crash(json.dumps(report))
    frame = crash.threads[0].frames[0]
    assert frame.module_path == "/opt/app/nav"
    html = page._thread_panel(crash)
    assert "symbols missing for /opt/app/nav, build ID a17c" in html
