T5 x10, first series, 3 Dec 2026, 1:04 AM to 5:20 AM, 3 runs at a time. Command: bash tests/target/t5_repeat.sh 10 3
Result: 7 of 10 green. Each green run: 3 crashes, 3 receipts, 0 lost, 0 doubled.
Runs 3, 6 and 8 stopped at the same step: the test's first ssh login to the guest right after the network came back timed out ("Connection timed out during banner exchange"). The count step did not run in those runs, so they show neither a lost nor a clean result.
Fix that followed: the test now waits for a login to answer (up to 2 minutes) before that step. The README number comes from the series run after the fix.
Active guests on the PC per run: summary.txt and runN.guests. Most active guests during the runs: 13.
