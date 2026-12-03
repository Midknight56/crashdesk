#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Count the commands a person types to get each saved core's source line with the debugger alone.
# Usage: scripts/by-hand-baseline.sh [fixture folder]. Method and limits: evidence/baseline/METHOD.md
set -uo pipefail
cd "$(dirname "$0")/.."
if [[ -z ${QNX_TARGET:-} ]]; then set +u; source ~/qnx800/qnxsdp-env.sh >/dev/null; set -u; fi
dir=${1:-/mnt/d/Projects/qnx-entries/_shared/crashdesk-fixtures/cores}
device_steps=3   # ssh ls, scp, find the matching unstripped program (METHOD.md steps 1 to 3)
total=0 found=0 n=0
while IFS=$'\t' read -r name file line; do
    n=$((n + 1))
    typed=("ntox86_64-gdb $name $name.core")
    args=(-nx -batch)
    if [[ $name == shared_library ]]; then
        typed+=("set solib-search-path .")
        args+=(-ex "set solib-search-path $dir")
    fi
    typed+=("bt")
    args+=(-ex bt)
    out=$(cd "$dir" && ntox86_64-gdb "${args[@]}" "$name" "$name.core" 2>&1)
    if grep -q -- "$file:$line" <<<"$out"; then shown=yes; found=$((found + 1)); else shown=no; fi
    count=$((device_steps + ${#typed[@]}))
    total=$((total + count))
    echo "$name: $count steps ($device_steps on the device side, then: $(IFS=';'; echo "${typed[*]}")); call chain shows $file:$line: $shown"
done < <(python3 -c 'import json
for r in json.load(open("samples/crashers/expected.json")): print(r["name"], r["file"], r["line"], sep="\t")')
echo "By hand: $total steps for $n crashes, source line shown in $found of $n call chains, plus a comparison with every earlier crash to group each one."
echo "Crash Desk: 0 commands per crash once the agent runs (gate row T4)."
