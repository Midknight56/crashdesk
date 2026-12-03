#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
mode=${1:?pass the capture mode}
take=${2:?pass the capture folder}
cd "$root"
export PYTHONDONTWRITEBYTECODE=1

if [[ $mode == dry ]]; then
    script -qef -m classic -O "$take/host.log" -T "$take/host.time" \
        -c 'bash -xc "make -s -C tests/host test"'
    exit
fi
[[ $mode == live ]]

vm=${CRASHDESK_FILM_VM:-crashdesk-g50}
qvm=$root/tools/qvm
guest=/tmp/crashdesk-film
work=$(mktemp -d /tmp/crashdesk-film.XXXXXXXX)
server_pid=
owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then
        "$qvm" down "$vm" >/dev/null || status=1
        if "$qvm" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { found=1 } END { exit !found }'; then
            echo "Guest still active: $vm" >&2
            status=1
        fi
    fi
    if [[ -n $server_pid ]]; then
        kill "$server_pid" 2>/dev/null || :
        wait "$server_pid" 2>/dev/null || :
    fi
    if (( status )); then
        cp "$work/"*.log "$take/" 2>/dev/null || :
    fi
    [[ $work == /tmp/crashdesk-film.* ]] && rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

set +u
source ~/qnx800/qnxsdp-env.sh >"$work/kit.log" 2>&1
set -u
exec 9>"/tmp/crashdesk-$vm.lock"
flock -n 9
if "$qvm" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { found=1 } END { exit !found }'; then
    echo "Guest already in use: $vm" >&2
    exit 1
fi

mkdir -p "$work/bin" "$work/symbols/sources"
make -s OUT="$work/bin" "$work/bin/crashd" "$work/bin/null_write" "$work/bin/abort_call"
qcc -Vgcc_ntox86_64 tests/firstchecks/C1/notify.c -o "$work/bin/notify"
qcc -Vgcc_ntox86_64 film/with_log.c -o "$work/bin/with_log" -lslog2
cp samples/crashers/{null_write,abort_call}.c "$work/symbols/sources/"
python3 -m venv "$work/env"
cp -R server "$work/server"
"$work/env/bin/python" -m pip install "$work/server" playwright >"$work/setup.log" 2>&1
"$work/env/bin/python" -B -c 'import sys; sys.path.insert(0, "film"); import capture; capture.browser_path()'
"$work/env/bin/crashdesk" symbols push "$work/bin" --store "$work/symbols"
"$work/env/bin/python" -u film/capture.py serve "$work" >"$work/server.log" 2>&1 &
server_pid=$!
for attempt in {1..100}; do
    [[ ! -s $work/port ]] || break
    kill -0 "$server_pid"
    sleep 0.1
done
[[ -s $work/port ]]
port=$(cat "$work/port")

cat >"$work/start.sh" <<EOF
uname -a
cd $guest
nohup ./notify >notices 2>&1 </dev/null &
nohup ./crashd --device desk --queue $guest/queue --server http://10.0.2.2:$port \\
    --allow $guest/null_write --allow $guest/abort_call \\
    --mode full </dev/null >desk.log 2>&1 &
waitfor /dev/crashdesk 15 || exit 1
cat /dev/crashdesk
EOF
cat >"$work/show.sh" <<'EOF'
# Print each command after the guest prompt, then run it in this shell.
exec 2>&1
prompt="$(hostname)# "
command=
while IFS= read -r line || [ -n "$line" ]; do
    if [ -z "$command" ]; then printf '%s%s\n' "$prompt" "$line"; else printf '> %s\n' "$line"; fi
    case $line in
        *\\) command="$command${line%?}"; continue ;;
    esac
    eval "$command$line"
    command=
done
EOF
cat >"$work/first.sh" <<'EOF'
cd /tmp/crashdesk-film
ulimit -c unlimited
./with_log ./null_write &
child=$!
wait "$child"; status=$?
echo "exit status $status"
echo "$child" >last.pid
test "$status" -eq 139
EOF
cat >"$work/repeat.sh" <<'EOF'
set -eu
cd /tmp/crashdesk-film
ulimit -c unlimited
"./$1" &
child=$!
status=0
wait "$child" || status=$?
echo "exit status $status"
echo "$child" >last.pid
test "$status" -eq "$2"
EOF

owns_vm=1
if ! "$qvm" up "$vm" >"$work/boot.log" 2>&1; then
    if grep -Fq 'is already up' "$work/boot.log"; then owns_vm=0; fi
    echo "Guest unavailable. See $take/boot.log" >&2
    exit 1
fi
"$qvm" ssh "$vm" "mkdir -p $guest"
"$qvm" put "$vm" "$work/bin/"{crashd,notify,with_log,null_write,abort_call} \
    "$work/"{show,start,first,repeat}.sh "$guest"
# The capsule keeps stacks, not library code: push the device's own libraries so traces unwind through them.
mkdir -p "$work/device-libs"
"$qvm" get "$vm" /proc/boot/libc.so.6 "$work/device-libs/"
"$work/env/bin/crashdesk" symbols push "$work/device-libs" --store "$work/symbols"
"$work/env/bin/python" -u film/capture.py take "$work" "$take" "$qvm" "$vm"
