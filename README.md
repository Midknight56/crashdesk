# Crash Desk

Crash reports for QNX 8.0 devices in the field. When a process crashes, a small agent on the device packs the core, keeps it safe on disk until the server has it, and the server shows the thread, the source line and every other crash with the same cause ([setup](BUILD.md)).

## Judging criteria at a glance

**Technological Implementation.** The device agent `crashd` registers with the QNX dump service (`/proc/dumper`) and gets a pulse when a core file is complete. It packs the raw QNX ELF notes, stack windows, loaded modules with build IDs and the process's log tail into one capsule, puts it in a disk queue and uploads it with a stable key, so a retry never makes a second report. Status and settings are at `/dev/crashdesk`, a resource manager. The host reads QNX cores and capsules with no QNX kit and no debugger: on 9 real cores from the guest, signal, thread count and fault address matched the debugger in all 12 checks, and all 9 planted source lines were found. The full gate passed all 9 rows on a fresh guest at commit abf1cfd (0 red of 9), including the row that checks the agent locks its abilities after start-up. Arm is not tested and is not a row. Check it: [agent](agent/qnx/main.c), [capsule format](docs/CAPSULE.md), [core reader](server/corefile/__init__.py), [gate table](evidence/gate/gate-2026-12-03c.md).

**Design.** One page per cause. It leads with the fault in plain words and the source line, then shows the source around the line, each thread with its call chain, the log tail, the loaded modules, every receipt, and a debugger command ready to copy. Crashes with the same cause fall into one group: 50 crashes from the guest became 9 groups, one per planted fault. A command for continuous integration fails a build only when a new cause appears. Check it: [page code](server/web/page.py), [grouping](server/group.py), [gate table](evidence/gate/gate-2026-12-03c.md).

