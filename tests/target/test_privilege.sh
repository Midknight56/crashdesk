#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# crashd locks its abilities after start-up: root keeps only file access and three abilities
# (load the shared libraries, open a socket), a call to change to another user is refused, and a crash is still captured.
# Usage: CRASHDESK_VM=<new machine name> bash tests/target/test_privilege.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
QVM=${QVM:-$PWD/tools/qvm}
vm=${CRASHDESK_VM:?Set CRASHDESK_VM to your disposable test guest}
[[ $vm =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || { echo 'Invalid machine name' >&2; exit 2; }
set +u; source ~/qnx800/qnxsdp-env.sh >/dev/null; set -u
work=$(mktemp -d /tmp/crashdesk-privilege.XXXXXXXX)
owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
fail() { echo "FAIL $*" >&2; exit 1; }

make -s OUT="$work" "$work/crashd" "$work/null_write"
owns_vm=1
"$QVM" up "$vm" >"$work/boot.log" 2>&1 || { cat "$work/boot.log" >&2; fail 'test guest unavailable'; }
guest=/tmp/crashdesk-privilege
"$QVM" ssh "$vm" "mkdir -p $guest"
cat >"$work/start.sh" <<START
cd $guest
nohup ./crashd --device lock --queue $guest/queue --server http://10.0.2.2:9 --allow $guest/null_write \
    </dev/null >desk.log 2>&1 &
waitfor /dev/crashdesk 15
START
"$QVM" put "$vm" "$work/crashd" "$work/null_write" "$work/start.sh" "$guest"
"$QVM" sudo "$vm" "sh $guest/start.sh" </dev/null || { "$QVM" sudo "$vm" "cat $guest/desk.log" >&2; fail 'crashd did not start'; }
sleep 2

pid=$("$QVM" sudo "$vm" 'pidin -p crashd -F "%a"' | tr -d '\r' | awk '$1 ~ /^[0-9]+$/ { n++; p = $1 } END { if (n == 1) print p }')
[[ -n $pid ]] || fail 'crashd is not running'

# pidin flags per ability: R = root may use it, N = an ordinary user may, L = locked, I = inherited.
abilities=$("$QVM" sudo "$vm" "pidin -p $pid abilities" | tr -d '\r')
awk '
    BEGIN { required["prot_exec"] = 1; required["map_fixed"] = 1; required["network/jailroot"] = 1 }
    $1 == "spawn_setuid" && $2 ~ /^--L/ { nospawn = 1 }
    $1 == "setuid" && $2 ~ /^--L/ { nosetuid = 1 }
    $1 == "eol" && $2 ~ /^[D-]-L/ { locked = 1 }
    $2 ~ /^R/ {
        if (!($1 in required) || substr($2, 3, 1) != "L") extra = 1
        delete required[$1]
    }
    END { for (name in required) missing = 1; exit !(nospawn && nosetuid && locked && !extra && !missing) }
' <<<"$abilities" || fail "crashd abilities are not the locked list:"$'\n'"$abilities"
echo "PASS abilities locked for root too: only prot_exec, map_fixed and network/jailroot; spawn_setuid and setuid denied"
printf '%s
' "$abilities" | awk 'NR == 1 || $1 ~ /^(prot_exec|map_fixed|network\/jailroot|spawn_setuid|setuid|iofunc\/read|eol)$/ { print "  " $0 }'

log() { "$QVM" sudo "$vm" "cat $guest/desk.log" | tr -d '\r'; }
log | grep -q 'a call to change to another user was refused' || fail "no refused call in the log:"$'\n'"$(log)"
echo "PASS refused call: $(log | grep -m1 'refused')"

"$QVM" ssh "$vm" "cd $guest && ulimit -c unlimited && ./null_write" >/dev/null 2>&1 || :
status() { "$QVM" ssh "$vm" "cat /dev/crashdesk" | tr -d '\r'; }
for _ in $(seq 1 20); do
    status | grep -qx 'queue_items=1' && break
    sleep 1
done
text=$(status)
grep -qx 'queue_items=1' <<<"$text" && grep -qx 'last_capture_error=0' <<<"$text" \
    || fail "the crash was not captured under the lock:"$'\n'"$text"
echo "PASS a crash is still captured under the lock: queue_items=1, last_capture_error=0"
echo "Privilege test passed"
