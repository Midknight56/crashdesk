# Crash Desk

Crash reports for QNX devices in the field: the core goes home safely and becomes a source line and a group of crashes with the same cause.
<!-- 139 characters -->

## Judging criteria at a glance

**Technological Implementation.** The device agent registers with the QNX dump service, packs each finished core with its notes, modules and log tail, and keeps it in a disk queue until the server has it. The host reads QNX cores with no debugger: signal, thread count and fault address matched the debugger in all 12 checks. [Check it](../../evidence/gate/gate-2026-12-03c.md)

**Design.** One page per cause: the fault in plain words, the source line in context, each thread's call chain, the log tail, the loaded modules, every receipt and a debugger command ready to copy. Our crashes from the guest fell into 9 groups, one per planted fault. [Check it](../../evidence/gate/gate-2026-12-03c.md)

**Potential Impact.** The user is a support engineer for a QNX device in the field, such as a car's seat controller or a hospital infusion pump. When a program on it crashes, the core file stays on a device nobody can reach, so today a technician goes out or the device comes back, often before anyone knows the cause. Crash Desk sends the crash home as it happens and turns it into a source line: on our QEMU test machine the report was on the page a median of 700 ms after the crash. [Check it](../../evidence/film/time-to-line.txt)

**Innovation & AI Creativity.** The new part is the core reader: the server reads QNX's own note records and matches each module to its debug data by build ID, so one server reads cores from many builds with no debugger. An optional local AI model guesses the fault kind, but the signal and fault address already give that on most crashes, so the guess is a demonstration, not the reason to use Crash Desk. With the signal and fault address hidden, it named 8 of our own planted faults correctly; its one miss, a bad free, got past the plain code checker. [Check it](../../server/ai/test-live.txt)

## In short

When a program on a QNX 8.0 device crashes, Crash Desk gets the core from the dump service, sends it home safely, and shows the engineer the line of code and every other crash with the same cause ([setup](../../BUILD.md)).

## What it does

The device agent watches for finished cores, keeps only the processes on its list, and queues each report on disk with a key made once per crash. It uploads each report until the server confirms it, so a retry never makes a second report. The server groups reports by cause and shows one page per group. A command for continuous integration fails a build only when a new cause appears. [README](../../README.md)

## How it was built

The device side is C. It registers for a pulse from the dump service, reads the finished core, writes a capsule (a ZIP with the raw QNX notes, stack windows, modules with build IDs and the log tail), and serves status and settings through a resource manager at `/dev/crashdesk`. [Device agent](../../agent/qnx/main.c) · [Capsule format](../../docs/CAPSULE.md)

The server is Python. It reads QNX ELF notes directly, finds debug data by build ID, walks the stack with call frame rules, groups crashes and serves the page. [Core reader](../../server/corefile/__init__.py) · [Page](../../server/web/page.py)

## Challenges

Two crashes of the same program at the same moment wrote one core file, so one report was lost. The fix starts the dump service with its option that adds the process ID to each core name, and the device setup guide says how. [Device setup](../../docs/DEVICE-SETUP.md) · [Check it](../../evidence/packages/9-D2/simultaneous.txt)

A report must survive a reboot, a nearly full disk and a long network cut without being lost or sent twice. The queue keeps the exact bytes and the same key until the server answers. [Delivery test](../../evidence/packages/T5-rerun/T5-alone.txt)

The first series of 10 delivery tests passed 7 of 10. The other 3 stopped before the count, when the test's own login to the guest timed out. We changed the test after those failures, so it now waits for that login. After the change, 10 of 10 runs passed (0 lost, 0 doubled). [First series](../../evidence/history/T5-x10-first-series/README.txt), [second series](../../evidence/T5-x10/README.txt)

## What we learned

A report key made once, before the report is queued, is what makes retries safe: the server can tell a repeat from a new crash. Reading the QNX notes directly lets the server work with no QNX tools installed. [Capsule format](../../docs/CAPSULE.md)

## What is next

Test the Arm build on a board. Add HTTPS with device certificates for a deployed server. [Test limits](../../README.md#honest-limits)

## Built with

- QNX
- C
- Python
- SQLite
- pyelftools

## Upstream project URL

N/A

## Pull request URL

N/A

## Codelab

[`codelab/markdown/qnx-crash-to-source-line/qnx-crash-to-source-line.md`](../../codelab/markdown/qnx-crash-to-source-line/qnx-crash-to-source-line.md)

## Video guide

- 0:00 A program crashes on the QNX guest.
- 0:04 Seconds later its report is on the page.
- 0:08 The report shows line 5, the source around it and the threads.
- 0:15 Crash Desk was already running on the guest. This is how it starts.
- 0:23 The report has a debugger command ready to copy.
- 0:27 The same crash raises the count in one group.
- 0:37 A different crash makes a second group.
- 0:42 The continuous integration command passes the known crash and fails on the new group.
