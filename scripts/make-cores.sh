#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
QVM=${QVM:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/tools/qvm}
set -eo pipefail
cd "$(dirname "$0")/.."
source ~/qnx800/qnxsdp-env.sh >/dev/null
set -u

vm=${CRASHDESK_VM:-crashdesk-1}
[[ $vm =~ ^[a-z0-9][a-z0-9-]*$ ]] || { echo "Invalid machine name" >&2; exit 2; }
default=/mnt/d/Projects/qnx-entries/_shared/crashdesk-fixtures/cores
out=$(realpath -m -- "${1:-$default}")
case "$out/" in "$PWD/"*) echo "Fixture folder must be outside the checkout" >&2; exit 2;; esac
mapfile -t all < <(python3 -c 'import json; print(*(r["name"] for r in json.load(open("samples/crashers/expected.json"))), sep="\n")')
(( ${#all[@]} == 9 ))
names=("${all[@]}")
if (( $# > 2 )); then echo 'usage: make-cores.sh [folder [sample]]' >&2; exit 2; fi
if (( $# == 2 )); then
    printf '%s\n' "${all[@]}" | grep -Fxq -- "$2" || { echo "Unknown sample" >&2; exit 2; }
    names=("$2")
fi
mkdir -p -- "$out"
# Serialize writers to the same folder even when they use different guests.
exec 8<"$out"
flock -n 8 || { echo "Fixture folder is in use" >&2; exit 1; }
artifacts=()
for name in "${names[@]}"; do
    artifacts+=("$name" "$name.core")
    if [[ $name == shared_library ]]; then artifacts+=(libfixture.so); fi
done
for file in "${artifacts[@]}"; do
    [[ ! -e "$out/$file" && ! -L "$out/$file" ]] || { echo "Fixture already exists: $file" >&2; exit 1; }
done
build=$(mktemp -d)
stage=$(mktemp -d -- "$out/.capture.XXXXXXXX")
owns_vm=0
cleanup() {
    rc=$?
    if (( owns_vm )); then "$QVM" down "$vm" || rc=1; fi
    rm -rf -- "$stage" "$build"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec 9>"/tmp/crashdesk-$vm.lock"
flock -n 9 || { echo "Capture already running" >&2; exit 1; }
make -s OUT="$build" all
qcc -Vgcc_ntox86_64 tests/firstchecks/C1/notify.c -o "$build/notify"
cat > "$build/capture.sh" <<'GUEST'
# SPDX-License-Identifier: Apache-2.0
set -eu
cd /tmp/crashdesk
export LD_LIBRARY_PATH=$PWD
ulimit -c unlimited
./notify >notices 2>&1 &
listener=$!
trap 'kill "$listener" 2>/dev/null || :; wait "$listener" 2>/dev/null || :' EXIT
tries=0
until grep -qx READY notices; do
    [ "$tries" -lt 20 ] && kill -0 "$listener" || { cat notices; exit 1; }
    tries=$((tries+1))
    sleep 1
done
for name do
    "./$name" >"$name.out" 2>&1 &
    child=$!
    status=0
    wait "$child" 2>/dev/null || status=$?
    if [ "$status" -le 128 ]; then echo "$name exited $status without a signal"; exit 1; fi
    tries=0
    until path=$(sed -n "s/^.* pid=$child path=//p" notices) && [ -n "$path" ]; do
        [ "$tries" -lt 20 ] || { echo "No notice for $name"; cat "$name.out"; exit 1; }
        tries=$((tries+1))
        sleep 1
    done
    test -s "$path"
    cp "$path" "$name.core"
    chmod 644 "$name.core"
    echo "Captured $name"
done
GUEST
# A boot can start the unit before reporting a transport error.
for attempt in {0..15}; do
    if "$QVM" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { up=1 } END { exit !up }'; then
        echo "$vm is already running" >&2
        exit 1
    fi
    owns_vm=1
    if "$QVM" up "$vm" >"$build/boot" 2>&1; then owns_vm=1; break; fi
    if ! grep -Eq 'stopped while booting|did not answer ssh' "$build/boot"; then owns_vm=0; fi
    if grep -Eq 'limit reached:| MB free in WSL' "$build/boot"; then
        if (( attempt < 15 )); then sleep 120; continue; fi
    fi
    cat "$build/boot" >&2
    exit 1
done
guest=/tmp/crashdesk
"$QVM" ssh "$vm" mkdir "$guest"
send=("$build/notify" "$build/capture.sh")
for name in "${names[@]}"; do
    send+=("$build/$name")
    cp -- "$build/$name" "$stage/"
    if [[ $name == shared_library ]]; then
        send+=("$build/libfixture.so")
        cp -- "$build/libfixture.so" "$stage/"
    fi
done
"$QVM" put "$vm" "${send[@]}" "$guest"
"$QVM" sudo "$vm" sh "$guest/capture.sh" "${names[@]}"
for name in "${names[@]}"; do
    "$QVM" get "$vm" "$guest/$name.core" "$stage/"
    test -s "$stage/$name.core"
done
for file in "${artifacts[@]}"; do mv -- "$stage/$file" "$out/$file"; done
printf 'Saved %s core file(s) and matching symbols in %s\n' "${#names[@]}" "$out"
