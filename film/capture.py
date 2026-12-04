"""Drive the live report views and record real command output."""
from contextlib import closing
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time


GUEST_DIR = "/tmp/crashdesk-film"


def serve(work):
    from server.web import serve as run_server

    def ready(server):
        pending = work / "port.pending"
        pending.write_text(str(server.server_port))
        pending.rename(work / "port")

    run_server("127.0.0.1", 0, work / "reports.db", work / "symbols", on_ready=ready)


def recorded(folder, name, command, cwd=None):
    subprocess.run([
        "script", "-qef", "-m", "classic", "-O", folder / f"{name}.log",
        "-T", folder / f"{name}.time", "-c", shlex.join(command),
    ], cwd=cwd, check=True, stdout=subprocess.DEVNULL)
    return (folder / f"{name}.log").read_text(errors="replace")


def browser_path():
    configured = os.environ.get("FILM_BROWSER")
    choices = [configured] if configured else [
        shutil.which("google-chrome"), shutil.which("chromium"),
        *sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux*/chrome"),
                reverse=True),
    ]
    for candidate in filter(None, choices):
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise ValueError("Install a Linux browser or set FILM_BROWSER to its executable")


def index(page, url, counts, shot):
    page.goto(url, wait_until="load", timeout=10000)
    heroes = page.locator("section.hero")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        lines = heroes.all_inner_texts()
        matches = [re.search(r"\bSeen (\d+) times?\b", line) for line in lines]
        if any(match is None for match in matches):
            raise ValueError("missing count in report list")
        observed = [int(match[1]) for match in matches]
        if observed == counts:
            if not counts and not page.get_by_text("No crash reports yet").is_visible():
                raise ValueError("missing empty index view")
            page.screenshot(path=shot)
            return
        time.sleep(0.5)
        page.reload(wait_until="load", timeout=10000)
    raise ValueError(f"expected group counts {counts}, saw {observed}")


def report(page, take):
    page.get_by_role("link", name=re.compile(r"null_store")).click()
    for text in ["null_write.c line 5", "Source context", re.compile(r"^Threads \("), "Debugger"]:
        page.get_by_text(text).first.wait_for(state="visible", timeout=10000)
    page.screenshot(path=take / "report.png")
    page.get_by_role("textbox", name="Gdb command").scroll_into_view_if_needed()
    page.screenshot(path=take / "debugger.png")


def copy_core(qvm, vm, work, name):
    command = (
        f"cd {GUEST_DIR}; n=0; child=$(cat last.pid); "
        'while test "$n" -lt 20; do '
        'path=$(sed -n "s/^.* pid=$child path=//p" notices | head -n 1); '
        f'if test -s "$path"; then cp "$path" {name}.core && chmod 644 {name}.core && exit 0; fi; '
        'n=$((n+1)); sleep 1; done; exit 1'
    )
    subprocess.run([qvm, "sudo", vm, command], check=True)
    subprocess.run([qvm, "get", vm, f"{GUEST_DIR}/{name}.core", work], check=True)


def ci(work, take):
    command = """set -e
crashdesk ci --fail-on-new --database baseline.db known.core
echo "exit status $?"
sleep 2
status=0
crashdesk ci --fail-on-new --database baseline.db new.core || status=$?
echo "exit status $status"
test "$status" -eq 1
"""
    os.environ["PATH"] = f"{work / 'env/bin'}:{os.environ['PATH']}"
    log = recorded(take, "ci", ["bash", "-xc", command], cwd=work)
    for text in ["Known group ", "New group ", "exit status 0", "exit status 1"]:
        if text not in log:
            raise ValueError(f"missing decision in command output: {text}")


