#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run every command of the codelab, in order, from a fresh clone of this repo, and check what it prints.
# Usage: codelab/check.sh <new machine name>     (needs QVM_IMG and the QNX SDP at ~/qnx800; port 8000 free)
set -uo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
guide=$repo/codelab/markdown/qnx-crash-to-source-line/qnx-crash-to-source-line.md
name=${1:?usage: codelab/check.sh <new machine name>}
: "${QVM_IMG:?Set QVM_IMG to the quick start output folder}"
work=$(mktemp -d /tmp/crashdesk-codelab.XXXXXXXX)
log=$work/run.log
# The commands exactly as the guide shows them. The package install line is skipped (it needs sudo),
# the clone uses this checkout, the image path and the machine name come from the caller.
awk '/^```bash$/ {on=1; next} /^```$/ {on=0} on' "$guide" \
    | grep -v '^sudo apt install' \
    | sed -e "s|^git clone [^ ]* crashdesk$|git clone -q '$repo' crashdesk|" \
          -e "s|export QVM_IMG=/path/to/quickstart/output|export QVM_IMG='$QVM_IMG'|" \
          -e "s|lab-1|$name|g" > "$work/steps.sh"
grep -q "^git clone -q '$repo' crashdesk$" "$work/steps.sh" \n    || { echo "FAIL codelab: the guide's clone line was not found"; exit 1; }
# A clone must never wait for a password.
(cd "$work" && GIT_TERMINAL_PROMPT=0 bash "$work/steps.sh") >"$log" 2>&1
"$work/crashdesk/tools/qvm" down "$name" >/dev/null 2>&1 || true
expect=('exit status 139' 'queue_items=0' 'null_write.c')
at=0
for text in "${expect[@]}"; do
    line=$(tail -n +"$((at + 1))" "$log" | grep -n -F -m1 -- "$text" | cut -d: -f1)
    if [[ -z $line ]]; then echo "FAIL codelab: '$text' not printed in order (log: $log)"; exit 1; fi
    at=$((at + line))
done
echo "PASS codelab: every command ran from a fresh clone; the crash reached the page with null_write.c"
