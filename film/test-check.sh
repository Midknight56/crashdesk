#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
proof=${1:?pass the directory for the check fixtures}
mkdir -p "$proof"
proof=$(cd "$proof" && pwd)
cd "$root"

clip() {
    ffmpeg -nostdin -v error -y -f lavfi -i "color=black:s=960x540:r=4:d=2" \
        -vf "$1" -an -c:v libx264 -threads 1 -pix_fmt yuv420p "$proof/$2.mp4"
}

terminal="drawtext=text='cat /dev/crashdesk':fontcolor=white:fontsize=50:x=40:y=80"
clip "$terminal,drawtext=text='fake':fontcolor=white:fontsize=50:x=40:y=155:enable='eq(n,5)'" planted
clip "$terminal" clean
clip "drawtext=text='Crash Desk':fontcolor=white:fontsize=50:x=40:y=80" title

printf '1\n00:00:00,000 --> 00:00:02,000\nRead the status.\n' > "$proof/valid.srt"
printf '1\n00:00:00,000 --> 00:00:02,250\nRead the status.\n' > "$proof/outside.srt"
printf '1\n00:00:00,000 --> 00:00:02,000\nShow test data.\n' > "$proof/words.srt"
printf '1\n00:00:00,000 --> 00:00:02,000\nShow a follow-up.\n' > "$proof/dash.srt"
printf '1\n00:00:00,000 --> 00:00:02,000\nOpen QNX Crash Desk.\n' > "$proof/name.srt"

reject() {
    local clip=$1 captions=$2 expected=$3 output=$4
    if bash film/make.sh check "$proof/$clip.mp4" "$proof/$captions.srt" >"$proof/$output" 2>&1; then
        cat "$proof/$output"
        echo "FAIL: accepted $clip with $captions captions"
        return 1
    fi
    cat "$proof/$output"
    grep -Fq "$expected" "$proof/$output"
}

reject planted valid 'forbidden word: fake' planted.txt
reject title valid 'no live terminal or page text' title.txt
reject clean outside 'caption time outside film' outside.txt
reject clean words 'forbidden word: test data' words.txt
reject clean dash 'dash between words' dash.txt
reject clean name 'product name' name.txt
bash film/make.sh check "$proof/clean.mp4" "$proof/valid.srt"
