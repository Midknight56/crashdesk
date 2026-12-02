/* SPDX-License-Identifier: Apache-2.0 */
#include "../core/capsule.h"
#include <devctl.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <signal.h>
#include <slog2_parse.h>
#include <stdint.h>
#include <string.h>
#include <sys/dcmd_dumper.h>
#include <sys/neutrino.h>
#include <unistd.h>

enum { DUMP_PULSE = _PULSE_CODE_MINAVAIL, LOG_MAX = 16 * 1024 };

struct log_tail {
    uint32_t pid;
    char *out;
    size_t capacity, used;
};

static int save_log(slog2_packet_info_t *info, void *payload, void *context)
{
    struct log_tail *tail = context;
    if (info->owner_pid != tail->pid || info->data_type != SLOG2_TYPE_ASCII_STRING)
        return 0;
    const char *line = payload;
    size_t length = strnlen(line, info->data_size);
    if (!length || !tail->capacity)
        return 0;
    if (length >= tail->capacity) {
        line += length - (tail->capacity - 1);
        length = tail->capacity - 1;
        tail->used = 0;
        while (length && ((unsigned char)*line & 0xc0) == 0x80) {
            ++line;
            --length;
        }
    }
    if (length + 1 > tail->capacity - tail->used) {
        size_t drop = tail->used + length + 1 - tail->capacity;
        /* Remove the oldest lines. Keep a complete next line when possible. */
        while (drop < tail->used && tail->out[drop - 1] != '\n')
            ++drop;
        tail->used -= drop;
        memmove(tail->out, tail->out + drop, tail->used);
    }
    memcpy(tail->out + tail->used, line, length);
    tail->used += length;
    tail->out[tail->used++] = '\n';
    tail->out[tail->used] = '\0';
    return 0;
}

/* Call after the allow list check, and only for full collection. */
int cd_read_log_tail(int pid, char *out, size_t size)
{
    if (!out || !size)
        return EINVAL;
    out[0] = '\0';
    if (pid <= 0)
        return EINVAL;

    /* The log is optional on images that omit the log reader library. */
    void *library = dlopen("libslog2parse.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!library)
        return 0;
    int (*parse)(uint32_t, char *, char *, slog2_packet_info_t *,
                 slog2_packet_callback, void *) = dlsym(library, "slog2_parse_all");
    if (parse) {
        slog2_packet_info_t info = SLOG2_PACKET_INFO_INIT;
        size_t capacity = size - 1 < LOG_MAX ? size - 1 : LOG_MAX;
        struct log_tail tail = {(uint32_t)pid, out, capacity, 0};
        if (parse(0, NULL, NULL, &info, save_log, &tail) < 0)
            out[0] = '\0';
    }
    dlclose(library);
    return 0;
}

static int receive_notices(int dumper, int channel, cd_notice_fn consume, void *context)
{
    for (;;) {
        struct _pulse pulse;
        if (MsgReceivePulse(channel, &pulse, sizeof(pulse), NULL) < 0) {
            if (errno == EINTR)
                continue;
            return errno;
        }
        if (pulse.code != DUMP_PULSE || pulse.value.sival_int <= 0)
            continue;
        int pid = pulse.value.sival_int;
        dump_info_t request = {.i.pid = pid};
        char path[PATH_MAX] = {0};
        iov_t input, output;
        SETIOV(&input, &request.i, sizeof(request.i));
        SETIOV(&output, path, sizeof(path));
        int error = devctlv(dumper, DCMD_DUMPER_GETPATH, 1, 1, &input, &output, NULL);
        if (error == ESRCH || error == ENOENT)
            continue;
        if (error)
            return error;
        if (path[0] != '/' || !memchr(path, '\0', sizeof(path)))
            continue;
        error = consume(pid, path, context);
        if (error)
            return error;
    }
}

int cd_watch_notices(cd_notice_fn consume, void *context)
{
    if (!consume)
        return EINVAL;
    int dumper = open("/proc/dumper", O_RDONLY | O_CLOEXEC);
    if (dumper < 0)
        return errno;
    int channel = ChannelCreate(_NTO_CHF_FIXED_PRIORITY);
    int error = channel < 0 ? errno : 0;
    if (!error) {
        int connection = ConnectAttach(0, 0, channel, _NTO_SIDE_CHANNEL, _NTO_COF_CLOEXEC);
        error = connection < 0 ? errno : 0;
        if (!error) {
            struct sigevent event;
            SIGEV_PULSE_INT_INIT(&event, connection, sched_get_priority_max(SCHED_RR),
                                DUMP_PULSE, 0);
            SIGEV_MAKE_UPDATEABLE(&event);
            if (MsgRegisterEvent(&event, dumper) < 0) {
                error = errno;
            } else {
                error = devctl(dumper, DCMD_DUMPER_NOTIFYEVENT, &event, sizeof(event), NULL);
                if (!error) {
                    error = receive_notices(dumper, channel, consume, context);
                    devctl(dumper, DCMD_DUMPER_REMOVEEVENT, NULL, 0, NULL);
                }
                MsgUnregisterEvent(&event);
            }
            ConnectDetach(connection);
        }
        ChannelDestroy(channel);
    }
    close(dumper);
    return error;
}
