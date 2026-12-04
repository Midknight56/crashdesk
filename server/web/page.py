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
:root {
  --page: #fbfbfa; --panel: #ffffff; --ink: #1a1a1a; --muted: #5c5c57;
  --crash: #d7263d; --crash-ink: #a3182b; --crash-tint: #fdeced; --link: #2b59c3;
  --code: #f4f4f2; --line: #e2e2de;
  color-scheme: light; font: 17px/1.5 system-ui, sans-serif; color: var(--ink); background: var(--page)
}
* { box-sizing: border-box }
body { margin: 0 }
body > header { background: var(--panel); color: var(--ink); border-top: 6px solid var(--crash);
         border-bottom: 1px solid var(--line) }
body > header div, main { max-width: 1840px; margin: auto; padding: 0 32px }
body > header div { display: flex; align-items: center; justify-content: space-between; min-height: 72px }
body > header a { color: var(--ink); font-size: 22px; font-weight: 800; text-decoration: none; letter-spacing: -.01em }
body > header span, .muted { color: var(--muted) }
main { padding-top: 24px; padding-bottom: 38px }
a { color: var(--link); text-underline-offset: 3px }
h1, h2, h3, p, pre, dl { margin: 0 }
h1 { font-size: clamp(24px, 4vw, 34px); line-height: 1.22; letter-spacing: -.025em }
h2 { font-size: 20px; margin-bottom: 10px }
.panel > h2 { font-size: 14px; font-weight: 800; letter-spacing: .08em; text-transform: uppercase;
              color: var(--muted); border-bottom: 1px solid var(--line); padding-bottom: 8px }
h3 { font-size: 17px }
pre, code { font-family: ui-monospace, monospace }
pre { font-size: 15px; overflow: auto; max-height: 24em }
.hero { background: var(--crash-tint); border: 1px solid #f3c3c9; border-left: 6px solid var(--crash);
        border-radius: 6px; padding: 18px 22px; margin-bottom: 16px }
