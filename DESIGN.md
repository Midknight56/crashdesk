# Crash Desk

A field engineer starts with a report that a device restarted. Crash Desk links that report to a thread, a source line and other crashes with the same cause. A developer can also use the command line to flag a new cause in a build.

## From device to source

1. The system dump service saves the core. The device agent, `crashd`, listens for its notice. A process allow list controls collection. The agent policy sets a byte cap and whether to retain the full core after a durable capture.
2. The agent builds a capsule, places it in a disk queue and sends it over HTTPS. The queue survives a reboot. The agent exposes status and settings through `/dev/crashdesk`.
3. The host reads either a core or a capsule into one crash record. It can run with no device kit or debugger. A symbol store matches each module to debug data by build ID. Saved registers and stack words give the call chain. Missing symbols leave the address visible.
4. The host groups reports by signal and application frames. The page shows first and last receipt, affected builds, the faulting thread, the source line, log text and a debugger command. It states which data the device sent. CI [continuous integration] can flag a new group while known groups pass.
5. A separate, optional note gives a labelled guess about the cause. The trace and source lines stay visible as facts. A local provider or an owner supplied key can support the note.

## Data and privacy

The [capsule contract](docs/CAPSULE.md) defines the ZIP members, raw notes, stack windows, modules, build IDs, log tail and stable upload identity. Full mode can include private bytes from an application. Trace mode keeps registers and instruction addresses. It omits stack bytes and log text. Only allow listed processes enter the queue.

The host uses Python 3.12. We pin pyelftools 0.33 for ELF [the executable and core file format] and DWARF [the debug data format]. Its licence is the Unlicense. Its bundled Construct code uses the MIT licence. See the [library licence](https://github.com/eliben/pyelftools/blob/v0.33/LICENSE) and [bundled licence](https://github.com/eliben/pyelftools/blob/v0.33/elftools/construct/LICENSE).

## Decisions from the first checks

| Check | Decision |
| --- | --- |
| [C1](evidence/first-checks/C1.md) | Register an integer pulse with `/proc/dumper` as root. Use the process ID in the notice to look up the completed path. The fixture shell sets its core limit to unlimited. |
| [C2](evidence/first-checks/C2.md) | Read the QNX notes directly. Register records belong to the preceding thread status. Note records must be complete. A saved memory mapping can end before its declared length. |
| [C3](evidence/first-checks/C3.md) | Use call frame rules and source lines from the matching binary. Four application frames matched the reference trace. Convert an absolute instruction address to a module offset before lookup. |
| [C4](evidence/first-checks/C4.md) | Read the log after process exit. Match the process ID and buffer name, then cap the tail. Three fixture lines survived exit. |

## Layout

| Path | Role |
| --- | --- |
| `agent/core/` | Portable C. Shared capsule contract, writer, queue. |
| `agent/qnx/` | Device entry point, notices, upload, status endpoint. |
| `server/` | Shared crash records, capsule reader and command line. Subpackages own the core reader, symbols, page and optional explanation. |
| `samples/crashers/` | Nine known faults and the planted source lines. |
| `tests/host/`, `tests/target/` | Host checks and guest checks. |
| `tests/firstchecks/`, `evidence/first-checks/` | Original probes and results. |
| `scripts/`, `Makefile` | Build, collect fixtures, boot a judge guest and run the gate. |
| `docs/wp/` | One brief per package. |
| External fixture folder | Full cores, matching unstripped binaries and the sample shared library. |
| Planned codelab | A judge follows one crash from the device to a source line. |

The foundation implements the format reader and the command that prints the signal and thread count. The package briefs cover collection, symbol lookup, grouping and delivery. The [handoff](docs/HANDOFF-foundation.md) gives the build and test commands.
