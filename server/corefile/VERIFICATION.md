# Core reader verification

2 December 2026.

| Test | Result | Evidence |
| --- | --- | --- |
| T1 | Pass | All nine cores agree with the debugger on the signal, thread count, faulting thread and fault address. The second thread sample also matches the debugger on both sets of register values checked. |
| T7 | Not tested | The shared fixture folder has no Arm core with matching symbols. |

The shared library sample checks its saved build ID against the matching library file. The executable build ID is checked the same way. The stack overflow sample has a mapped address without saved bytes. The test checks that the reader leaves it absent. It also checks a copy with the final saved region cut short.

The reference values come from `info threads`, `thread apply all info registers rip rsp` and `p $_siginfo` in the debugger. A signal sent by the program has no fault address. A hardware fault at address zero keeps that address.

Run the reader test from the checkout root with `CRASHDESK_FIXTURES` set to the shared foundation core folder.

Before the reader change, the command exited 1.

```text
AssertionError: assert '/proc/boot/libc.so.6' in {}
AssertionError: assert [] == [Memory(addre...00\x00'), ...]
2 failed, 11 passed
```

After the reader change, the command exited 0.

```text
13 passed
```

The full Python host suite also exited 0.

```text
18 passed
```
