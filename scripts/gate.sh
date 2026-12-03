#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -uo pipefail
cd "$(dirname "$0")/.."

gaming_check=${CRASHDESK_GAMING_CHECK:-}
if [[ -z $gaming_check ]]; then
    for parent in ../.. ../../..; do
        candidate="$parent/qnx-hackathon/tools/is-gaming.ps1"
        if [[ -f $candidate ]]; then
            gaming_check=$(realpath "$candidate")
            break
        fi
    done
fi
# The development PC has a check that holds the gate while its owner plays a game.
# Other machines do not have it, and run the gate without it.
if [[ -n $gaming_check && -f $gaming_check ]]; then
    if ! gaming_path=$(wslpath -w "$gaming_check"); then
        echo 'Gate stopped: game check unavailable' >&2
        exit 2
    fi
    if ! gaming=$(powershell.exe -NoProfile -NonInteractive -File "$gaming_path" 2>&1); then
        printf 'Gate stopped: %s\n' "${gaming%$'\r'}" >&2
        exit 2
    fi
    if [[ ${gaming%$'\r'} != free ]]; then
        echo 'Gate stopped: game check gave no clear result' >&2
        exit 2
    fi
fi

export CRASHDESK_VM
if [[ ! ${CRASHDESK_VM:-} =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]]; then
    echo 'Set CRASHDESK_VM to your disposable test guest' >&2
    exit 2
fi
if [[ -z ${QNX_TARGET:-} ]]; then
    set +u
    source ~/qnx800/qnxsdp-env.sh >/dev/null || exit 2
    set -u
fi
work=$(mktemp -d /tmp/crashdesk-gate.XXXXXXXX) || exit 2
child=
cleanup() {
    local status=$?
    if [[ -n $child ]]; then
        kill -TERM -- "-$child" 2>/dev/null || :
        wait "$child" 2>/dev/null || :
    fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

red=0 rows=0
gate_case() {
    rows=$((rows + 1))
    local id=$1 label=$2 output="$work/$1.out" evidence
    shift 2
    # Give the row its own process group so interrupts reach its guest cleanup.
    set -m
    "$@" >"$output" 2>&1 &
    child=$!
    set +m
    if wait "$child"; then
        evidence=$(awk '/^PASS / || /^Application counts: / {last=$0} END {print last}' "$output")
        printf '| %s | %s | GREEN | %s |\n' "$id" "$label" "${evidence:-Check passed}"
    else
        evidence=$(awk '/^FAIL / || /^Application counts: / {last=$0} END {print last}' "$output")
        printf '| %s | %s | RED | %s |\n' "$id" "$label" "${evidence:-Check returned an error}"
        red=$((red + 1))
        mkdir -p build/gate && cp -- "$output" "build/gate/$id.out" && echo "$id log kept: build/gate/$id.out" >&2
    fi
    child=
}
gate_todo() {
    printf '| %s | %s | RED | %s |\n' "$1" "$2" "$3"
    red=$((red + 1))
}

capture() {
    if ! bash scripts/make-cores.sh "$@" >"$work/capture.out" 2>&1; then
        echo 'FAIL fixture capture did not produce the expected files'
        return 1
    fi
}

base_cores() {
    export CRASHDESK_FIXTURES
    if [[ -n ${CRASHDESK_GATE_REUSE:-} ]]; then
        CRASHDESK_FIXTURES=$CRASHDESK_GATE_REUSE/cores
        return
    fi
    CRASHDESK_FIXTURES="$work/$1"
    capture "$CRASHDESK_FIXTURES"
}

group_cores() {
    export CRASHDESK_GROUP_CAPTURES
    if [[ -n ${CRASHDESK_GATE_REUSE:-} ]]; then
        CRASHDESK_GROUP_CAPTURES=$CRASHDESK_GATE_REUSE/group-captures
        return
    fi
    CRASHDESK_GROUP_CAPTURES="$work/group"
    local batch sample
    for batch in 1 2 3 4; do
        capture "$CRASHDESK_GROUP_CAPTURES/batch$batch" || return
    done
    for sample in null_write stack_overflow abort_call bad_free divide_zero; do
        capture "$CRASHDESK_GROUP_CAPTURES/$sample" "$sample" || return
    done
}

host_tests() {
    local row=$1 summary=$2 rc=0
    shift 2
    python3 -B -m pytest -q -p no:cacheprovider --junitxml="$work/$row.xml" "$@" >"$work/$row.pytest" 2>&1 || rc=$?
    python3 -B - "$work/$row.xml" "$rc" "$summary" <<'PY'
from pathlib import Path
import sys
from xml.etree import ElementTree

path, status, summary = sys.argv[1:]
if not Path(path).is_file():
    raise SystemExit("FAIL no test report")
cases = ElementTree.parse(path).findall(".//testcase")
skipped = sum(case.find("skipped") is not None for case in cases)
failed = sum(any(case.find(kind) is not None for kind in ("failure", "error")) for case in cases)
if int(status) or skipped or failed or not cases:
    raise SystemExit(f"FAIL {len(cases)} checks, {failed} failed, {skipped} skipped")
print(f"PASS {summary}, {len(cases)} checks")
PY
}

t1() {
    base_cores t1 || return
    host_tests T1 '9 crash files matched the debugger' tests/target/test_fresh_cores.py \
        tests/host/test_corefile.py::test_reference_covers_manifest \
        tests/host/test_corefile.py::test_module_paths_and_build_ids
}

t2() {
    base_cores t2 || return
    host_tests T2 '9 planted source lines' tests/host/test_symbols.py
}

t3() {
    base_cores t3 && group_cores || return
    host_tests T3 '50 crashes, 9 groups' 'tests/host/test_groups.py::test_captures_make_nine_groups[50]'
}

t6() {
    base_cores t6 || return
    host_tests T6 'New groups flagged' tests/host/test_ci.py
}

printf '| Test | Check | Result | Evidence |\n| --- | --- | --- | --- |\n'
gate_case F5 'Fresh guest core and installed command' bash tests/target/skeleton.sh
gate_case T1 'Signal, thread count and fault address in nine cores' t1
gate_case T2 'Nine planted functions and source lines' t2
gate_case T3 'Fifty crashes in nine groups' t3
gate_case T4 'Device to server with the source line' bash tests/target/test_faults.sh --delivery
gate_case T5 'No lost or doubled reports through faults' bash tests/target/test_faults.sh
gate_case T6 'CI flags new groups only' t6
gate_case T7 'Settings written through /dev/crashdesk' bash tests/target/test_settings.sh
gate_case T8 'Agent locks its abilities after start-up' bash tests/target/test_privilege.sh
printf '%s red of %s\n' "$red" "$rows"
(( red == 0 ))
