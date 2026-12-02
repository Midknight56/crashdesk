#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -eo pipefail
cd "$(dirname "$0")/.."
if [[ -z ${QNX_TARGET:-} ]]; then
    source ~/qnx800/qnxsdp-env.sh >/dev/null
fi
make all "$@"
make -C tests/host test
