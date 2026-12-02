#!/bin/bash
# Builds the QNX parts (qcc) and the host test parts. Needs: source ~/qnx800/qnxsdp-env.sh
set -e
cd "$(dirname "$0")/.."
[ -n "${QNX_TARGET:-}" ] || { echo "run: source ~/qnx800/qnxsdp-env.sh"; exit 1; }
echo "nothing to build yet"
