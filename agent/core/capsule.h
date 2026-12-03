/* SPDX-License-Identifier: Apache-2.0 */
#ifndef CRASHDESK_CAPSULE_H
#define CRASHDESK_CAPSULE_H

#include <stddef.h>

/* Wire contract and limits: docs/CAPSULE.md. All functions return 0 or errno. */
#define CD_FORMAT "0.1"
#define CD_META "meta.json"
#define CD_NOTES "notes.bin"
#define CD_MODULES "modules.json"
#define CD_LOG "log.txt"
#define CD_UPLOAD_PATH "/api/v1/capsules"
#define CD_KEY_HEADER "Idempotency-Key"
#define CD_ID_MAX 64
#define CD_KEY_SIZE (2 * CD_ID_MAX + 2)
#define CD_CAPSULE_MAX (16u * 1024u * 1024u)

enum cd_mode { CD_FULL, CD_TRACE };
struct cd_report {
    const char *device_id;
    const char *crash_id;
    const char *core_path;
    const char *log_tail; /* UTF-8, empty string if absent. Omitted in trace mode. */
    enum cd_mode mode;
};

/* Writes device:crash, or an empty string on error when space permits. */
int cd_make_key(char *out, size_t size, const char *device, const char *crash);
/* Publish a complete archive at path atomically. Input strings stay with caller. */
int cd_build_capsule(const struct cd_report *report, const char *path);
/* Queue a durable copy under key. Repeating an identical put succeeds. */
int cd_queue_put(const char *directory, const char *key, const char *capsule);
/* Oldest pending item. ENOENT if empty. Caller owns output buffers. */
int cd_queue_next(const char *directory, char *key, size_t key_size,
                  char *path, size_t path_size);
/* Remove only after a durable server acknowledgement. Safe to repeat. */
int cd_queue_ack(const char *directory, const char *key);
/* One delivery to base URL + CD_UPLOAD_PATH. Success covers first and replay. */
int cd_upload(const char *base_url, const char *key, const char *capsule);
/* Call the consumer for each completed dump. The path lives through the call. */
typedef int (*cd_notice_fn)(int pid, const char *path, void *context);
int cd_watch_notices(cd_notice_fn consume, void *context);
int cd_open_notices(void);
int cd_run_notices(cd_notice_fn consume, void *context);
int cd_lock_abilities(void);
/* Serve /dev/crashdesk until shutdown. */
int cd_serve_status(const char *queue_directory);
#endif