.hero p { color: #5a2630; margin-top: 5px }
.hero h1, .hero h1 a { color: var(--crash-ink) }
.hero.secondary { background: var(--panel); border-color: var(--line); border-left-color: var(--line) }
.hero.secondary h1 a, .hero.secondary p { color: var(--ink) }
.chip { display: inline-block; font-size: 14px; font-weight: 700; background: var(--crash);
        color: #fff; padding: 2px 8px; border-radius: 4px; vertical-align: middle }
.desk { display: grid; grid-template-columns: clamp(270px, 18vw, 350px) minmax(0, 1fr) clamp(360px, 26vw, 500px);
        gap: 20px; align-items: stretch; min-height: calc(100vh - 150px) }
.rail { display: grid; gap: 10px; align-content: start; min-width: 0 }
.rail .hero { margin: 0; padding: 12px 14px; min-width: 0; overflow-wrap: anywhere }
.rail .hero h2 { font-size: 19px; line-height: 1.3; letter-spacing: -.01em; margin: 0 }
.rail .hero h2 a { color: inherit; text-decoration: none }
.rail .hero p { font-size: 15px }
.rail .hero.secondary { border-left-width: 6px }
.rail .hero.secondary:hover { border-left-color: var(--crash) }
.label { font-size: 14px; font-weight: 800; letter-spacing: .08em; text-transform: uppercase;
         color: var(--muted); margin: 0 0 2px }
.case { padding: 2px 0 0 }
.case h1 { margin: 2px 0 4px; font-size: clamp(26px, 2.4vw, 40px) }
.case p { color: var(--muted) }
.centre, .side { display: flex; flex-direction: column; gap: 16px; min-width: 0 }
.panel.grow { flex: 1; display: flex; flex-direction: column }
.panel.grow pre { flex: 1; max-height: none }
.stack { display: grid; align-content: start; gap: 14px; min-width: 0 }
.panel { border: 1px solid var(--line); background: var(--panel); border-radius: 6px; padding: 18px 22px; min-width: 0 }
.source { background: var(--code); color: var(--ink); padding: 10px 0; border-radius: 4px; border: 1px solid var(--line) }
.code-line { display: block; padding: 3px 12px; min-height: 28px }
.code-line span { display: inline-block; min-width: 5ch; color: var(--muted) }
.code-line.fault { background: var(--crash-tint); color: var(--ink); font-weight: 650;
                   border-left: 5px solid var(--crash); padding-left: 7px }
.code-line.fault span { color: var(--crash-ink) }
.source-link { display: inline-block; margin-bottom: 9px }
.thread { padding: 9px 0; border-top: 1px solid var(--line) }
.thread p { color: var(--muted); font-size: 16px }
.thread ol { margin: 4px 0 0; padding-left: 25px; overflow-wrap: anywhere }
details summary { cursor: pointer }
.log, .command { background: var(--code); padding: 10px; border-radius: 4px; margin: 4px 0 }
.command { width: 100%; min-height: 92px; resize: vertical; border: 1px solid var(--line); color: inherit;
           font: 15px/1.55 ui-monospace, monospace; white-space: pre-wrap }
button { border: 1px solid var(--link); border-radius: 4px; background: var(--panel); padding: 5px 10px;
         color: var(--link); font: inherit; font-weight: 650; cursor: pointer }
.copy-status { margin-left: 7px; font-size: 15px }
.module { overflow-wrap: anywhere; padding: 4px 0 }
.guess { background: #fff8e9; border-color: #eddbb7 }
.facts { display: flex; flex-wrap: wrap; gap: 5px 20px; color: #44443f; font-size: 16px }
.facts span { overflow-wrap: anywhere }
.receipts { margin: 0; padding-left: 22px; max-height: 110px; overflow: auto }
@media (max-width: 1100px) {
  .desk { grid-template-columns: 240px minmax(0, 1fr); min-height: 0 }
  .side { grid-column: 1 / -1 }
}
@media (max-width: 760px) {
  .desk { grid-template-columns: 1fr; min-height: 0 }
  body > header div, main { padding-left: 14px; padding-right: 14px }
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


def _title(crash):
    _, frame = _fault(crash)
    title = "Null address fault" if crash.signal == 11 and crash.fault_address == 0 else f"Signal {crash.signal}"
    return title + (" in " + frame.function + "()" if frame.function else f" at {frame.pc:#x}")


def _site(frame):
    return f"{_source_name(frame.file)} line {frame.line}" if frame.file and frame.line else "Source line unavailable"


def _hero(crash, count, build, link=None, secondary=False):
    _, frame = _fault(crash)
    heading = escape(_title(crash))
    if link:
        heading = f'<a href="{escape(link)}">{heading}</a>'
    site = _site(frame)
    times = "time" if count == 1 else "times"
    since = f" since build {escape(build)}" if build else ""
    style = "hero secondary" if secondary else "hero"
    return (f'<section class="{style}"><h2>{heading}</h2>'
            f'<p>{escape(site)} · Seen {count} {times}{since}</p></section>')


def _rail(rows, store, active=None):
    cards = []
    for row in rows:
        key = row["group_key"]
        build = _build_name(_crash(row["first_report"]), store)
        cards.append(_hero(_crash(row["report"]), row["count"], build, "/groups/" + quote(key, safe=""),
                           secondary=key != active))
    return f'<nav class="rail" aria-label="Crash groups"><p class="label">Crash groups ({len(rows)})</p>{"".join(cards)}</nav>'


def _case(crash, frame):
    return (f'<header class="case"><p class="label">Selected crash</p><h1>{escape(_title(crash))}</h1>'
            f'<p>{escape(_site(frame))}</p></header>')


def index(rows, store):
    rows = list(rows)
    if not rows:
        return document("Reports", '<section class="panel"><h1>No crash reports yet</h1></section>')
    crash = _crash(rows[0]["report"])
    _, frame = _fault(crash)
    lines = _source(frame, store)
    return document("Reports", f'<div class="desk">{_rail(rows, store, rows[0]["group_key"])}'
                    f'<div class="centre">{_case(crash, frame)}{_source_panel(frame, lines)}</div>'
                    f'<div class="side">{_thread_panel(crash)}{_module_panel(crash)}</div></div>')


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
        return '<section class="panel grow"><h2>Source context</h2><p class="muted">Source text unavailable.</p></section>'
    listing = []
    for number, line in lines:
        style = "code-line fault" if number == frame.line else "code-line"
        listing.append(f'<span class="{style}" id="line-{number}"><span>{number}</span>{escape(line)}</span>')
    code = "".join(listing)
    return (f'<section class="panel grow"><h2>Source context</h2>'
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


def report(entries, row, first_report, key, store, groups=()):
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
    # A crash with no recorded log text has no Log tail panel: nothing is shown in its place.
    tail = escape(crash.log_tail)
    log = f'<section class="panel"><h2>Log tail</h2><pre class="log">{tail}</pre></section>' if tail else ""
    groups = list(groups)
    if not any(group["group_key"] == key for group in groups):
        groups.append({"group_key": key, "report": row["report"], "count": len(entries),
                       "first_report": first_report})
    return document("Crash report", f'<div class="desk">{_rail(groups, store, key)}'
                    f'<div class="centre">{_case(crash, frame)}{facts}{_source_panel(frame, lines)}'
                    f'{log}{_debugger(crash, frame)}</div>'
                    f'<div class="side">{_thread_panel(crash)}{_module_panel(crash)}{history}'
                    f'{_guess(crash, lines)}</div></div>')
