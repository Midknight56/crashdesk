# By hand baseline: from a crash on a device to a source line

Written before the measurement. The result goes in `result.txt` beside this file, with every run counted.

## The question

How many steps does a person take today to go from one crash on a QNX device to its source line and its group, without Crash Desk? The unit is commands typed and files found by hand, per crash. This is the unit a support engineer spends.

## The by hand path, per crash

1. Find the core on the device: `ssh <device> ls /var/dumps`.
2. Copy it off: `scp <device>:/var/dumps/<name>.core .`
3. Find the unstripped program of the exact same build (and any shared library it loaded). This is a search by hand, counted as 1 step.
4. Open the core in the QNX debugger: `ntox86_64-gdb <program> <name>.core`.
5. For a crash in a shared library, point the debugger at the library folder: `set solib-search-path <folder>`.
6. Print the call chain: `bt`, and read down to the first frame in our own source.
7. To group it, compare that frame with every earlier crash by hand.

## What is measured

`scripts/by-hand-baseline.sh` runs steps 4 to 6 exactly as a person would type them, on the 9 saved cores in the fixture folder (made by `scripts/make-cores.sh` from the guest). For each crash it records the commands typed and whether the call chain shows the planted file and line from `samples/crashers/expected.json`. Steps 1 to 3 are counted from the list above and not run, because the cores are already on the host.

The Crash Desk side is counted the same way. Once the agent runs on the device, a crash needs 0 commands: the report reaches the page by itself (gate row T4, `evidence/gate/gate-2026-12-03.md`).

## Limits

- Commands and steps are counted. No tool is timed, and nothing compares QNX with another system.
- Steps 1 and 2 assume the device is on a network the engineer can reach. A device in the field often is not, and then the by hand path needs the device back.
- The crashes are our own 9 planted samples.
- The run happens once. If the script fails, the failure is recorded and counted, not hidden.
