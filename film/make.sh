#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
out=/mnt/d/Projects/qnx-entries/_data/crashdesk/film
case ${1:-live} in
    check)
        exec python3 -B "$root/film/check.py" "${2:-$out/crashdesk.mp4}" \
            "${3:-$root/film/captions.srt}"
        ;;
    dry|live)
        mode=${1:-live}
        if [[ $mode == dry ]]; then out=$out/dry; fi
        for command in ffmpeg ffprobe tesseract script fc-match; do
            command -v "$command" >/dev/null || { echo "Missing command: $command" >&2; exit 1; }
        done
        python3 -B -c 'from PIL import Image'
        mkdir -p "$out"
        take=$(mktemp -d "$out/take.XXXXXXXX")
        cd "$root"
        bash film/record.sh "$mode" "$take"
        python3 -B film/render.py "$mode" "$take" "$root"
        bash film/make.sh check "$take/crashdesk.mp4" "$take/captions.srt" \
            | tee "$take/word-check.txt"
        cp "$take/crashdesk.mp4" "$out/crashdesk.mp4"
        cp "$take/captions.srt" "$out/captions.srt"
        if [[ $mode == live ]]; then
            mkdir -p "$root/evidence/film"
            cp "$take/terminal.png" "$take/report.png" "$take/groups.png" \
                "$take/word-check.txt" "$take/time-to-line.txt" "$root/evidence/film/"
        fi
        printf 'Film: %s\nCapture and check: %s\n' "$out/crashdesk.mp4" "$take"
        ;;
    *) echo 'Usage: bash film/make.sh [live | dry | check [film [captions]]]' >&2; exit 2 ;;
esac
