# Optional crash guess

Crash Desk checks the model's reply when the report opens. The **Optional guess** panel appears only if the saved crash facts allow the proposed kind. The guess is kept out of the saved report.

Set `CRASHDESK_LOCAL_MODEL` to the name of a model already installed in your local service. The service must accept `POST /api/generate` with a JSON schema. Run the service with its cloud features disabled and on `127.0.0.1` in the same environment as Crash Desk. The default port is `11434`. Set `CRASHDESK_LOCAL_PORT` if needed. Leave the model name unset to turn guesses off.

The model returns an object with a fixed `kind` and a one line `clue`. The page uses the full request. It sends the signal, fault address, fault thread number, resolved calls and source excerpt. The hidden request sends only the source excerpt and call names. It masks signal and fault address references in that text.

Both requests leave out raw memory, saved registers, device and crash identifiers, and the log. The checker uses the saved signal number and code, fault address, stack bounds, stack pointer and resolved function names. Missing facts leave a cause open. The checker tests whether the proposed kind fits those facts. The clue remains the model's interpretation. A rejected kind, an unusable reply or a missing service leaves the page as it was.

Run the host checks from the checkout root with the host environment active. Set `CRASHDESK_FIXTURES` to the shared `cores` directory. To score the nine samples, set `CRASHDESK_TEST_MODEL` to your running local model and optionally set `CRASHDESK_TEST_PORT`.

```bash
python -m pytest -q -s tests/host/test_note.py
```

The page check compares the whole report with the panel removed against the report with no model set. It also checks that a zero divisor guess for the null write sample leaves the panel absent. The sample scorer runs both request levels. It prints each kind, the checker result, and the planted cause. It totals matches against the planted kinds and counts the replies the checker rejected.

An earlier run used Qwen3 4B Instruct 2507, Q4_K_M, under Apache License 2.0. The installed model used 2,497,293,803 bytes. That run used full evidence and free text kinds.
