#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
cd /data/var/crashdesk-faults
ulimit -c unlimited

start_agent() {
    ./crashd --device faults --queue "$PWD/volume/queue" --server "http://10.0.2.2:$1" \
        --allow "$PWD/null_write" --mode full --keep-cores no --queue-cap 1048576 \
        >agent.log 2>&1 </dev/null &
    agent=$!
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$agent" 2>/dev/null
        if test -c /dev/crashdesk; then
            sleep 1
            return
        fi
        sleep 1
    done
    echo 'FAIL application status unavailable' >&2
    exit 1
}

expect_crash() {
    result=0
    wait "$1" 2>/dev/null || result=$?
    test "$result" -eq 139
    printf '%s\n' "$1"
}

queue_ids() {
    for entry in volume/queue/*.zip; do
        test -f "$entry" || continue
        name=${entry##*/}
        printf '%s\n' "${name%.zip}" | cut -d. -f2
    done | sort
}

case "$1" in
    prepare_disk)
        test -e /dev/hd1
        mkdir volume
        /tmp/crashdesk-faults/mkqnx6fs -q /dev/hd1 >/dev/null
        mount -t qnx6 /dev/hd1 volume
        touch volume/test-volume
        ;;
    mount_disk)
        mount -t qnx6 /dev/hd1 volume
        test -f volume/test-volume
        ;;
    start) start_agent "$2" ;;
    single)
        ./null_write >/dev/null 2>&1 &
        expect_crash "$!"
        ;;
    pair)
        # Keep both children behind the same start signal.
        rm -f release
        (while test ! -f release; do :; done; exec ./null_write) >/dev/null 2>&1 &
        first=$!
        (while test ! -f release; do :; done; exec ./null_write) >/dev/null 2>&1 &
        second=$!
        touch release
        expect_crash "$first"
        expect_crash "$second"
        ;;
    retry)
        for attempt in 1 2 3 4 5 6 7 8 9 10; do
            if cat /dev/crashdesk | grep -Eq '^last_upload_error=[1-9][0-9]*$'; then
                exit 0
            fi
            sleep 1
        done
        echo 'FAIL application did not observe the upload outage' >&2
        exit 1
        ;;
    queue) queue_ids ;;
    status) cat /dev/crashdesk ;;
    fill)
        test -f volume/test-volume
        cd volume
        ../fill_disk filler
        ;;
    release_disk) rm -f volume/filler ;;
    *) exit 2 ;;
esac
