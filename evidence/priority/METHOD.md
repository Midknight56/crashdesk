# crashd under full CPU load: method and limits

Written before the measurement. Results go in `result.txt` beside this file, and every run is counted.

## The question

Does our crashd still capture a crash while busy loops fill every CPU, when crashd runs at a stated priority above the load? And does it stop capturing when it runs below the load? This times our own code on a QEMU test machine. It is not a timing of QNX.

## Set-up on one fresh test machine (2 CPUs)

- Load: 2 busy loops at priority 9, one per CPU, started with `on -p 9`.
- The dump service runs at its usual priority 10, above the load. We do not change it.
- The crashing program (`null_write`) starts at priority 11, above the load.
- crashd starts at a stated priority with `on -p`, with no upload server, so each report stays in its queue.
- crashd measures its own work: from the moment its notice listener hands it the crash to the moment the report is in the queue. It shows the last value as `last_capture_us` in `/dev/crashdesk`. Only our code runs inside that window, apart from file reads and writes.
- A helper at priority 20 starts each crash, waits up to 20 s for the queue count to rise, and records the result.

## Conditions, 10 crashes each, in this order

1. No load, crashd at priority 12.
2. Load on, crashd at priority 12 (above the load).
3. Load on, crashd at priority 8 (below the load). Expected: no report within 20 s.

## What is reported

For each condition: crashes captured within 20 s out of 10, and the median and slowest `last_capture_us` of the captured ones. The number of active test machines on the PC at the start and end goes beside the numbers.

## Limits

- One QEMU machine on a busy PC, so the times show our code on that machine, not on real hardware.
- The window leaves out the dump service writing the core. That is QNX's work, and we do not time it.
- Only the timed step on the machine holds the shared timing lock (`flock /tmp/qnx-timing.lock`). The build and the machine start run outside the lock. The test waits outside the lock for 8 or fewer active test machines, takes the lock, checks again at once, and lets the lock go if the count rose. Run 1 of 3 Dec waited for the count inside the lock; it found 7 active machines when it took the lock.
- The run happens once. A failed or partial run is recorded and counted, not hidden.
