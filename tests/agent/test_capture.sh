#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
QVM=${QVM:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/tools/qvm}
set -eo pipefail
cd "$(dirname "$0")/../.."
if [[ -z ${QNX_TARGET:-} ]]; then
    source ~/qnx800/qnxsdp-env.sh >/dev/null
fi
set -u
python3 -B -c 'import server.capsule'

vm=${CRASHDESK_VM:-crashdesk-g3}
[[ $vm =~ ^crashdesk-g[0-9]+$ ]] || { echo 'Use a crashdesk-gN machine' >&2; exit 2; }
build=$(mktemp -d)
owns_vm=0
cleanup() {
    local status=$?
    if (( owns_vm )); then "$QVM" down "$vm" >/dev/null || status=1; fi
    rm -rf -- "$build"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec 9>"/tmp/crashdesk-$vm.lock"
flock -n 9 || { echo 'Capture already running' >&2; exit 1; }

cat >"$build/sample.c" <<'C'
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/slog2.h>

static volatile unsigned char *volatile crash_address;

static void fault(void)
{
    volatile unsigned char marker[8];
    marker[0] = 0x76;
    marker[1] = 0x23;
    marker[2] = 0xef;
    marker[3] = 0x98;
    marker[4] = 0xbe;
    marker[5] = 0x34;
    marker[6] = 0x12;
    marker[7] = 0x5a;
    *crash_address = marker[0];
}

static void *run(void *arg)
{
    if (arg) {
        const slog2_buffer_set_config_t config = {
            .buffer_set_name = "capture.test",
            .num_buffers = 1,
            .verbosity_level = SLOG2_INFO,
            .buffer_config = {{.buffer_name = "events", .num_pages = 2}},
        };
        slog2_buffer_t buffer;
        if (slog2_register(&config, &buffer, 0) == -1 ||
            slog2c(buffer, 1, SLOG2_INFO, arg) == -1)
            exit(2);
    }
    fault();
    return NULL;
}

int main(int argc, char **argv)
{
    pthread_t thread;
    if (pthread_create(&thread, NULL, run, argc == 2 ? argv[1] : NULL) != 0)
        return 2;
    pthread_join(thread, NULL);
    return 3;
}
C

cat >"$build/listener.c" <<'C'
#include "capsule.h"
#include <errno.h>
#include <stdio.h>
#include <string.h>

extern int cd_read_log_tail(int pid, char *out, size_t size) __attribute__((weak));

static int capture(int pid, const char *path, void *context)
{
    (void)context;
    const char *file = strrchr(path, '/');
    file = file ? file + 1 : path;
    char output[96], crash_id[64], log[1024];
    const char *const allowed[] = {"full", "trace", "silent"};
    for (size_t i = 0; i < sizeof(allowed) / sizeof(allowed[0]); ++i) {
        char expected[32];
        snprintf(expected, sizeof(expected), "%s.core", allowed[i]);
        if (strcmp(file, expected) != 0)
            continue;
        enum cd_mode mode = i == 1 ? CD_TRACE : CD_FULL;
        int error = 0;
        if (mode == CD_FULL) {
            error = cd_read_log_tail ? cd_read_log_tail(pid, log, sizeof(log)) : ENOSYS;
            if (error)
                return error;
        }
        snprintf(crash_id, sizeof(crash_id), "%s_%d", allowed[i], pid);
        snprintf(output, sizeof(output), "%s.zip", allowed[i]);
        struct cd_report report = {"test_device", crash_id, path,
                                    mode == CD_TRACE ? "private trace text" : log, mode};
        error = cd_build_capsule(&report, output);
        if (error)
            return error;
        printf("CAPTURE %d %s\n", pid, allowed[i]);
        fflush(stdout);
        return 0;
    }
    printf("EXCLUDED %d\n", pid);
    fflush(stdout);
    return 0;
}

int main(void)
{
    int error = cd_watch_notices(capture, NULL);
    if (error)
        fprintf(stderr, "capture listener: %s\n", strerror(error));
    return error != 0;
}
C

cat >"$build/guest.sh" <<'GUEST'
set -eu
cd /tmp/crashdesk-capture
ulimit -c unlimited
./listener >listener.out 2>&1 &
listener=$!
trap 'kill "$listener" 2>/dev/null || :; wait "$listener" 2>/dev/null || :' EXIT
sleep 1
if ! kill -0 "$listener" 2>/dev/null; then
    cat listener.out
    exit 1
fi
run_case() {
    name=$1
    shift
    "./$name" "$@" >"$name.out" 2>&1 &
    pid=$!
    status=0
    wait "$pid" 2>/dev/null || status=$?
    if [ "$status" -ne 139 ]; then
        echo "$name exited with status $status"
        cat "$name.out"
        exit 1
    fi
    want="CAPTURE $pid $name"
    if [ "$name" = excluded ]; then want="EXCLUDED $pid"; fi
    tries=0
    until grep -Fxq "$want" listener.out; do
        if [ "$tries" -ge 20 ] || ! kill -0 "$listener" 2>/dev/null; then
            echo "Missing $want"
            cat listener.out
            exit 1
        fi
        sleep 1
        tries=$((tries + 1))
    done
    echo "$pid" >"$name.pid"
}
run_case excluded private_excluded_log
test ! -e excluded.zip
run_case full log_from_allowed_full
run_case trace log_from_allowed_trace
run_case silent
set -- ./*.zip
test "$#" -eq 3
chmod 644 ./*.zip ./*.pid
GUEST

qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror -g -fno-omit-frame-pointer -mno-red-zone \
    -Wl,--build-id "$build/sample.c" -lslog2 -o "$build/full"
for name in excluded trace silent; do cp "$build/full" "$build/$name"; done
qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror -Iagent/core \
    "$build/listener.c" agent/core/capsule.c agent/qnx/dumper_notice.c -o "$build/listener"

for attempt in {1..20}; do
    if "$QVM" list | awk -v vm="$vm" '$1 == vm && $2 == "active" { up=1 } END { exit !up }'; then
        echo "$vm is already running" >&2
        exit 1
    fi
    owns_vm=1
    if "$QVM" up "$vm" >"$build/boot" 2>&1; then break; fi
    if ! grep -Eq 'stopped while booting|did not answer ssh' "$build/boot"; then owns_vm=0; fi
    if (( attempt < 20 )) && grep -Eq 'limit reached:| MB free in WSL' "$build/boot"; then
        sleep 30
        continue
    fi
    cat "$build/boot" >&2
    exit 1
done
guest=/tmp/crashdesk-capture
"$QVM" ssh "$vm" mkdir "$guest"
"$QVM" put "$vm" "$build"/{guest.sh,listener,excluded,full,trace,silent} "$guest"
"$QVM" sudo "$vm" sh "$guest/guest.sh"
for name in full trace silent; do
    "$QVM" get "$vm" "$guest/$name.zip" "$build"
    "$QVM" get "$vm" "$guest/$name.pid" "$build"
done
"$QVM" down "$vm" >/dev/null
owns_vm=0

python3 -B - "$build" <<'PY'
import json
import struct
import sys
from pathlib import Path
from zipfile import ZipFile

from elftools.elf.elffile import ELFFile
from server.capsule import read_capsule

root = Path(sys.argv[1])
marker = struct.pack("<Q", 0x5A1234BE98EF2376)
with (root / "full").open("rb") as program:
    elf = ELFFile(program)
    build_id, = (note["n_desc"] for note in elf.get_section_by_name(".note.gnu.build-id").iter_notes()
                if note["n_type"] == "NT_GNU_BUILD_ID")

for name in ("full", "trace", "silent"):
    path = root / f"{name}.zip"
    pid = int((root / f"{name}.pid").read_text())
    report = read_capsule(path)
    assert report.idempotency_key == f"test_device:{name}_{pid}"
    assert (report.signal, report.thread_count, report.fault_tid, report.fault_address) == (11, 2, 2, 0)
    assert any(m.path.endswith(f"/{name}") and m.build_id == build_id for m in report.modules)
    fault = next(t for t in report.threads if t.tid == report.fault_tid)
    with ZipFile(path) as archive:
        meta = json.loads(archive.read("meta.json"))
        assert archive.testzip() is None
        assert all(info.compress_type == 0 for info in archive.infolist())
        if name == "trace":
            assert meta["mode"] == "trace"
            assert not report.memory and not report.log_tail and not meta["stacks"]
            assert marker not in b"".join(archive.read(n) for n in archive.namelist())
            assert len(fault.frames) >= 2 and fault.frames[0].pc == fault.registers.pc
        else:
            assert meta["mode"] == "full"
            stack, = (m for m in report.memory if m.address == fault.registers.sp)
            assert marker in stack.data and len(stack.data) <= 65536
    if name == "full":
        assert "log_from_allowed_full" in report.log_tail
        assert "private_excluded_log" not in report.log_tail
    else:
        assert not report.log_tail
    print(f"PASS {name}: capture key, fault thread and collection policy")
print("PASS excluded process: no capsule")

# Inflate one note so the members alone fit but the complete ZIP would exceed the cap.
with ZipFile(root / "full.zip") as archive:
    notes = archive.read("notes.bin")
size = 16 * 1024 * 1024 - 64
note = struct.pack("<3I4s", 4, size - len(notes) - 16, 0xFE, b"QNX\0")
header = struct.pack("<16sHHI3QI6H", b"\x7fELF\x02\x01\x01", 4, 62, 1,
                     0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
segment = struct.pack("<II6Q", 4, 0, 120, 0, 0, size, size, 4)
with (root / "cap.core").open("wb") as stream:
    stream.write(header + segment + notes + note)
    stream.truncate(120 + size)
PY

cat >"$build/cap.c" <<'C'
#include "capsule.h"
#include <errno.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    if (argc != 3)
        return 2;
    const struct cd_report report = {"test_device", "cap", argv[1], "", CD_FULL};
    int error = cd_build_capsule(&report, argv[2]);
    if (error != EFBIG) {
        fprintf(stderr, "expected archive cap error, got %d\n", error);
        return 1;
    }
    return 0;
}
C
cc -std=c11 -Wall -Wextra -Werror -Iagent/core \
    "$build/cap.c" agent/core/capsule.c -o "$build/cap"
"$build/cap" "$build/cap.core" "$build/unpublished.zip"
test ! -e "$build/unpublished.zip"
printf '%s' previous >"$build/published.zip"
"$build/cap" "$build/cap.core" "$build/published.zip"
test "$(cat "$build/published.zip")" = previous
test -z "$(find "$build" -maxdepth 1 -name '*.tmp*' -print)"
echo 'PASS archive cap and atomic publication'
