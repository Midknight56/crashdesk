#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
QVM=${QVM:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/tools/qvm}
set -eo pipefail
cd "$(dirname "$0")/../.."
if [[ -z ${QNX_TARGET:-} ]]; then
    source ~/qnx800/qnxsdp-env.sh >/dev/null
fi
set -u
python3 -B -c 'import server.web'

vm=${CRASHDESK_VM:-crashdesk-g4}
[[ $vm =~ ^[a-z0-9][a-z0-9-]*$ ]] || { echo 'CRASHDESK_VM must be a plain machine name' >&2; exit 2; }
work=$(mktemp -d)
host_pid= owns_vm=0
cleanup() {
    local status=$?
    if [[ -n $host_pid ]]; then
        kill "$host_pid" 2>/dev/null || :
        wait "$host_pid" 2>/dev/null || :
    fi
    if (( status )); then
        if [[ -s $work/host.log ]]; then cat "$work/host.log" >&2; fi
        if (( owns_vm )); then
            "$QVM" sudo "$vm" cat /tmp/crashdesk-delivery/agent.log >&2 || :
            "$QVM" sudo "$vm" cat /dev/crashdesk >&2 || :
        fi
    fi
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    if [[ $work == /tmp/* && -d $work ]]; then rm -rf -- "$work"; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec 9>"/tmp/crashdesk-$vm.lock"
flock -n 9 || { echo 'Delivery test already running' >&2; exit 1; }

make -s OUT="$work/bin" "$work/bin/crashd" "$work/bin/null_write"
mkdir -p "$work/symbols/sources"
cp samples/crashers/null_write.c "$work/symbols/sources/"

# Forward to the real route. Withhold the first response after it commits.
# Send an incorrect receipt on the first replay. Hold retries until checked.
python3 -B - "$work" >"$work/host.log" 2>&1 <<'PY' &
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
from threading import Thread
from time import monotonic, sleep

from server.symbolize.store import push
from server.web import serve

root = Path(sys.argv[1])
store = root / "symbols"
assert push(root / "bin", store) >= 1
origin = root / "origin"
database = root / "reports.sqlite"
Thread(target=serve, args=("127.0.0.1", 0, database, store),
       kwargs={"on_ready": lambda server: origin.write_text(str(server.server_port))},
       daemon=True).start()
attempts = []


class Proxy(BaseHTTPRequestHandler):
    def do_POST(self):
        self.connection.settimeout(15)
        length = int(self.headers["Content-Length"])
        key = self.headers["Idempotency-Key"]
        capsule = self.rfile.read(length)
        assert len(capsule) == length
        deadline = monotonic() + 10
        while not origin.exists() and monotonic() < deadline:
            sleep(0.02)
        service = HTTPConnection("127.0.0.1", int(origin.read_text()), timeout=10)
        try:
            service.request("POST", self.path, capsule, {
                "Idempotency-Key": key, "Content-Type": self.headers["Content-Type"]})
            response = service.getresponse()
            code, body = response.status, response.read()
        finally:
            service.close()
        attempts.append((key, code))
        if len(attempts) == 1:
            assert code == 201, (code, body)
            (root / "posted.zip").write_bytes(capsule)
            (root / "posted").write_text(key)
            self.close_connection = True
            return
        assert key == attempts[0][0] and capsule == (root / "posted.zip").read_bytes()
        assert code == 200 and json.loads(body) == {"id": key}
        if not (root / "release").exists():
            body = b'{"id":"delivery:wrong"}'
            (root / "replay").touch()
        else:
            (root / "matched").touch()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


with HTTPServer(("127.0.0.1", 0), Proxy) as proxy:
    (root / "port").write_text(str(proxy.server_port))
    proxy.serve_forever()
PY
host_pid=$!
for attempt in {1..100}; do
    if [[ -s $work/port ]]; then break; fi
    kill -0 "$host_pid"
    sleep 0.1
done
[[ -s $work/port ]]

for attempt in {1..20}; do
    if "$QVM" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { up=1 } END { exit !up }'; then
        echo "$vm is already running" >&2
        exit 1
    fi
    owns_vm=1
    if "$QVM" up "$vm" >"$work/boot" 2>&1; then break; fi
    if ! grep -Eq 'stopped while booting|did not answer ssh' "$work/boot"; then owns_vm=0; fi
    if (( attempt < 20 )) && grep -Eq 'limit reached:| MB free in WSL' "$work/boot"; then
        sleep 30
        continue
    fi
    cat "$work/boot" >&2
    exit 1
done

cat >"$work/guest.sh" <<'GUEST'
#!/bin/sh
set -eu
cd /tmp/crashdesk-delivery
ulimit -c unlimited
fault() {
    status=0
    "$1" >sample.log 2>&1 &
    wait "$!" 2>/dev/null || status=$?
    test "$status" -eq 139
}
case "$1" in
    start)
        ./crashd --device delivery --queue "$PWD/queue" --server "http://10.0.2.2:$2" \
            --allow "$PWD/null_write" --mode full --keep-cores no --queue-cap 1048576 \
            >agent.log 2>&1 </dev/null &
        agent=$!
        for attempt in 1 2 3 4 5 6 7 8 9 10; do
            kill -0 "$agent" 2>/dev/null || { echo 'FAIL crashd did not start' >&2; exit 1; }
            if test -c /dev/crashdesk; then break; fi
            sleep 1
        done
        cat /dev/crashdesk >status
        grep -Fx 'mode=full' status
        grep -Fx 'keep_cores=no' status
        grep -Fx 'queue_cap=1048576' status
        grep -Fx "allow=$PWD/null_write" status
        fault ./null_write
        ;;
    pending)
        for attempt in 1 2 3 4 5; do
            cat /dev/crashdesk >status
            if grep -Eq '^last_upload_error=[1-9][0-9]*$' status; then break; fi
            sleep 1
        done
        grep -Fx 'queue_items=1' status
        grep -Eq '^last_upload_error=[1-9][0-9]*$' status
        test ! -e /data/var/dumper/null_write.core
        set -- queue/*.zip
        test "$#" -eq 1
        cp "$1" pending.zip
        chmod 644 pending.zip
        ;;
    drained)
        for attempt in 1 2 3 4 5; do
            cat /dev/crashdesk >status
            if grep -Fxq 'queue_items=0' status && grep -Fxq 'last_upload_error=0' status; then break; fi
            sleep 1
        done
        grep -Fx 'queue_items=0' status
        grep -Fx 'last_upload_error=0' status
        test -z "$(find queue -name '*.zip' -print)"
        mkdir other
        cp null_write other/null_write
        fault ./other/null_write
        for attempt in 1 2 3 4 5; do
            cat /dev/crashdesk >status
            if grep -Fxq 'excluded=1' status; then break; fi
            sleep 1
        done
        grep -Fx 'excluded=1' status
        grep -Fx 'queue_items=0' status
        test -s /data/var/dumper/null_write.core
        ;;
esac
GUEST

guest=/tmp/crashdesk-delivery
"$QVM" ssh "$vm" mkdir "$guest"
"$QVM" put "$vm" "$work/guest.sh" "$work/bin/crashd" "$work/bin/null_write" "$guest"
"$QVM" sudo "$vm" sh "$guest/guest.sh" start "$(cat "$work/port")"
wait_for() {
    for attempt in {1..90}; do
        if [[ -e $work/$1 ]]; then return; fi
        kill -0 "$host_pid"
        sleep 1
    done
    echo "FAIL missing $1 event" >&2
    return 1
}
wait_for replay
"$QVM" sudo "$vm" sh "$guest/guest.sh" pending
"$QVM" get "$vm" "$guest/pending.zip" "$work"
cmp "$work/posted.zip" "$work/pending.zip"
echo 'PASS lost reply and mismatched receipt preserve the queued bytes'
touch "$work/release"
wait_for matched
"$QVM" sudo "$vm" sh "$guest/guest.sh" drained

python3 -B - "$work" <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from urllib.request import urlopen

root = Path(sys.argv[1])
key = (root / "posted").read_text()
with closing(sqlite3.connect(root / "reports.sqlite")) as db:
    assert db.execute("SELECT id FROM web_receipts").fetchall() == [(key,)]
host = f"http://127.0.0.1:{(root / 'origin').read_text()}"
with urlopen(f"{host}/receipts/{key}", timeout=5) as response:
    href = response.read().decode().split('href="/groups/', 1)[1].split('"', 1)[0]
with urlopen(f"{host}/groups/{href}", timeout=5) as response:
    page = response.read().decode()
assert all(part in page for part in ("null_store", "null_write.c:5", "*address = 42;", "Receipts (1)"))
print("PASS T4: one durable receipt shows null_store at null_write.c:5")
PY
