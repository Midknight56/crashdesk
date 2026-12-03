"""Lay out the timed terminal text and captured page views."""
import codecs
from pathlib import Path
import re
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont, ImageOps


SIZE = (1440, 900)
FPS = 8
BACKGROUND = "#101927"
TEXT = "#edf4ff"
ACCENT = "#83dbdc"
CONTROL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\a]*(?:\a|\x1b\\))")


def font(family, size):
    path = subprocess.check_output(["fc-match", "-f", "%{file}", family], text=True)
    return ImageFont.truetype(path, size)


def picture(path):
    with Image.open(path) as source:
        image = ImageOps.contain(source.convert("RGB"), SIZE, Image.Resampling.LANCZOS)
    output = Image.new("RGB", SIZE, "#e8edf4")
    output.paste(image, ((SIZE[0] - image.width) // 2, (SIZE[1] - image.height) // 2))
    return output


def terminal_state(log, timing):
    raw = log.read_bytes()
    header, body = raw.split(b"\n", 1)
    if not header.startswith(b"Script started"):
        raise ValueError(f"missing recording header in {log.name}")
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    at = 0
    elapsed = 0.0
    states = []
    visible = ""
    for timing_line in timing.read_text().splitlines():
        delay, count = timing_line.split()
        count = int(count)
        elapsed += float(delay)
        visible += decoder.decode(body[at:at + count])
        at += count
        states.append((elapsed, CONTROL.sub("", visible)))
    if not states or not body[at:].lstrip(b"\r\n").startswith(b"Script done"):
        raise ValueError(f"incomplete recording in {log.name}")
    return states


def terminal(take, name, seconds):
    states = terminal_state(take / f"{name}.log", take / f"{name}.time")
    foreground = font("DejaVu Sans Mono", 25)
    columns = int((SIZE[0] - 96) / foreground.getlength("M"))
    background = Image.new("RGB", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(background)
    draw.rectangle((0, 0, SIZE[0], 10), fill=ACCENT)
    cursor = -1
    image = background
    # Start with the first output. Shorten any wait so the final text can be read.
    start = states[0][0]
    span = max(states[-1][0] - start, 0)
    rate = max(1, span / (seconds - 2))
    for frame in range(seconds * FPS):
        now = start + frame * rate / FPS + 1e-6
        updated = cursor
        while updated + 1 < len(states) and states[updated + 1][0] <= now:
            updated += 1
        if updated != cursor:
            cursor = updated
            lines = []
            for line in states[cursor][1].replace("\r\n", "\n").replace("\r", "\n").split("\n"):
                line = line.expandtabs(8)
                lines.extend(line[i:i + columns] for i in range(0, len(line), columns))
                if not line:
                    lines.append("")
            image = background.copy()
            draw = ImageDraw.Draw(image)
            for index, line in enumerate(lines[-24:]):
                draw.text((48, 41 + index * 34), line, font=foreground, fill=TEXT)
        yield image


def gate(path):
    rows = {}
    for line in path.read_text().splitlines():
        if re.match(r"^\| (F5|T[1-7]) \|", line):
            name, _, result, evidence = [cell.strip() for cell in line.strip("|").split("|")]
            rows[name] = (result, evidence)
    expected = {"F5", *(f"T{i}" for i in range(1, 8))}
    if set(rows) != expected:
        raise ValueError("gate table is incomplete")
    passed = sum(result == "GREEN" for result, _ in rows.values())

    def numbers(row, pattern):
        match = re.search(pattern, rows[row][1])
        if not match:
            raise ValueError(f"gate evidence changed for {row}")
        return match.groups()

    crashes, groups = numbers("T3", r"(\d+) crashes, (\d+) groups")
    lines, = numbers("T2", r"(\d+) planted source lines")
    reports, receipts, lost, doubled = numbers("T5", r"(\d+) crashes, (\d+) receipts, (\d+) lost, (\d+) doubled")
    notes = [
        f"{crashes} crashes in {groups} groups",
        f"{lines} source lines matched",
        f"{reports} crashes, {receipts} receipts, {lost} lost, {doubled} doubled",
    ]
    if rows["T7"] == ("RED", "not tested"):
        notes.append("Arm guest still to check")
    image = Image.new("RGB", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rectangle((76, 116, 168, 123), fill=ACCENT)
    draw.text((76, 155), "Crash Desk", fill=TEXT, font=font("DejaVu Sans", 64))
    draw.text((76, 270), f"{passed} of {len(rows)} checks passed", fill=ACCENT,
              font=font("DejaVu Sans", 58))
    face = font("DejaVu Sans", 36)
    for index, line in enumerate(notes):
        draw.text((76, 395 + index * 67), line, fill=TEXT, font=face)
    draw.text((76, 730), "2 Dec 2026", fill="#abc3d8", font=face)
    return image


def sequence(mode, take, root):
    def show(name, seconds):
        image = picture(take / f"{name}.png")
        for _ in range(seconds * FPS):
            yield image

    if mode == "dry":
        yield from terminal(take, "host", 6)
        saved = picture(root / "evidence/packages/9-F-page.png")
        for _ in range(6 * FPS):
            yield saved
        return

    for frame, image in enumerate(terminal(take, "start", 8)):
        if frame == 8 * FPS - 1:
            image.save(take / "terminal.png")
        yield image
    yield from terminal(take, "first", 4)
    yield from show("empty", 3)
    yield from show("arrival", 4)
    yield from show("report", 7)
    yield from show("debugger", 4)
    yield from show("count2", 5)
    yield from show("count3", 5)
    yield from show("groups", 5)
    yield from terminal(take, "ci", 10)
    card = gate(root / "evidence/gate/gate-2026-12-02.md")
    for _ in range(5 * FPS):
        yield card


def render(mode, take, root):
    captions = take / "captions.srt"
    if mode == "dry":
        captions.write_text(
            "1\n00:00:00,000 --> 00:00:06,000\nHost terminal recording.\n\n"
            "2\n00:00:06,000 --> 00:00:12,000\nSaved report image.\n")
    else:
        shutil.copyfile(root / "film/captions.srt", captions)
    args = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-video_size", f"{SIZE[0]}x{SIZE[1]}", "-framerate", str(FPS), "-i", "-",
            "-i", captions, "-map", "0:v:0", "-map", "1:s:0", "-an",
            "-filter_threads", "1", "-c:v", "libx264", "-threads", "2", "-crf", "16",
            "-pix_fmt", "yuv420p", "-c:s", "mov_text", "-metadata:s:s:0", "language=eng",
            "-movflags", "+faststart", take / "crashdesk.mp4"]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
        previous = None
        try:
            for image in sequence(mode, take, root):
                if image is not previous:
                    raw = image.tobytes()
                    previous = image
                encoder.stdin.write(raw)
        except BaseException:
            encoder.kill()
            raise
        encoder.stdin.close()
        if encoder.wait():
            raise ValueError("film encoding failed")


if __name__ == "__main__":
    mode, take, root = sys.argv[1:]
    render(mode, Path(take), Path(root))
