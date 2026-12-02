# SPDX-License-Identifier: Apache-2.0
"""Render local report pages with escaped text and no external assets."""
from html import escape
import json
from pathlib import Path, PurePosixPath
import shlex
from urllib.parse import quote, urlencode

from .. import ai
from ..model import Crash, Frame, Module, Registers, Thread
from ..symbolize import SymbolFrame

CSS = """
:root { color-scheme: light; font: 15px/1.5 system-ui, sans-serif; color: #172131; background: #edf0f4 }
* { box-sizing: border-box }
body { margin: 0 }
header { background: #151e2d; color: #fff }
header div, main { max-width: 1180px; margin: auto; padding: 0 28px }
header div { display: flex; align-items: center; justify-content: space-between; min-height: 63px }
header a { color: #fff; font-size: 19px; font-weight: 750; text-decoration: none }
header span, .muted { color: #53617a }
header span { color: #c0cbdb }
main { padding-top: 24px; padding-bottom: 38px }
a { color: #234b83; text-underline-offset: 3px }
h1, h2, h3, p, pre, dl { margin: 0 }
h1 { font-size: clamp(24px, 4vw, 34px); line-height: 1.22; letter-spacing: -.025em }
h2 { font-size: 18px; margin-bottom: 10px }
h3 { font-size: 15px }
pre, code { font-family: ui-monospace, monospace }
pre { font-size: 13px; overflow: auto; max-height: 24em }
.hero { background: #fcebed; border: 1px solid #efc8cf; border-left: 5px solid #aa233a;
        border-radius: 9px; padding: 18px 22px; margin-bottom: 16px }
.hero p { color: #66303a; margin-top: 5px }
.hero h1, .hero h1 a { color: #71162b }
.hero.secondary { background: #fff; border-color: #d7dce5 }
.hero.secondary h1 a, .hero.secondary p { color: #29364c }
.chip { display: inline-block; font-size: 12px; font-weight: 700; background: #fee0e5;
        color: #851d31; padding: 2px 8px; border-radius: 12px; vertical-align: middle }
.layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(290px, 1fr); gap: 16px }
.stack { display: grid; align-content: start; gap: 14px; min-width: 0 }
.panel { border: 1px solid #d7dce5; background: #fff; border-radius: 9px; padding: 15px 18px; min-width: 0 }
.source { background: #1c2636; color: #e0e7f2; padding: 10px 0; border-radius: 6px }
.code-line { display: block; padding: 2px 12px; min-height: 23px }
.code-line span { display: inline-block; min-width: 5ch; color: #b2bed2 }
.code-line.fault { background: #64293b; color: #fff; border-left: 3px solid #f39aab; padding-left: 9px }
.source-link { display: inline-block; margin-bottom: 9px }
.thread { padding: 9px 0; border-top: 1px solid #e2e7f0 }
.thread p { color: #53617a; font-size: 13px }
.thread ol { margin: 4px 0 0; padding-left: 25px; overflow-wrap: anywhere }
details summary { cursor: pointer }
.log, .command { background: #f1f4f8; padding: 10px; border-radius: 6px; margin: 4px 0 }
.command { width: 100%; min-height: 72px; resize: vertical; border: 1px solid #d7dce5; color: inherit }
button { border: 1px solid #a5b2c9; border-radius: 6px; background: #fff; padding: 5px 10px;
         color: #1a375e; font: inherit; font-weight: 650; cursor: pointer }
.copy-status { margin-left: 7px; font-size: 13px }
.module { overflow-wrap: anywhere; padding: 4px 0 }
.guess { background: #fff8e9; border-color: #eddbb7 }
.facts { display: flex; flex-wrap: wrap; gap: 5px 20px; margin-bottom: 14px; color: #495870 }
.facts span { overflow-wrap: anywhere }
.receipts { margin: 0; padding-left: 22px; max-height: 110px; overflow: auto }
@media (max-width: 760px) {
  .layout { grid-template-columns: 1fr }
  header div, main { padding-left: 14px; padding-right: 14px }
}
"""

JS = """
const copy = document.querySelector('#copy-command');
if (copy) {
  copy.addEventListener('click', async () => {
    const command = document.querySelector('#gdb-command');
    const status = document.querySelector('#copy-status');
    try {
      await navigator.clipboard.writeText(command.value);
      status.textContent = 'Copied';
    } catch {
      command.focus();
      command.select();
      status.textContent = 'Selected. Use your copy shortcut.';
    }
  });
}
"""