**Potential Impact.** The user is a support engineer for a QNX device in the field, such as a car's seat controller or a hospital infusion pump. When a program on it crashes, it leaves a core file on a device nobody can reach, so today the engineer sends a technician out or asks for the device back, often without knowing the cause. A first visit that fails is expensive: in more than 16.2 million work orders, a failed first visit led to 2.75 additional visits and 13 extra days on average, by the service software company Aquant's benchmark ([Aquant](https://www.aquant.ai/resources/post/first-time-fix-rate-faults), [saved quote](docs/research/failed-first-visit.md)). Software faults in the field are common: in 2025, 8,192,000 vehicles in the United States were recalled for software issues, by the Recall Masters count of federal recall data ([Digital Dealer, 22 May 2026](https://digitaldealer.com/?p=170858), [saved quote](docs/research/software-recalls-2025.md)). Crash Desk sends each crash home as it happens, keeps it through a reboot, a full disk or a lost network, and turns it into a source line, so the engineer can know the cause before anyone goes out. We have not measured visits saved. On our QEMU test machine the report, grouped by its source line, was on the page a median 0.7 s after the crash (10 crashes, slowest 1.0 s). Without Crash Desk, an engineer who can reach the device takes 5 or 6 steps per crash to see the source line (find the core, copy it off, find the matching program, open the debugger, print the call chain): 46 steps for our 9 crashes, and then a comparison by hand with every earlier crash to group each one. With Crash Desk a crash needs 0 commands. QNX fits this job in two ways. The dump service tells the agent the moment a core is ready, so no debugger runs on the device. And on a microkernel each driver and service is its own process, so when one of them crashes, the agent keeps running and reports it. Check it: [crash to page times](evidence/film/time-to-line.txt), [by hand count](evidence/baseline/result.txt), [method](evidence/baseline/METHOD.md), [delivery test](evidence/packages/9-E/T4-main.txt), [device setup](docs/DEVICE-SETUP.md).

**Innovation & AI Creativity.** The new part is the core reader. Crash Desk needs no debugger and no build tree on the machine that reads the core. It reads QNX's own note records directly and matches each module to its debug data by build ID, so one server can read cores from many builds and put each crash on its source line. The model is a small optional extra, and we say plainly what it adds. On most crashes the signal and fault address already name the fault kind, so the page does not need the model to say it. We tested the model only on our own 9 sample crashes. With the full facts it was right on 8, and plain code rejected the wrong one before the page showed it (it called a bad free a null pointer). With the signal and fault address hidden, so it had to guess from the source alone, it was also right on 8 of 9, and the checker let one wrong guess through (it called the bad free an abort). So the guess is a demonstration of a checked model, not a reason to use Crash Desk. Check it: [core reader](server/corefile/__init__.py), [live score](server/ai/test-live.txt), [checker](server/ai/__init__.py), [checker tests](server/ai/test-after.txt).

## In short

When a program on a QNX 8.0 device crashes, Crash Desk gets the core from the dump service, sends it home safely, and shows the engineer the line of code and every other crash with the same cause. In our test, one crash on the guest reached the server and showed `null_store` at `null_write.c:5` ([setup](BUILD.md)).

## Run it

Ubuntu 24.04 in WSL, Python 3.12, the QNX SDP 8.0 kit for x86_64, and the QNX 8.0 quick start image for QEMU. Full steps: [BUILD.md](BUILD.md).

```bash
python3 -m venv .venv
.venv/bin/python -m pip install './server[test]'
source .venv/bin/activate
source ~/qnx800/qnxsdp-env.sh
export QVM_IMG=/path/to/quickstart/output
./scripts/build.sh
CRASHDESK_VM=crashdesk-check ./scripts/gate.sh
```

The gate makes its own crash files on fresh QNX test machines running on QEMU, stops each machine after, and prints one table. The last full run took 75 minutes with 5 test machines on the PC at the start ([gate table](evidence/gate/gate-2026-12-03c.md)), because one row cuts the network for an hour.

To see the page, start the server and open `http://127.0.0.1:8000`:

```bash
crashdesk serve
```

## Check it

| Claim | Where to look |
| --- | --- |
| Signal, thread count and fault address match the debugger on 9 cores | [receipt](evidence/gate/gate-2026-12-03c.md) (T1) |
| 9 planted source lines found | [receipt](evidence/gate/gate-2026-12-03c.md) (T2) |
| 50 crashes in 9 groups | [receipt](evidence/gate/gate-2026-12-03c.md) (T3) |
| Device to server, the receipt shows `null_write.c:5` | [first receipt](evidence/packages/9-E/T4-main.txt), [gate on abf1cfd](evidence/gate/gate-2026-12-03c.md) (T4) |
| Two crashes at once give two reports | [receipt](evidence/packages/9-D2/simultaneous.txt) |
| Reports kept through a reboot, a full disk and a one hour network cut: after the test was changed to wait for the guest login, 10 of 10 runs passed (0 lost, 0 doubled) on commit 62b2249; the first series before that change was 7 of 10, with 3 stopped before the count. The same test passed again on the shipped commit abf1cfd, in the full gate (row T5) | [second series](evidence/T5-x10/README.txt), [first series](evidence/history/T5-x10-first-series/README.txt), [gate on abf1cfd](evidence/gate/gate-2026-12-03c.md) (T5) |
| With 2 busy loops filling both CPUs of our QEMU test machine, crashd at priority 12 (above the loops) captured 10 of 10 crashes, median 19.0 ms of its own work; at priority 8 (below them) it captured 0 of 10 within 20 s. One run, 7 test machines on the PC at its start; times are our code on QEMU, not a QNX timing | [result](evidence/priority/result.txt), [method](evidence/priority/METHOD.md) |
| Continuous integration flags only new causes | [receipt](evidence/gate/gate-2026-12-03c.md) (T6) |
| Optional guess, signal and fault address hidden: fault kind right 8/9; with full facts the checker rejected 1 wrong guess | [receipt](server/ai/test-live.txt) |

## Honest limits

- Tested on QNX 8.0 in QEMU on x86_64. The Arm build is not tested ([setup](BUILD.md)).
- The crashes are our own sample programs with planted faults.
- The delivery test (no report lost or doubled through a reboot, a full disk and a one hour network cut) first ran as a series of 10 and passed 7 of 10. The other 3 stopped before the count, when the test's own login to the guest timed out just after the network came back. We changed the test after those failures: it now waits for that login. After the change, a new series of 10 passed 10 of 10 (0 lost, 0 doubled), with up to 14 QEMU test machines on the PC. Check them: [first series](evidence/history/T5-x10-first-series/README.txt), [second series](evidence/T5-x10/README.txt).
- A crash inside a system library resolves to your own source line only after that library is pushed to the symbol store once per image. See [device setup](docs/DEVICE-SETUP.md).
- QNX's dump service names cores by process name. Two crashes of the same program at the same moment need `dumper` started with `-I`. See [device setup](docs/DEVICE-SETUP.md).
- Full mode can carry private bytes from the program's memory. Trace mode keeps only registers and addresses, and only listed processes are collected.
- The page is served over plain HTTP on the local machine in our tests. A deployed server needs HTTPS.

Sources: [pyelftools](https://github.com/eliben/pyelftools) · [Qwen3 4B Instruct 2507 model card](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) · [list](docs/research/sources.md)

## Licence

Apache 2.0. See [LICENSE](LICENSE).
