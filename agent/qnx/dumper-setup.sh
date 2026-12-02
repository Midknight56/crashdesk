#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Make the system dumper put the process id in every core file name (-I).
# Without it, two copies of one program that crash together write the same
# file, and the second core replaces the first before the agent can read it.
# Run as root once at boot, before crashd. It keeps every other dumper option.
# On a product image, prefer adding -I to the dumper line of the image's own
# start-up config; this script is for images you cannot rebuild. The service
# manager (slm) restarts a stopped dumper with its old options, so it is paused
# for the few seconds of the swap and resumed after.
set -eu
line=$(pidin arguments | awk '$2 ~ /(^|\/)dumper$/ { print; exit }')
if [ -z "$line" ]; then
    echo "dumper-setup: no dumper is running" >&2
    exit 1
fi
case " $line " in
    *" -I "*) exit 0 ;;
esac
pid=$(echo "$line" | awk '{ print $1 }')
command=$(echo "$line" | awk '{ print $2 }')
options=$(echo "$line" | awk '{ $1 = ""; $2 = ""; sub(/^ +/, ""); print }')
path=$(command -v "$command" || echo "$command")
slm=$(pidin arguments | awk '$2 ~ /(^|\/)slm$/ { print $1; exit }')
if [ -n "$slm" ]; then
    kill -STOP "$slm"
    trap 'kill -CONT "$slm"' EXIT
fi
kill "$pid"
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
done
# shellcheck disable=SC2086
nohup "$path" $options -I >/dev/null 2>&1 </dev/null &
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if pidin arguments | awk '$2 ~ /(^|\/)dumper$/ && / -I( |$)/ { found=1 } END { exit !found }'; then
        exit 0
    fi
    sleep 1
done
echo "dumper-setup: dumper did not restart with -I" >&2
exit 1
