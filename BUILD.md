# Build and run

| Item | Value |
| --- | --- |
| QNX version | QNX Software Development Platform 8.0 (free QNX Everywhere licence) |
| Target | QEMU, x86_64, the QNX 8.0 quick start image __QSTI_VERSION__ __ALSO__ |
| Toolchain | qcc (`ntox86_64`), from the SDP |
| Host | Ubuntu 22.04 or 24.04 (WSL2 works) |

## Steps

1. Install SDP 8.0 and the quick start image for QEMU with the QNX Software Center.
2. `source ~/qnx800/qnxsdp-env.sh`
3. `./scripts/build.sh`
4. `./scripts/run-qemu.sh <path to the quick start image's output folder>`
5. `./scripts/gate.sh`
