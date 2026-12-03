#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# crashd under full CPU load (method: evidence/priority/METHOD.md). Busy loops at priority 9
# fill both CPUs. crashd above the load (priority 12) must capture every crash; below the load
# (priority 8) it must capture none within the timeout. Times are our crashd's own work on QEMU.
# Usage: CRASHDESK_VM=<new machine name> bash tests/target/test_priority.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
QVM=${QVM:-$PWD/tools/qvm}
vm=${CRASHDESK_VM:?Set CRASHDESK_VM to your disposable test guest}
[[ $vm =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || { echo 'Invalid machine name' >&2; exit 2; }
set +u; source ~/qnx800/qnxsdp-env.sh >/dev/null; set -u
work=$(mktemp -d /tmp/crashdesk-priority.XXXXXXXX)
owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
fail() { echo "FAIL $*" >&2; exit 1; }

count=10 timeout=20
make -s OUT="$work" "$work/crashd" "$work/null_write"
qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror tests/target/crashtime.c -o "$work/crashtime"
owns_vm=1
"$QVM" up "$vm" >"$work/boot.log" 2>&1 || { cat "$work/boot.log" >&2; fail 'test guest unavailable'; }
guest=/tmp/crashdesk-priority
"$QVM" ssh "$vm" "mkdir -p $guest"
cat >"$work/run.sh" <<GUEST
cd $guest
ulimit -c unlimited
echo "cpus \$(pidin info | grep -c '^Processor')"
condition() {
    name=\$1 priority=\$2 load=\$3
    on -p \$priority ./crashd --device prio --queue $guest/queue-\$name --server http://10.0.2.2:9 \
        --allow $guest/null_write </dev/null >crashd-\$name.log 2>&1 &
    agent=\$!
    waitfor /dev/crashdesk 15 || { echo "\$name crashd did not start"; cat crashd-\$name.log; return 1; }
    loads=
    if [ "\$load" = load ]; then
        for cpu in 1 2; do
            on -p 9 sh -c 'while :; do :; done' &
            loads="\$loads \$!"
        done
        sleep 1
    fi
    on -p 20 ./crashtime $guest/null_write 11 $count $timeout | sed "s/^/\$name /"
    for pid in \$loads; do kill \$pid; done
    kill \$agent
    wait \$agent 2>/dev/null || :
    for i in 1 2 3 4 5 6 7 8 9 10; do test -e /dev/crashdesk || break; sleep 1; done
}
condition quiet-p12 12 none
condition load-p12 12 load
condition load-p8 8 load
GUEST
"$QVM" put "$vm" "$work/crashd" "$work/null_write" "$work/crashtime" "$work/run.sh" "$guest"
# Build and boot run outside the shared timing lock. Only the timed step holds it.
# Wait outside the lock for 8 or fewer active test machines, take the lock, check again
# at once, and let it go straight away if the count rose, so the lock never sits idle.
# A failed, empty or slow machine list counts as no room (tests/target/test_room.sh).
source tests/target/room.sh
active() { active_machines || echo unknown; }
exec 9>/tmp/qnx-timing.lock
while :; do
    until has_room 8; do sleep 30; done
    flock 9
    has_room 8 && break
    flock -u 9
done
echo "active test machines at start of the timed step: $(active)"
"$QVM" sudo "$vm" "sh $guest/run.sh" </dev/null | tr -d '\r' >"$work/out.txt" || { cat "$work/out.txt" >&2; fail 'guest run failed'; }
echo "active test machines at end of the timed step: $(active)"
flock -u 9
cat "$work/out.txt"

summary() {
    awk -v name="$1" '
        $1 == name && /captured last_capture_us=/ { split($NF, kv, "="); c++; if (kv[2] > 0) v[++n] = kv[2] }
        $1 == name && /not captured/ { missed++ }
        END {
            for (i = 1; i <= n; i++) for (j = i + 1; j <= n; j++) if (v[j] < v[i]) { t = v[i]; v[i] = v[j]; v[j] = t }
            median = n ? (n % 2 ? v[(n + 1) / 2] : (v[n / 2] + v[n / 2 + 1]) / 2) : 0
            printf "%d %d %d %d\n", c + 0, missed + 0, median, n ? v[n] : 0
        }' "$work/out.txt"
}
read -r q_n q_miss q_med q_max < <(summary quiet-p12)
read -r l_n l_miss l_med l_max < <(summary load-p12)
read -r b_n b_miss _ _ < <(summary load-p8)
echo "quiet-p12: $q_n of $count captured, median ${q_med} us, slowest ${q_max} us"
echo "load-p12: $l_n of $count captured, median ${l_med} us, slowest ${l_max} us"
echo "load-p8: $b_n of $count captured within $timeout s"
(( q_n == count )) || fail "no load: $q_n of $count captured"
(( l_n == count )) || fail "under load at priority 12: $l_n of $count captured"
(( b_n == 0 )) || fail "under load at priority 8: $b_n of $count captured, expected none"
echo "PASS crashd above the load captured $l_n of $count under full CPU load (median ${l_med} us); below the load it captured $b_n"
