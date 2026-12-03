T5 x10, second series, 3 Dec 2026, runs started 5:50 AM to 9:08 AM, up to 4 runs at a time, each on its own fresh test machine.
Same test as the gate row T5: bash tests/target/test_faults.sh, with the login wait added after the first series.
Result: 10 of 10 green. Each run: 3 crashes, 3 receipts, 0 lost, 0 doubled. No run stopped before the count.
The series target of 10 was set before the runs; there was no early stop.
Each run took 62 to 63 minutes (last line of each runN.log).
Active guests on the PC per run, lowest to highest: summary.txt and runN.guests. Most at once: 14 (run 3).
Earlier series with 3 runs that stopped before the count: ../history/T5-x10-first-series/README.txt
The test was changed after the first series failed: the login wait was added because of those 3 stopped runs.
Driver fault, not a test fault: the series driver's final wait also waited on its own guest-count logger, so it hung after run 10 ended. At 10:25 AM the logger was stopped by its process id, and the driver then wrote summary.txt. All 10 run logs had already ended with rc=0 before that.
