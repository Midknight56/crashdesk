# SPDX-License-Identifier: Apache-2.0
# Room check for timed runs. Source it; it needs QVM set to the qvm command.
# active_machines prints the number of active test machines, or fails when the list
# fails, prints nothing, or takes longer than 60 s. A failed count is never read as 0.
active_machines() {
    local out
    out=$(timeout -k 5 60 "$QVM" list 2>/dev/null) || return 1
    [[ -n $out ]] || return 1
    awk '$2 == "active"' <<<"$out" | wc -l
}
# has_room LIMIT: true only when the count worked and is at or under LIMIT.
has_room() {
    local count
    count=$(active_machines) || return 1
    (( count <= $1 ))
}
