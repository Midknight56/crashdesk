#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# A failed, empty or slow machine list must count as no room. Runs on the build host, no guest.
set -uo pipefail
cd "$(dirname "$0")/../.."
source tests/target/room.sh
stubs=$(mktemp -d)
trap 'rm -rf -- "$stubs"' EXIT
make_stub() { printf '#!/bin/sh\n%s\n' "$2" >"$stubs/$1"; chmod +x "$stubs/$1"; }
make_stub fails 'exit 1'
make_stub empty 'exit 0'
make_stub slow 'sleep 70; echo "a active 1"'
make_stub busy 'for i in 1 2 3 4 5 6 7 8 9; do echo "m$i active 2000$i"; done; echo "x inactive 1"'
make_stub quiet 'echo "m1 active 20001"; echo "m2 inactive 20002"'
failed=0
expect() {
    local stub=$1 want=$2 got
    QVM=$stubs/$stub
    if has_room 8; then got=room; else got=none; fi
    if [[ $got == "$want" ]]; then echo "PASS $stub: $got"; else echo "FAIL $stub: $got, expected $want"; failed=1; fi
}
expect fails none
expect empty none
expect slow none
expect busy none
expect quiet room
exit "$failed"
