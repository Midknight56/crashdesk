# Crash Desk film

## Host proof

The short proof shows a timed recording of the host capsule check and the saved report view in `evidence/packages/9-F-page.png`. It runs for twelve seconds with captions and no sound. No guest is needed.

Run from this checkout in Ubuntu 24.04.

```bash
bash film/test-check.sh /mnt/d/Projects/qnx-entries/_data/crashdesk/film/dry/check
bash film/make.sh dry
bash film/make.sh check /mnt/d/Projects/qnx-entries/_data/crashdesk/film/dry/crashdesk.mp4 /mnt/d/Projects/qnx-entries/_data/crashdesk/film/dry/captions.srt
```

The first check places a banned word in just one frame. It also checks a title with no live text, a caption outside the film, and banned caption text. The logs and short proof stay under the output folder.

## Guest capture after the quiet window

Use the kit and guest image from [Build and run](../BUILD.md). Use a Linux browser with its system libraries. The capture finds one on the command path or in the local browser cache. Set `FILM_BROWSER` to the full path of the Linux browser executable if needed. The host packages for recording, drawing, encoding, and reading film frames must also be installed. Run the commands below only when the lead allows a guest.

```bash
bash film/make.sh
bash film/make.sh check
tools/qvm list
git status --short -- film evidence/film
```

The capture owns one guest and stops it on exit. The film opens on the crash, its report and the source line, then shows how Crash Desk starts. The browser has no window or sound. The command text comes from timed terminal logs and keeps the words printed in the sessions.

Review the full film in `D:/Projects/qnx-entries/_data/crashdesk/film/crashdesk.mp4`. Check the guest prompt, the exit status, the source and thread views, the group counts, and both build check results in the closing CI scene. The capture saves three live stills and the final text check under `evidence/film/`.

A contact sheet of the submitted film, one frame every 5 seconds: [evidence/film/sheet.png](../evidence/film/sheet.png).
