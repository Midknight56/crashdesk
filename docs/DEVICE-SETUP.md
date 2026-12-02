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
