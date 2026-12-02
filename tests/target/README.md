# Guest tests

Run from the checkout root in WSL with the host Python environment active.
Set `CRASHDESK_VM` to your assigned disposable machine name.

```bash
bash tests/target/test_faults.sh
bash scripts/gate.sh
```

The fault test uses a separate queue disk. It checks that a queued report
survives reboot, fills the disk to leave little free space, and starts two
copies of the same crashing sample together. It holds the guest network link
down for one hour when all three reports are accounted for. It then checks the
crash IDs against the saved host receipts. If a report is already missing
before the outage, the test collects the receipts it can and exits with an error.

The gate uses fresh captures by default. To use an approved shared set, set
`CRASHDESK_GATE_REUSE` to an external folder with `cores` and `group-captures`
subfolders. The installed command check and the delivery and fault tests
always boot their own guests. The Arm row stays red until an Arm run exists.
