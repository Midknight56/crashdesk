#!/bin/bash
# gate-lib.sh: shared helpers for scripts/gate.sh. Prints one table and saves it to evidence/.
#   gate_begin "<entry name>"
#   gate_case T1 "what it checks" <command...>   # PASS if the command exits 0; its last output line is the number
#   gate_todo T5 "what it will check"            # planned, not built yet: counts as RED
#   gate_end                                     # prints the table, writes evidence/gate-<time>.md, exits 1 if any RED
GATE_ROWS=(); GATE_RED=0; GATE_NAME=""
gate_begin() { GATE_NAME=$1; GATE_T0=$(date +%s); GATE_ROWS=(); GATE_RED=0; }
gate_case() {
  local id=$1 what=$2; shift 2
  local out rc t0=$(date +%s)
  out=$("$@" 2>&1); rc=$?
  local last; last=$(printf '%s\n' "$out" | grep -v '^\s*$' | tail -1 | tr '|' '/' | cut -c1-80)
  if [ $rc -eq 0 ]; then GATE_ROWS+=("| $id | $what | PASS | $last | $(( $(date +%s) - t0 )) s |")
  else GATE_ROWS+=("| $id | $what | FAIL ($rc) | $last | $(( $(date +%s) - t0 )) s |"); GATE_RED=$((GATE_RED+1)); fi
}
gate_todo() { GATE_ROWS+=("| $1 | $2 | RED (not built) | | |"); GATE_RED=$((GATE_RED+1)); }
gate_end() {
  local dir; dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/evidence"; mkdir -p "$dir"
  local f="$dir/gate-$(date +%Y%m%d-%H%M%S).md"
  { echo "# Gate: $GATE_NAME ($(date '+%d %b %Y %I:%M %p'))"; echo
    echo "| Test | Checks | Result | Number or last line | Time |"; echo "| --- | --- | --- | --- | --- |"
    printf '%s\n' "${GATE_ROWS[@]}"; echo
    echo "Red: $GATE_RED of ${#GATE_ROWS[@]}. Total time $(( $(date +%s) - GATE_T0 )) s."; } | tee "$f"
  [ $GATE_RED -eq 0 ]
}
