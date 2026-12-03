#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
QVM=${QVM:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/tools/qvm}
set -eo pipefail
cd "$(dirname "$0")/../.."
source ~/qnx800/qnxsdp-env.sh >/dev/null
set -u
# A command that stops the test must name itself; the gate shows the last FAIL line.
set -E
trap 'echo "FAIL line $LINENO: $BASH_COMMAND (exit $?)" >&2' ERR

mode=${1:---faults}
[[ $# -le 1 && ( $mode == --faults || $mode == --delivery ) ]] || exit 2
vm=${CRASHDESK_VM:?Set CRASHDESK_VM to your disposable test guest}
[[ $vm =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || { echo 'Invalid machine name' >&2; exit 2; }
work=$(mktemp -d /tmp/crashdesk-faults.XXXXXXXX)
host_pid= outage_pid= owns_vm=0
cleanup() {
    local status=$?
    if [[ -n $outage_pid ]]; then
        kill "$outage_pid" 2>/dev/null || :
        wait "$outage_pid" 2>/dev/null || :
    fi
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    if [[ -n $host_pid ]]; then
        kill "$host_pid" 2>/dev/null || :
        wait "$host_pid" 2>/dev/null || :
    fi
    if (( status )) && [[ -s $work/host.log ]]; then cat "$work/host.log" >&2; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec 9>"/tmp/crashdesk-$vm.lock"
flock -n 9 || { echo 'Fault test already running' >&2; exit 1; }
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"

boot() {
    local attempt
    local options=()
    if [[ $mode == --faults ]]; then
        rm -f -- "$work/monitor.sock"
        options=(-- -drive "file=$work/queue.raw,if=ide,index=1,format=raw"
                 -qmp "unix:$work/monitor.sock,server=on,wait=off")
    fi
    for attempt in {1..30}; do
        if "$QVM" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { up=1 } END { exit !up }'; then
            echo "$vm is already running" >&2
            return 1
        fi
        owns_vm=1
        if "$QVM" up "$vm" "$@" "${options[@]}" >"$work/boot" 2>&1; then return; fi
        if grep -Eq 'stopped while booting|did not answer ssh' "$work/boot"; then
            echo 'FAIL test guest unavailable' >&2
            return 1
        fi
        owns_vm=0
        if (( attempt < 30 )) && grep -Eq 'limit reached:| MB free in WSL| MB free \(need' "$work/boot"; then
            sleep 30
            continue
        fi
        sed -E 's/ in [0-9]+ s//g' "$work/boot" >&2
        return 1
    done
}

guest=/data/var/crashdesk-faults
guest_action() {
    "$QVM" sudo "$vm" sh "$guest/fault_guest.sh" "$@"
}

wait_ready() {
    local marker=$1 attempts=$2 i pid=${3:-$host_pid}
    for (( i=0; i<attempts; i++ )); do
        if [[ -e $work/$marker ]]; then return; fi
        if ! kill -0 "$pid" 2>/dev/null; then
            echo 'FAIL test host stopped before it was ready' >&2
            return 1
        fi
        sleep 1
    done
    echo "FAIL missing application event: $marker" >&2
    return 1
}

wait_drained() {
    local attempt pending
    for attempt in {1..120}; do
        pending=$(guest_action queue) || return
        if [[ -z $pending ]]; then return 0; fi
        sleep 1
    done
    echo 'FAIL application queue did not drain' >&2
    return 1
}

make -s OUT="$work/bin" "$work/bin/crashd" "$work/bin/null_write"
mkdir -p "$work/samples" "$work/symbols/sources"
cp "$work/bin/null_write" "$work/samples/"
cp samples/crashers/null_write.c "$work/symbols/sources/"
if [[ $mode == --faults ]]; then
    qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror tests/target/fill_disk.c -o "$work/fill_disk"
    truncate -s 64M "$work/queue.raw"
fi
boot
"$QVM" ssh "$vm" mkdir /tmp/crashdesk-faults
"$QVM" put "$vm" tests/target/fault_guest.sh "$work/bin/crashd" "$work/bin/null_write" agent/qnx/dumper-setup.sh /tmp/crashdesk-faults
"$QVM" sudo "$vm" cp -R /tmp/crashdesk-faults "$guest"
"$QVM" sudo "$vm" sh "$guest/dumper-setup.sh"

if [[ $mode == --delivery ]]; then
    "$QVM" sudo "$vm" mkdir "$guest/volume"
    python3 -B tests/target/fault_host.py delivery-host "$work" >"$work/host.log" 2>&1 &
    host_pid=$!
    wait_ready online 20
    guest_action start "$(cat "$work/port")"
    guest_action single >"$work/pids"
    wait_ready replayed 90 || {
        "$QVM" sudo "$vm" cat "$guest/agent.log" >&2 || :
        "$QVM" ssh "$vm" cat /dev/crashdesk >&2 || :
        exit 1
    }
    wait_drained
    python3 -B tests/target/fault_host.py verify-delivery "$work"
    exit
fi

"$QVM" put "$vm" "$work/fill_disk" "$QNX_TARGET/x86_64/sbin/mkqnx6fs" /tmp/crashdesk-faults
"$QVM" sudo "$vm" cp /tmp/crashdesk-faults/fill_disk "$guest"
guest_action prepare_disk

python3 -B tests/target/fault_host.py host "$work" >"$work/host.log" 2>&1 &
host_pid=$!
wait_ready outage 20
port=$(cat "$work/port")
guest_action start "$port"
guest_action single >"$work/pids"
guest_action retry
guest_action queue >"$work/pre-reboot"
test "$(wc -l <"$work/pre-reboot")" -eq 1

"$QVM" sudo "$vm" sync
"$QVM" down "$vm" >/dev/null
owns_vm=0
boot --keep
"$QVM" sudo "$vm" sh "$guest/dumper-setup.sh"
guest_action mount_disk
guest_action start "$port"
guest_action retry
guest_action queue >"$work/rebooted"
cmp -s "$work/pre-reboot" "$work/rebooted"
echo 'PASS application queue retained 1 report after reboot'

guest_action fill
guest_action pair >>"$work/pids"
wait_queued() {
    local attempt
    for attempt in {1..60}; do
        guest_action queue >"$work/queued" || return
        if [[ $(wc -l <"$work/queued") -eq 3 ]]; then return; fi
        sleep 1
    done
    return 1
}
wait_queued || :
guest_action release_disk
if [[ $(wc -l <"$work/queued") -ne 3 ]]; then
    wait_queued || :
fi
faults_ok=1
if [[ $(wc -l <"$work/queued") -ne 3 ]]; then
    echo "FAIL application queue: 3 crashes, $(wc -l <"$work/queued") reports" >&2
    guest_action status >&2
    faults_ok=0
else
    python3 -B tests/target/fault_host.py outage "$work" >"$work/outage.log" 2>&1 &
    outage_pid=$!
    wait_ready link-down 10 "$outage_pid" || { cat "$work/outage.log" >&2; exit 1; }
    if "$QVM" ssh "$vm" true >/dev/null 2>&1; then
        echo 'FAIL test guest was reachable with the network cut' >&2
        exit 1
    fi
    echo 'Application network outage in progress'
    wait "$outage_pid" || { cat "$work/outage.log" >&2; exit 1; }
    outage_pid=
    # The guest's network comes back a little after the host link does: wait until a login answers.
    for (( login=0; login<24; login++ )); do
        if "$QVM" ssh "$vm" true >/dev/null 2>&1; then break; fi
        sleep 5
    done
    guest_action queue >"$work/after-outage"
    cmp -s "$work/queued" "$work/after-outage"
    echo 'PASS application queue retained 3 reports through the outage'
fi

touch "$work/restore"
wait_ready online 20
wait_drained
python3 -B tests/target/fault_host.py verify "$work"
(( faults_ok ))
