#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run the fault test (T5) N times, P at a time, each on its own fresh guest.
# Prints one line per run and "T5 passed X of N", with the last FAIL line of each red run.
#   bash tests/target/t5_repeat.sh [N] [P]
set -euo pipefail
cd "$(dirname "$0")/../.."
n=${1:-10} p=${2:-3}
QVM=${QVM:-$PWD/tools/qvm}
python3 -c 'import elftools' 2>/dev/null || {
    echo "Python packages missing: run the BUILD.md venv steps and source .venv/bin/activate first." >&2; exit 2; }
out=build/T5-repeat/$(date +%Y%m%d-%H%M%S)
mkdir -p "$out"
guests() { "$QVM" list 2>/dev/null | awk '$2 == "active"' | wc -l; }
( while :; do echo "$(date +%H:%M) active guests $(guests)" >>"$out/guests.txt"; sleep 300; done ) &
watch_pid=$!
trap 'kill $watch_pid 2>/dev/null || :' EXIT
run() {
    local i=$1 start=$SECONDS rc=0 sampler
    ( while :; do guests >>"$out/run$i.guests"; sleep 60; done ) &
    sampler=$!
    CRASHDESK_VM=crashdesk-g$((60 + i)) bash tests/target/test_faults.sh >"$out/run$i.log" 2>&1 || rc=$?
    kill "$sampler" 2>/dev/null || :
    guests >>"$out/run$i.guests"
    echo "rc=$rc minutes=$(( (SECONDS - start) / 60 ))" >>"$out/run$i.log"
}
# Start a run only while fewer than P runs of ours are going and, when LANE_GUESTS is set
# (a pattern of machine names), fewer than P of those machines are up on the PC.
mine() { [[ -n ${LANE_GUESTS:-} ]] || { echo 0; return; }; "$QVM" list 2>/dev/null | awk -v re="$LANE_GUESTS" '$2 == "active" && $1 ~ re' | wc -l; }
for i in $(seq 1 "$n"); do
    while (( $(jobs -rp | wc -l) > p )) || (( $(mine) >= p )); do sleep 30; done
    run "$i" &
    sleep 60
done
while (( $(jobs -rp | wc -l) > 1 )); do wait -n || :; done
pass=0
for i in $(seq 1 "$n"); do
    log=$out/run$i.log
    load="active guests on the PC $(sort -n "$out/run$i.guests" | head -1) to $(sort -n "$out/run$i.guests" | tail -1)"
    if grep -q '^rc=0 ' "$log" && grep -q '0 lost, 0 doubled' "$log"; then
        pass=$((pass + 1)); echo "Run $i: GREEN ($load). $(grep -m1 'Application counts' "$log")"
    else
        echo "Run $i: RED ($load). $(grep -E '^FAIL|lost' "$log" | tail -1)"
    fi
done | tee "$out/summary.txt"
pass=$(grep -c GREEN "$out/summary.txt" || :)
echo "T5 passed $pass of $n. Most active guests during the runs: $(awk '{print $4}' "$out/guests.txt" | sort -n | tail -1). Logs: $out" | tee -a "$out/summary.txt"
