#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
QVM=${QVM:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/tools/qvm}
set -eo pipefail
cd "$(dirname "$0")/../.."
source ~/qnx800/qnxsdp-env.sh >/dev/null
set -u

vm=${CRASHDESK_VM:?Set CRASHDESK_VM to your disposable test guest}
[[ $vm =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || exit 2
work=$(mktemp -d /tmp/crashdesk-pair.XXXXXXXX)
host_pid= owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    if [[ -n $host_pid ]]; then
        kill "$host_pid" 2>/dev/null || :
        wait "$host_pid" 2>/dev/null || :
    fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec 9>"/tmp/crashdesk-$vm.lock"
flock -n 9 || { echo 'Guest test already running' >&2; exit 1; }
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"

make -s OUT="$work/bin" "$work/bin/crashd"
mkdir "$work/samples"
qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror -g -Wl,--build-id tests/agent/pair_crasher.c \
    -o "$work/samples/pair_crasher"

for attempt in {1..30}; do
    if "$QVM" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { up=1 } END { exit !up }'; then
        echo "$vm is already running" >&2
        exit 1
    fi
    owns_vm=1
    if "$QVM" up "$vm" >"$work/boot" 2>&1; then break; fi
    if grep -Eq 'stopped while booting|did not answer ssh' "$work/boot"; then
        echo 'Test guest unavailable' >&2
        exit 1
    fi
    owns_vm=0
    if (( attempt < 30 )) && grep -Eq 'limit reached:| MB free' "$work/boot"; then
        sleep 30
        continue
    fi
    echo 'Could not start test guest' >&2
    exit 1
done

cat >"$work/pair.sh" <<'GUEST'
set -eu
cd /data/var/crashdesk-faults
ulimit -c unlimited
./crashd --device faults --queue "$PWD/volume/queue" --server "http://10.0.2.2:$1" \
    --allow "$PWD/pair_crasher" --mode full --keep-cores no >agent.log 2>&1 </dev/null &
agent=$!
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$agent" || { cat agent.log >&2; exit 1; }
    if test -c /dev/crashdesk; then break; fi
    sleep 1
done
test -c /dev/crashdesk
sleep 1
# Hold the notice consumer until both reports are ready to read.
kill -STOP "$agent"
trap 'kill -CONT "$agent"' EXIT
release=$(./pair_crasher)
./pair_crasher "$release" >first.second 2>/dev/null &
first=$!
./pair_crasher "$release" >second.second 2>/dev/null &
second=$!
for pid in "$first" "$second"; do
    status=0
    wait "$pid" 2>/dev/null || status=$?
    test "$status" -eq 139
done
test "$(cat first.second)" = "$release"
test "$(cat second.second)" = "$release"
printf '%s\n' "$first" "$second"
GUEST

guest=/data/var/crashdesk-faults
"$QVM" ssh "$vm" mkdir /tmp/crashdesk-faults
"$QVM" put "$vm" "$work/pair.sh" "$work/bin/crashd" "$work/samples/pair_crasher" \
    tests/target/fault_guest.sh agent/qnx/dumper-setup.sh /tmp/crashdesk-faults
"$QVM" sudo "$vm" cp -R /tmp/crashdesk-faults "$guest"
"$QVM" sudo "$vm" mkdir "$guest/volume"
if [[ ${CRASHDESK_NO_DUMPER_SETUP:-} != 1 ]]; then "$QVM" sudo "$vm" sh "$guest/dumper-setup.sh"; fi

python3 -B tests/target/fault_host.py host "$work" >"$work/host.log" 2>&1 &
host_pid=$!
wait_for() {
    for attempt in {1..20}; do
        if [[ -e $work/$1 ]]; then return; fi
        kill -0 "$host_pid" || break
        sleep 1
    done
    cat "$work/host.log" >&2
    return 1
}
wait_for outage
"$QVM" sudo "$vm" sh "$guest/pair.sh" "$(cat "$work/port")" >"$work/pids"
echo 'PASS two copies crashed in the same second'

guest_action() { "$QVM" sudo "$vm" sh "$guest/fault_guest.sh" "$@"; }
for attempt in {1..10}; do
    guest_action queue >"$work/queued"
    if [[ $(wc -l <"$work/queued") -eq 2 ]]; then break; fi
    sleep 1
done
capsules=$(wc -l <"$work/queued")
echo "Application queue: $capsules capsules"
if [[ $capsules -ne 2 ]]; then guest_action status | grep '^last_capture_error='; fi

touch "$work/restore"
wait_for online
for attempt in {1..30}; do
    if [[ -z $(guest_action queue) ]]; then break; fi
    sleep 1
done
[[ -z $(guest_action queue) ]]
python3 -B tests/target/fault_host.py verify "$work"
[[ $capsules -eq 2 ]]
