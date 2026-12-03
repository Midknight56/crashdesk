"""Check every distinct picture and the caption times in a silent film."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from fractions import Fraction

WORDS = re.compile(r"\b(sandbox|simulated|fake|sample|test\s+data|ai|model)\b", re.I)
DASH = re.compile(r"(?<=[^\W\d_])[-‐‑‒–—](?=[^\W\d_])")
NAME = re.compile(r"\b(?:QNX\s+Crash Desk|Crash Desk\s+(?:for\s+|on\s+)?QNX)\b", re.I)
TIME = r"([0-9]{2}:[0-5][0-9]:[0-5][0-9],[0-9]{3})"


def millis(stamp):
    hours, minutes, seconds, fraction = map(int, re.split("[:,]", stamp))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction


def captions(path, duration):
    cues = []
    previous = 0
    for number, block in enumerate(re.split(r"\n\s*\n", path.read_text().strip()), 1):
        label, timing, *lines = block.splitlines()
        match = re.fullmatch(f"{TIME} --> {TIME}", timing)
        if label != str(number) or match is None or not lines:
            raise ValueError(f"invalid caption {number}")
        start, end = map(millis, match.groups())
        if not 0 <= start < end <= duration:
            raise ValueError(f"caption time outside film at cue {number}")
        if start < previous:
            raise ValueError(f"overlapping caption at cue {number}")
        previous = end
        line = "\n".join(lines)
        check_words(line, f"caption {number}")
        if DASH.search(line):
            raise ValueError(f"dash between words in caption {number}")
        cues.append((start, end, line))
    return cues


def check_words(text, where):
    word = WORDS.search(text)
    if word:
        raise ValueError(f"forbidden word: {' '.join(word[0].lower().split())} ({where})")
    if NAME.search(text):
        raise ValueError(f"product name includes QNX ({where})")


def opening_text(text):
    terminal = re.search(
        r"cat\s+/dev/crashdesk|uname\s+-a|exit status 139|PASS\s+capsule identity",
        text, re.I,
    )
    page = re.search(r"\bCrash Desk\b", text, re.I) and re.search(
        r"\bCrash reports\b|\bSource context\b", text, re.I,
    )
    return bool(terminal or page)


def check(movie, caption_file):
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", movie,
    ]))
    streams = info["streams"]
    videos = [stream for stream in streams if stream["codec_type"] == "video"]
    if len(videos) != 1 or any(s["codec_type"] == "audio" for s in streams):
        raise ValueError("expected one video stream and no audio")
    video = videos[0]
    width, height = video["width"], video["height"]
    duration = Fraction(video["duration"]) * 1000
    cues = captions(caption_file, duration)
    times = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames",
        "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", movie,
    ]))["frames"]
    frame_size = width * height
    seen = {}
    found_opening = False
    with subprocess.Popen([
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", movie,
        "-map", "0:v:0", "-filter_threads", "1", "-fps_mode", "passthrough",
        "-pix_fmt", "gray", "-threads", "1", "-f", "rawvideo", "-",
    ], stdout=subprocess.PIPE) as decoder:
        try:
            for frame in times:
                when = Fraction(frame["best_effort_timestamp_time"])
                pixels = decoder.stdout.read(frame_size)
                if len(pixels) != frame_size:
                    raise ValueError("incomplete video frame")
                key = hashlib.sha256(pixels).digest()
                if key not in seen:
                    pgm = f"P5\n{width} {height}\n255\n".encode() + pixels
                    label = f"frame at {float(when):.2f} s"
                    read = subprocess.check_output(
                        ["tesseract", "stdin", "stdout", "--psm", "11"], input=pgm,
                        stderr=subprocess.DEVNULL, env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                    ).decode()
                    check_words(read, label)
                    seen[key] = opening_text(read)
                found_opening |= 0 <= when < 10 and seen[key]
            if decoder.stdout.read(1) or decoder.wait():
                raise ValueError("video frame count or decoding error")
        finally:
            if decoder.poll() is None:
                decoder.kill()
    if not found_opening:
        raise ValueError("no live terminal or page text in first 10 seconds")
    print(f"PASS: {len(times)} frames checked ({len(seen)} distinct), "
          f"opening terminal or page text, {len(cues)} captions in range, no audio")


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError, IndexError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"FAIL: {error}")
