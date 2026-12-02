# Optional crash guess

Crash Desk shows a separate **Optional guess** panel when a local model returns a valid note. The guess is generated when the report opens. It is kept out of the saved report.

Set `CRASHDESK_LOCAL_MODEL` to the name of a model already installed in your local service. The service must accept `POST /api/generate` with a JSON schema. Run the service with its cloud features disabled and on `127.0.0.1` in the same environment as Crash Desk. The default port is `11434`. Set `CRASHDESK_LOCAL_PORT` if needed. Leave the model name unset to turn guesses off.

The request contains the signal, fault address, fault thread number, a short list of its resolved calls and a source excerpt. Raw memory, saved registers, device and crash identifiers, and the log are kept out of the request. A missing service or unusable reply leaves the panel empty. A future hosted option would need an explicit user key and user control over what is shared.

Run the host checks from the checkout root with the host environment active. Set `CRASHDESK_FIXTURES` to the shared `cores` directory. To score the nine samples, set `CRASHDESK_TEST_MODEL` to your running local model and optionally set `CRASHDESK_TEST_PORT`.

```bash
python -m pytest -q -s tests/host/test_note.py
```

The page check compares the entire report with the guess panel removed against the report with no model configured. The sample check scores the diagnosis. For a self sent signal, the clue can name the signal and show who sent it.

The saved run used Qwen3 4B Instruct 2507, Q4_K_M, under Apache License 2.0. The installed model used 2,497,293,803 bytes. It named the right fault kind for all nine samples. The library case called a write a read in its clue. The stack case treated a count of saved frames as the full recursion depth.
