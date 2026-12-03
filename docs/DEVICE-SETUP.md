# Device setup

Crash Desk's agent (`crashd`) reads the core files that the QNX `dumper` writes.

## Give every core its own name

Start `dumper` with `-I`, so the process id is part of each core file name. Without it, two copies of one
program that crash together write the same file, and the second core replaces the first.

On an image you build, add `-I` to the dumper line of your start-up config. For the QNX 8.0 quick start image
that is the `dumper` component in `slm.cfg`:

```xml
<SLM:args>-U 30:30 -d /data/var/dumper -M 1000 -D cores -I</SLM:args>
```

On an image you cannot rebuild, run this once as root after boot, before `crashd`. It restarts `dumper` with
its own options plus `-I`:

```bash
sh agent/qnx/dumper-setup.sh
```

Proof: `tests/agent/test_simultaneous.sh` crashes two copies of one program in the same second. Without the
setup it reports `2 crashes, 1 receipts, 1 lost`; with it, `2 crashes, 2 receipts, 0 lost, 0 doubled`.

## Push your image's libraries once

A capsule carries the stacks, not the code of the libraries. When a program stops inside a system library (for
example `abort()` in `libc.so.6`), the server needs that library's file to walk back to your own source line.
Push the libraries of your image once per image build; the store keys them by build ID:

```bash
mkdir -p device-libs
tools/qvm get <machine> /proc/boot/libc.so.6 device-libs/
crashdesk symbols push device-libs --store <your store>
```

On a real device, copy the same files from your image build output instead.
