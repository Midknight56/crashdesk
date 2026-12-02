# Crash capsule 0.1

This file defines the wire format. The C names and public functions are in [capsule.h](../agent/core/capsule.h). Both host readers return [Crash](../server/model.py). Addresses are unsigned 64 bit virtual addresses. JSON integers are exact. All JSON and log text use UTF-8.

## Archive

Send one ZIP archive with stored members (method 0). Use unique names, no encryption and no directory entries. The archive and the sum of member lengths each fit in 16 MiB. Required members follow.

| Member | Contents |
| --- | --- |
| `meta.json` | Object with string `version` equal to `"0.1"`, `device_id`, `crash_id`, `arch`, `mode` and a `stacks` array. Optional `frames` maps a decimal thread ID to an array of absolute instruction addresses from the innermost frame out. |
| `notes.bin` | Raw QNX ELF note records in source order. Each starts with three little endian 32 bit integers for name size, payload size and type. The name and payload each have padding to a multiple of four bytes. Preserve thread status and register order. |
| `modules.json` | Array of objects with `path`, `base` and `build_id`. The path is the loaded module name. Base is its relocation base. Build ID is lowercase hex, two digits per byte. Use JSON null when unavailable. |
| `log.txt` | Final log text for this process only. An empty file means no log was collected. |
| `stacks/<tid>.bin` | One optional byte window per thread in full mode. The bytes start at the address listed in its stack descriptor. |

Each stack descriptor has a numeric `tid`, an `address` and a `file` equal to `stacks/<tid>.bin`. Thread IDs match status notes. Each window lies within the target address space. The list names every stack member exactly once. Reject extra members. An empty list is valid.

Device and crash IDs each contain 1 to 64 ASCII letters, digits, underscores or hyphens. A device creates the crash ID once, before queueing. It keeps that ID across retries and reboots. Supported mode values are `full` and `trace`. In trace mode the stack list and log file are empty. The device may include captured instruction addresses in `frames`. Architecture names are `x86_64` and `aarch64`. The foundation reader accepts `x86_64`. Package A adds Arm handling in T7. Readers reject unsupported versions and architectures.

Example metadata for a thread with ID 1 follows.

```json
{"version":"0.1","device_id":"bench01","crash_id":"sample42","arch":"x86_64","mode":"full","stacks":[{"tid":1,"address":4096,"file":"stacks/1.bin"}]}
```

The host reads process note 7 for the thread count and status note 8 for the signal and register pointers. General register note 9 follows its status note. Package A extends full core support to the link map, saved memory and other thread states. Missing memory stays absent. `fault_address` is null when the address is unknown. Registers include the program counter, stack pointer and values keyed by DWARF register number.

## Upload and replay

Send the archive bytes with `POST /api/v1/capsules`, `Content-Type: application/zip` and `Idempotency-Key: <device_id>:<crash_id>`. The guest can reach a local test host at `10.0.2.2`. Use HTTPS for a deployed host. Local guest checks can use HTTP.

| Status | Meaning and queue action |
| --- | --- |
| 201 | First durable receipt. Return `{"id":"<device_id>:<crash_id>"}`. The device can acknowledge this matching receipt. |
| 200 | A byte identical replay returns the same receipt. Acknowledge it once. |
| 409 | The same key already names different bytes. Keep the queued report for inspection. |
| 400, 413, 415 | Invalid metadata or key, oversized archive, or wrong content type respectively. Keep the report and expose the error. |
| 429, 5xx, transport error | Keep the queued bytes and retry with the same key. |

The server checks the header against the body. It binds the key to a content digest, the stored report and one occurrence in a single durable SQLite transaction. The ingest handler passes its open connection to `record`. Enforce uniqueness in storage for concurrent uploads. Return the receipt only after commit. An interrupted reply is safe to replay.

## Device interface

The caller supplies an allowed process, a completed core path and collection mode to `cd_build_capsule`. It gives the output path to `cd_queue_put` only after the writer closes and publishes the complete ZIP. Queue items retain their key and exact archive bytes. `cd_queue_next` returns the oldest pending item. `cd_upload` sends it once. `cd_queue_ack` deletes the pending item after receipt. All C functions return zero on success or a positive error number. The foundation implements `cd_make_key`. The remaining device functions return `ENOSYS` until their package lands.