def time_to_page(page, url, qvm, vm, take, start_count, runs=10):
    """Seconds from a crash to its report being counted on the page, which needs the source line.

    The clock starts when the crashed program's exit status reaches the host. These are timings
    of our own agent and server on a QEMU test machine.
    """
    seconds = []
    for run in range(runs):
        subprocess.run([qvm, "sudo", vm, f"sh {GUEST_DIR}/repeat.sh null_write 139"],
                       check=True, stdout=subprocess.DEVNULL)
        crashed = time.monotonic()
        want = start_count + run + 1
        while True:
            page.goto(url, wait_until="load", timeout=10000)
            counts = [int(m[1]) for m in re.finditer(r"\bSeen (\d+) times?\b",
                                                      page.locator("body").inner_text())]
            if want in counts:
                break
            if time.monotonic() - crashed > 60:
                raise ValueError(f"crash {run + 1} was not on the page within 60 s")
            time.sleep(0.2)
        seconds.append(time.monotonic() - crashed)
    ordered = sorted(seconds)
    median = (ordered[runs // 2 - 1] + ordered[runs // 2]) / 2 if runs % 2 == 0 else ordered[runs // 2]
    lines = ["Seconds from a crash on the QEMU test machine to its report, grouped by source line, "
             "on the page (our agent and server; the clock starts when the exit status reaches the host).",
             *(f"crash {i + 1}: {value:.1f} s" for i, value in enumerate(seconds)),
             f"median {median:.1f} s, slowest {ordered[-1]:.1f} s, {runs} crashes"]
    (take / "time-to-line.txt").write_text("\n".join(lines) + "\n")


def capture(work, take, qvm, vm):
    from playwright.sync_api import sync_playwright

    url = f"http://127.0.0.1:{(work / 'port').read_text()}/"
    executable = browser_path()
    start = recorded(take, "start", [
        qvm, "sudo", vm, f"cd {GUEST_DIR} && sh show.sh < start.sh",
    ])
    if not re.search(r"^QNX\s+\S+\s+8\.0\b", start, re.M) or "mode=full" not in start or "queue_items=" not in start:
        raise ValueError("missing guest identity or service status in recording")
    subprocess.run([qvm, "sudo", vm, f"grep -qx READY {GUEST_DIR}/notices"], check=True)
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(
            executable_path=executable, headless=True, args=["--mute-audio"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            index(page, url, [], take / "empty.png")
            first = recorded(take, "first", [
                qvm, "sudo", vm, f"cd {GUEST_DIR} && sh show.sh < first.sh",
            ])
            if not re.search(r"^exit status 139\s*$", first, re.M):
                raise ValueError("missing exit status in guest recording")
            index(page, url, [1], take / "arrival.png")
            report(page, take)
            copy_core(qvm, vm, work, "known")
            for count in (2, 3):
                subprocess.run([qvm, "sudo", vm, f"sh {GUEST_DIR}/repeat.sh null_write 139"],
                               check=True, stdout=subprocess.DEVNULL)
                index(page, url, [count], take / f"count{count}.png")
            with closing(sqlite3.connect(work / "reports.db")) as source:
                with closing(sqlite3.connect(work / "baseline.db")) as baseline:
                    source.backup(baseline)
            subprocess.run([qvm, "sudo", vm, f"sh {GUEST_DIR}/repeat.sh abort_call 134"],
                           check=True, stdout=subprocess.DEVNULL)
            index(page, url, [1, 3], take / "groups.png")
            # One full size picture of the report desk for a look review (1920 by 1080).
            wide = browser.new_page(viewport={"width": 1920, "height": 1080})
            wide.goto(url, wait_until="load", timeout=10000)
            wide.get_by_role("link", name=re.compile(r"null_store")).click()
            wide.get_by_text("Source context").first.wait_for(state="visible", timeout=10000)
            # Open the first receipt: the crash recorded with real log lines.
            wide.get_by_text(re.compile(r"^Receipts \(")).click()
            wide.locator(".receipts a").last.click()
            wide.get_by_text("Log tail").first.wait_for(state="visible", timeout=10000)
            if "seat heater request" not in wide.locator("body").inner_text():
                raise ValueError("the first receipt lost its recorded log lines")
            wide.screenshot(path=take / "look.png")
            wide.close()
            copy_core(qvm, vm, work, "new")
            time_to_page(page, url, qvm, vm, take, 3)
        finally:
            browser.close()
    ci(work, take)


if __name__ == "__main__":
    mode, folder, *args = sys.argv[1:]
    work = Path(folder)
    if mode == "serve":
        serve(work)
    elif mode == "take":
        take, qvm, vm = args
        capture(work, Path(take), qvm, vm)
    else:
        sys.exit(f"Unknown capture mode: {mode}")
