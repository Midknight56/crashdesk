#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -uo pipefail
cd "$(dirname "$0")/.."
red=0
gate_case() {
    local id=$1 label=$2 output
    shift 2
    if output=$("$@" 2>&1); then
        printf '| %s | %s | GREEN | %s |\n' "$id" "$label" "$(tail -n 1 <<<"$output")"
    else
        printf '%s\n' "$output" >&2
        printf '| %s | %s | RED | check output above |\n' "$id" "$label"
        red=$((red + 1))
    fi
}
gate_todo() {
    printf '| %s | %s | RED | pending |\n' "$1" "$2"
    red=$((red + 1))
}
printf '| Test | Check | Result | Evidence |\n| --- | --- | --- | --- |\n'
gate_case F5 'Fresh guest core and installed command' bash tests/target/skeleton.sh
gate_todo T1 'Signal, thread count and fault address in nine cores'
gate_todo T2 'Nine planted functions and source lines'
gate_todo T3 'Fifty crashes in nine groups'
gate_todo T4 'Device to server with the source line'
gate_todo T5 'No lost or doubled reports through faults'
gate_todo T6 'CI flags new groups only'
gate_todo T7 'Arm guest core and source line'
printf '%s red of 8\n' "$red"
(( red == 0 ))
