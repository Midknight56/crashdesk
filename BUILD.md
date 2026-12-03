# Build and run

| Item | Value |
| --- | --- |
| QNX version | QNX Software Development Platform 8.0 (free QNX Everywhere licence) |
| Target | QEMU, x86_64, the QNX 8.0 quick start image |
| Toolchain | qcc (`ntox86_64`), from the SDP |
| Host | Ubuntu 22.04 or 24.04 (WSL2 works), Python 3.12 |

## Test machines

The scripts start and stop QNX test machines with `tools/qvm`, which is part of this repo. It needs no root and
no systemd. Install its packages and point it at the quick start image's output folder (the folder that holds
`ifs.bin` and `disk-qemu`):

```bash
sudo apt install qemu-system-x86 qemu-utils sshpass python3-pil
export QVM_IMG=/path/to/quickstart/output
```

## Steps

1. Install SDP 8.0 and the quick start image for QEMU with the QNX Software Center.
2. Set up the host side:

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install './server[test]'
   source .venv/bin/activate
   source ~/qnx800/qnxsdp-env.sh
   ```

3. Build the agent and the sample crashers: `./scripts/build.sh`
4. Run every check on fresh test machines. The gate makes its own crash files, starts and stops its own machines,
   and prints one table. It takes about 70 minutes, because one check cuts the network for an hour.

   ```bash
   CRASHDESK_VM=crashdesk-check ./scripts/gate.sh
   ```

## On a real device

Start `dumper` with `-I` so every core file gets its own name. See [docs/DEVICE-SETUP.md](docs/DEVICE-SETUP.md).

## Optional: the guess panel

The guess panel is off by default and every gate row runs without it. To turn it on, start a local model server that accepts the [request format](https://docs.ollama.com/api/generate) on `127.0.0.1:11434` with [`qwen3:4b-instruct-2507-q4_K_M`](https://ollama.com/library/qwen3) installed, and set `CRASHDESK_LOCAL_MODEL` to that name. See [server/ai/README.md](server/ai/README.md).
