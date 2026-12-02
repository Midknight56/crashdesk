#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cd "$(dirname "$0")/../.."
fixtures=$(mktemp -d)
trap 'rm -f -- "$fixtures/null_write.core" "$fixtures/null_write"; rmdir -- "$fixtures"' EXIT
bash scripts/make-cores.sh "$fixtures" null_write
report=$(crashdesk read "$fixtures/null_write.core")
printf '%s\n' "$report"
grep -Fxq 'Signal: 11' <<<"$report"
grep -Fxq 'Threads: 1' <<<"$report"
echo 'PASS signal 11, threads 1'