def document(title, content):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} | Crash Desk</title><link rel="stylesheet" href="/report.css">
<script src="/report.js" defer></script></head>
<body><header><div><a href="/">Crash Desk</a><span>Crash reports</span></div></header>
<main>{content}</main></body></html>"""


def _crash(report):
    data = json.loads(report)
    threads = []
    for thread in data.pop("threads"):
        registers = thread["registers"]
        registers["dwarf"] = {int(reg): value for reg, value in registers["dwarf"].items()}
        threads.append(Thread(thread["tid"], Registers(**registers),
                              [SymbolFrame(**frame) for frame in thread["frames"]]))
    modules = [Module(**module) for module in data.pop("modules")]
    return Crash(**data, threads=threads, modules=modules)


def _fault(crash):
    thread = next(thread for thread in crash.threads if thread.tid == crash.fault_tid)
    frame = next((frame for frame in thread.frames if frame.file and frame.line), None)
    return thread, frame or (thread.frames[0] if thread.frames else Frame(thread.registers.pc))


def _source_name(path):
    return PurePosixPath(path.replace("\\", "/")).name


def _build_name(crash, store):
    module = next((module for module in crash.modules if module.build_id), None)
    if module is None:
        return None
    mapping = store / "builds.json"
    try:
        builds = json.loads(mapping.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return module.build_id
    value = builds.get(module.build_id) if isinstance(builds, dict) else None
    return value if isinstance(value, str) and value else module.build_id


def _hero(crash, count, build, link=None, secondary=False):
    _, frame = _fault(crash)
    title = "Null address fault" if crash.signal == 11 and crash.fault_address == 0 else f"Signal {crash.signal}"
    title += " in " + frame.function + "()" if frame.function else f" at {frame.pc:#x}"
    heading = escape(title)
    if link:
        heading = f'<a href="{escape(link)}">{heading}</a>'
    site = f"{_source_name(frame.file)} line {frame.line}" if frame.file and frame.line else "Source line unavailable"
    times = "time" if count == 1 else "times"
    since = f" since build {escape(build)}" if build else ""
    style = "hero secondary" if secondary else "hero"
    return (f'<section class="{style}"><h1>{heading}</h1>'
            f'<p>{escape(site)} · Seen {count} {times}{since}</p></section>')


def index(rows, store):
    cards = []
    for row in rows:
        link = "/groups/" + quote(row["group_key"], safe="")
        build = _build_name(_crash(row["first_report"]), store)
        cards.append(_hero(_crash(row["report"]), row["count"], build, link, secondary=bool(cards)))
    return document("Reports", "".join(cards) or '<section class="panel"><h1>No crash reports yet</h1></section>')


def _source(frame, store):
    if not frame.file or not frame.line or frame.line < 1:
        return []
    root = (store / "sources").resolve()
    parts = PurePosixPath(frame.file.replace("\\", "/")).parts
    # Try the full recorded path below the source root, then shorter suffixes.
    for offset in range(len(parts)):
        path = root.joinpath(*parts[offset:]).resolve()
        if not path.is_relative_to(root):
            continue
        try:
            if not path.is_file() or path.stat().st_size > 1024 * 1024:
                continue
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        if frame.line <= len(lines):
            start = max(0, frame.line - 4)
            return list(enumerate(lines[start:frame.line + 3], start + 1))
    return []


def _source_panel(frame, lines):
    if not lines:
        return '<section class="panel"><h2>Source context</h2><p class="muted">Source text unavailable.</p></section>'
    listing = []
    for number, line in lines:
        style = "code-line fault" if number == frame.line else "code-line"
        listing.append(f'<span class="{style}" id="line-{number}"><span>{number}</span>{escape(line)}</span>')
    code = "".join(listing)
    return (f'<section class="panel"><h2>Source context</h2>'
            f'<a class="source-link" href="#line-{frame.line}">{escape(_source_name(frame.file))}:{frame.line}</a>'
            f'<pre class="source"><code>{code}</code></pre></section>')


def _thread_panel(crash):
    threads = []
    for thread in sorted(crash.threads, key=lambda thread: thread.tid != crash.fault_tid):
        faulting = thread.tid == crash.fault_tid
        label = '<span class="chip">Faulting thread</span>' if faulting else ""
        frames = []
        for frame in thread.frames or [Frame(thread.registers.pc)]:
            name = (escape(frame.function) if frame.function
                    else escape(getattr(frame, "symbol_error", None) or "Missing symbols"))
            where = ""
            if frame.file and frame.line:
                where = f" · {escape(_source_name(frame.file))}:{frame.line}"
            frames.append(f'<li><code>{frame.pc:#x}</code> · {name}{where}</li>')
        registers = "".join(f'<li>{reg}: <code>{value:#x}</code></li>'
                            for reg, value in sorted(thread.registers.dwarf.items()))
        details = f'<details><summary>Saved registers</summary><ul>{registers}</ul></details>' if registers else ""
        threads.append(f'<div class="thread" id="thread-{thread.tid}"><h3>Thread {thread.tid} {label}</h3>'
                       f'<p>Program counter <code>{thread.registers.pc:#x}</code> · '
                       f'Stack pointer <code>{thread.registers.sp:#x}</code></p>'
                       f'<ol>{"".join(frames)}</ol>{details}</div>')
    return f'<section class="panel"><h2>Threads ({crash.thread_count})</h2>{"".join(threads)}</section>'


def _module_panel(crash):
    rows = [f'<p class="module"><code>{escape(module.path)}</code><br>'
            f'<span class="muted">Build ID</span> <code>{escape(module.build_id or "Unavailable")}</code></p>'
            for module in crash.modules]
    return '<section class="panel"><h2>Loaded modules</h2>' + ("".join(rows) or "<p>No module data.</p>") + "</section>"


def _debugger(crash, frame):
    program = "ntoaarch64-gdb" if crash.arch == "aarch64" else "ntox86_64-gdb"
    module = max((module for module in crash.modules if module.base <= frame.pc),
                 key=lambda module: module.base, default=None)
    args = [program, "-nx", "-iex", "set auto-load off"]
    if frame.file and frame.line:
        # Quote for the debugger command parser, then for the user's shell.
        location = json.dumps(f"{frame.file}:{frame.line}", ensure_ascii=False)
        args += ["-ex", f"list {location}"]
    if module:
        args += ["-se", module.path]
    command = escape(shlex.join(args))
    return ('<section class="panel"><h2>Debugger</h2>'
            '<p class="muted">Use the matching local binary. Edit its path if needed.</p>'
            f'<textarea class="command" id="gdb-command" aria-label="Gdb command" readonly>{command}</textarea>'
            '<button id="copy-command" type="button">Copy gdb command</button>'
            '<span class="copy-status" id="copy-status" role="status"></span></section>')


def _guess(crash, lines):
    excerpt = "\n".join(line for _, line in lines)
    try:
        guess = ai.explain(crash, excerpt)
    except (NotImplementedError, OSError, ValueError):
        return ""
    return (f'<aside class="panel guess"><h2>Optional guess</h2><p>{escape(guess)}</p></aside>' if guess else "")


def receipt(row):
    key = row["group_key"]
    crash = _crash(row["report"])
    url = "/groups/" + quote(key, safe="")
    exact = url + "?" + urlencode({"receipt": row["id"]}) + f"#thread-{crash.fault_tid}"
    return document("Receipt", f'<section class="panel"><h1>Receipt</h1><p><code>{escape(row["id"])}</code></p>'
                    f'<p><a href="{escape(exact)}">Open faulting thread in crash group</a></p></section>')


def report(entries, row, first_report, key, store):
    crash = _crash(row["report"])
    _, frame = _fault(crash)
    lines = _source(frame, store)
    fault_address = "Unavailable" if crash.fault_address is None else hex(crash.fault_address)
    facts = (f'<div class="facts"><span>First receipt {entries[-1]["received"]} UTC</span>'
             f'<span>Last receipt {entries[0]["received"]} UTC</span>'
             f'<span>Fault address <code>{fault_address}</code></span>'
             f'<span>Receipt <code>{escape(row["id"])}</code></span></div>')
    links = []
    for entry in entries:
        url = "/groups/" + quote(key, safe="") + "?" + urlencode({"receipt": entry["id"]})
        links.append(f'<li><a href="{escape(url)}">{escape(entry["id"])}</a></li>')
    history = f'<details class="panel"><summary>Receipts ({len(entries)})</summary><ul class="receipts">{"".join(links)}</ul></details>'
    tail = escape(crash.log_tail) or "No log text collected."
    log = f'<section class="panel"><h2>Log tail</h2><pre class="log">{tail}</pre></section>'
    build = _build_name(_crash(first_report), store)
    return document("Crash report", _hero(crash, len(entries), build) + facts +
                    f'<div class="layout"><div class="stack">{_source_panel(frame, lines)}'
                    f'{_thread_panel(crash)}{history}</div><div class="stack">{log}{_module_panel(crash)}'
                    f'{_debugger(crash, frame)}{_guess(crash, lines)}</div></div>')
