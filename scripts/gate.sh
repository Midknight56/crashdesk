#!/bin/bash
# The entry's gate. Every planned test is listed; a test not built yet shows RED.
cd "$(dirname "$0")/.." || exit 1
source scripts/lib/gate-lib.sh
gate_begin "__ENTRY__"
# gate_case T1 "host unit tests" make -C tests/host test
gate_todo T1 "host unit tests"
gate_end
