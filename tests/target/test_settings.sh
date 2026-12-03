#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Settings through /dev/crashdesk: root writes "mode=full" or "mode=trace" and the status shows it.
# A bad value is refused and changes nothing. Usage: CRASHDESK_VM=<new machine name> bash tests/target/test_settings.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
QVM=${QVM:-$PWD/tools/qvm}
vm=${CRASHDESK_VM:?Set CRASHDESK_VM to your disposable test guest}
[[ $vm =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || { echo 'Invalid machine name' >&2; exit 2; }
set +u; source ~/qnx800/qnxsdp-env.sh >/dev/null; set -u
work=$(mktemp -d /tmp/crashdesk-settings.XXXXXXXX)
owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
fail() { echo "FAIL $*" >&2; exit 1; }

make -s OUT="$work" "$work/crashd"
owns_vm=1
"$QVM" up "$vm" >"$work/boot.log" 2>&1 || { cat "$work/boot.log" >&2; fail 'test guest unavailable'; }
guest=/tmp/crashdesk-settings
"$QVM" ssh "$vm" "mkdir -p $guest"
cat >"$work/start.sh" <<START
cd $guest
nohup ./crashd --device desk --queue $guest/queue --server http://10.0.2.2:9 --allow $guest/crashd \
    </dev/null >desk.log 2>&1 &
waitfor /dev/crashdesk 15
START
"$QVM" put "$vm" "$work/crashd" "$work/start.sh" "$guest"
"$QVM" sudo "$vm" "sh $guest/start.sh" </dev/null     || { "$QVM" sudo "$vm" "cat $guest/desk.log" >&2; fail "crashd did not start"; }

mode() { "$QVM" ssh "$vm" "cat /dev/crashdesk" | tr -d '\r' | awk -F= '$1 == "mode" { print $2 }'; }
[[ $(mode) == trace ]] || fail "default mode is $(mode), expected trace"
echo "PASS default: mode=trace"
"$QVM" sudo "$vm" "echo mode=full >/dev/crashdesk" || fail 'root could not write mode=full'
[[ $(mode) == full ]] || fail "after mode=full the status shows $(mode)"
echo "PASS write mode=full: status shows mode=full"
if "$QVM" sudo "$vm" "echo mode=fast >/dev/crashdesk" 2>/dev/null; then fail 'mode=fast was accepted'; fi
[[ $(mode) == full ]] || fail "a refused write changed the mode to $(mode)"
echo "PASS bad value refused: mode=fast rejected, mode still full"
"$QVM" sudo "$vm" "echo mode=trace >/dev/crashdesk" || fail 'root could not write mode=trace'
[[ $(mode) == trace ]] || fail "after mode=trace the status shows $(mode)"
echo "PASS write mode=trace: status shows mode=trace"
if "$QVM" ssh "$vm" "echo mode=full >/dev/crashdesk" 2>/dev/null; then fail 'an ordinary user changed the mode'; fi
[[ $(mode) == trace ]] || fail "an ordinary user's write changed the mode to $(mode)"
echo "PASS ordinary user refused: mode still trace"
perms=$("$QVM" ssh "$vm" "ls -l /dev/crashdesk" | tr -d '\r' | awk '{print $1}')
[[ $perms == crw-r--r--* ]] || fail "node permissions are $perms, expected owner write only"
echo "PASS only the owner may write: $perms"
echo "Settings test passed"
