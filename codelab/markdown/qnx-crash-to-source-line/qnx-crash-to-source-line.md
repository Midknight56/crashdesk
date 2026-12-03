id: qnx-crash-to-source-line
title: From a QNX crash to the source line in one minute
summary: Crash a program on a QNX 8.0 guest and watch Crash Desk deliver the core to a local server that shows the faulting function and source line.
categories: Tools & Debugging
tags: intermediate
platforms: QEMU, Windows (WSL)
published: 2026-12-02
status: published
authors: Adrian Ferguson
feedback_link: https://github.com/qnx/codelabs/issues

# From a QNX crash to the source line in one minute
## Introduction
Duration: 1:00

### Overview

When a program crashes on a QNX device, the dump service writes a core file. On a device in the field, that file stays on the device unless someone collects it.

In this codelab you run Crash Desk on a QNX 8.0 guest. Its device service, `crashd`, gets a pulse from the dump service when a core is complete, packs it into a capsule, keeps it in a disk queue and sends it to a server on your PC. The server reads the QNX notes, finds the debug data by build ID and shows the faulting function and source line.

### What you will learn

* How `crashd` listens to the QNX dump service.
* How a crash report travels from the device and survives retries.
* How the server turns a core into a source line with no QNX debugger.

### Prerequisites

* Ubuntu 24.04 in Windows Subsystem for Linux (WSL), with Python 3.12, Git, GNU Make and curl.
* The QNX SDP 8.0 kit installed at `~/qnx800`.
* The x86_64 QNX 8.0 Quick Start Target Image (QSTI) for QEMU. Follow the [QSTI codelab for WSL](https://qnx.github.io/codelabs/docs/qsti-qemu-on-wsl/) up to the point where the image is built. You do not need its network bridge. Note the image's output folder: it holds `ifs.bin` and `disk-qemu`.

---
## Get the code and build it
Duration: 4:00

Install the packages for the test machine tool. The repo carries its own copy of that tool at `tools/qvm`. It needs no root.

```bash
sudo apt install qemu-system-x86 qemu-utils sshpass python3-pil python3-venv
```

Clone the repo, install the server and build the device service and a program that crashes.

```bash
git clone https://github.com/Midknight56/crashdesk.git crashdesk
cd crashdesk
python3 -m venv .venv
.venv/bin/python -m pip install './server[test]'
source .venv/bin/activate
source ~/qnx800/qnxsdp-env.sh
export QVM_IMG=/path/to/quickstart/output
lab=/tmp/crashdesk-lab
make -s OUT="$lab" "$lab/crashd" "$lab/null_write"
```

The build goes to `/tmp/crashdesk-lab`, outside the checkout. `null_write` writes through a null pointer in a function called `null_store`, on line 5 of `samples/crashers/null_write.c`.

---
## Start the server
Duration: 2:00

Give the server the debug data and the source. `symbols push` indexes each binary under its build ID.

```bash
crashdesk symbols push "$lab"
mkdir -p symbols/sources
cp samples/crashers/null_write.c symbols/sources/
```

Start the server in the background. It listens on `127.0.0.1:8000`. The guest reaches it at `10.0.2.2:8000`.

```bash
crashdesk serve >"$lab/server.log" 2>&1 &
server=$!
```

---
## Start crashd on the guest
Duration: 3:00

Start a fresh QNX machine called `lab-1` and copy the files to it.

```bash
tools/qvm up lab-1
tools/qvm put lab-1 "$lab/crashd" "$lab/null_write" /tmp
```

Start `crashd`. `--allow` names the only program it collects. `--queue` is the folder that keeps reports until the server confirms them.

```bash
tools/qvm sudo lab-1 'cd /tmp; ./crashd --device lab --queue /tmp/queue --server http://10.0.2.2:8000 --allow /tmp/null_write --mode full </dev/null >/tmp/crashd.log 2>&1 &'
sleep 3
tools/qvm sudo lab-1 cat /dev/crashdesk
```

`/dev/crashdesk` is a resource manager. Reading it prints the service's status: the mode, the allowed program and the queue.

---
## Crash the program
Duration: 2:00

Run the program on the guest. It stops with signal 11.

```bash
tools/qvm sudo lab-1 'cd /tmp && ulimit -c unlimited && ./null_write; echo "exit status $?"'
```

It prints `exit status 139` (128 plus signal 11). The dump service writes the core, sends `crashd` a pulse, and `crashd` queues and uploads the report.

Wait a few seconds and check that the queue is empty again:

```bash
sleep 5
tools/qvm sudo lab-1 cat /dev/crashdesk
```

`queue_items=0` means the server confirmed the report and the device deleted its copy.

---
## Read the report
Duration: 2:00

Open `http://127.0.0.1:8000` in a browser on your PC. The crash is at the top. Open it.

You can also ask from the terminal:

```bash
curl -s http://127.0.0.1:8000/ | grep -o 'null_write\.c[^<]*' | head -1
```

The page leads with the fault and the source line, `null_write.c` line 5, in `null_store`. Below it: the source around the line, each thread with its call chain, the log tail, the loaded modules with build IDs, the receipt and a debugger command ready to copy.

Positive
: The device sent the report with a key made once per crash. If the network drops after the server saves the report, the device sends it again with the same key, and the server answers with the same receipt instead of a second report.

---
## Clean up
Duration: 1:00

```bash
kill "$server"
tools/qvm down lab-1
```

---
## Summary
Duration: 1:00

You crashed a program on QNX 8.0 and read its source line on your PC, with no debugger on the device and no QNX kit on the server side. `crashd` listened to the dump service, queued the report on disk and delivered it once.

To use it on your own programs, start `crashd` with one `--allow` for each program and push your build folder with `crashdesk symbols push`.

Learn more: [the repo's README](../../../README.md).
