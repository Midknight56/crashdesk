#!/usr/bin/env bash
QVM=${QVM:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)/tools/qvm}
set -euo pipefail

cd "$(dirname "$0")"
missing=0
for source in notify.c crash.c; do
    if [[ ! -f "$source" ]]; then
        printf 'FAIL: missing %s\n' "$source" >&2
        missing=1
    fi
done
if (( missing )); then
    exit 1
fi

fixture_dir=${1:-}
set +u
source ~/qnx800/qnxsdp-env.sh
set -u
build=$(mktemp -d)
vm=crashdesk-g2
owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then
        "$QVM" down "$vm" >&2 || status=1
    fi
    rm -f -- "$build/notify" "$build/crash" "$build/guest.sh"
    rmdir -- "$build"
    exit "$status"
}
trap cleanup EXIT
qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror -g -o "$build/notify" notify.c
qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror -g -o "$build/crash" crash.c -lslog2

cat >"$build/guest.sh" <<'GUEST'
set -eu
cd /tmp/crashdesk-check
ls -l /proc/dumper
pidin ar | grep '[d]umper'
ulimit -c unlimited

./notify >notify.out 2>&1 &
listener=$!
trap 'kill "$listener" 2>/dev/null || :; wait "$listener" 2>/dev/null || :' EXIT
tries=0
until grep -qx 'READY' notify.out; do
    if [ "$tries" -ge 15 ] || ! kill -0 "$listener" 2>/dev/null; then
        cat notify.out
        echo 'FAIL C1: listener did not register'
        exit 1
    fi
    tries=$((tries + 1))
    sleep 1
done
echo 'READY'

./crash >crash.out 2>&1 &
crashed=$!
status=0
wait "$crashed" 2>/dev/null || status=$?
cat crash.out
if [ "$status" -ne 139 ] || [ -d "/proc/$crashed" ]; then
    echo "FAIL: crash process $crashed did not exit with status 139 (status $status)"
    exit 1
fi
echo "Crash process $crashed exited with status $status"

slog2info -b crashtest >log.out
cat log.out
c4_ok=1
for line in 1 2 3; do
    if ! grep -Fxq "crashtest line $line" crash.out; then
        echo "FAIL: standard output is missing line $line"
        exit 1
    fi
    if ! grep -Eq "crashtest\.$crashed[[:space:]].*crashtest line $line$" log.out; then
        echo "FAIL C4: log is missing line $line for process $crashed"
        c4_ok=0
    fi
done
if [ "$c4_ok" -eq 1 ]; then
    echo 'PASS C4: all three log lines survived process exit'
fi

notice_pattern="^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z pid=$crashed path=/"
tries=0
until grep -Eq "$notice_pattern" notify.out; do
    if [ "$tries" -ge 15 ] || ! kill -0 "$listener" 2>/dev/null; then
        cat notify.out
        echo "FAIL C1: no dump path for process $crashed"
        exit 1
    fi
    tries=$((tries + 1))
    sleep 1
done
notice=$(grep -E "$notice_pattern" notify.out)
printf '%s\n' "$notice"
core=${notice#* path=}
if [ ! -s "$core" ]; then
    echo "FAIL C1: missing or empty core at $core"
    exit 1
fi
printf 'PASS C1: core bytes=%s\n' "$(wc -c <"$core" | tr -d ' ')"
# The transfer runs as the guest login user. Export only this test program's dump.
mkdir export
cp "$core" export/crash.core
chmod 644 export/crash.core
test "$c4_ok" -eq 1
GUEST

if "$QVM" list | awk -v name="$vm" '$1 == name && $2 == "active" { found = 1 } END { exit !found }'; then
    printf 'FAIL: %s is already running\n' "$vm" >&2
    exit 1
fi
owns_vm=1
"$QVM" up "$vm" >/dev/null
"$QVM" ssh "$vm" mkdir /tmp/crashdesk-check
"$QVM" put "$vm" "$build/notify" "$build/crash" "$build/guest.sh" /tmp/crashdesk-check
guest_status=0
output=$("$QVM" sudo "$vm" sh /tmp/crashdesk-check/guest.sh) || guest_status=$?
printf '%s\n' "$output"

expected=$(sed -n 's/^PASS C1: core bytes=//p' <<<"$output")
if [[ -n "$fixture_dir" && -n "$expected" ]]; then
    mkdir -p -- "$fixture_dir"
    "$QVM" get "$vm" /tmp/crashdesk-check/export/crash.core "$fixture_dir"
    cp -- "$build/crash" "$fixture_dir/crash"
    test "$(wc -c <"$fixture_dir/crash.core")" -eq "$expected"
    cmp "$build/crash" "$fixture_dir/crash"
fi
exit "$guest_status"
