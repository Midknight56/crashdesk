/* SPDX-License-Identifier: Apache-2.0 */
#include "../core/capsule.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/debug.h>
#include <sys/elf.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

extern int cd_read_log_tail(int pid, char *out, size_t size);
extern int cd_queue_prepare(const char *directory);
extern int cd_queue_put_limited(const char *directory, const char *key, const char *capsule,
                                uint64_t cap);
extern int cd_queue_usage(const char *directory, uint64_t *count, uint64_t *bytes);
extern int cd_upload_validate_url(const char *base);

enum { MAX_ALLOW = 16, MAX_ALLOW_TEXT = 2048, LOG_SIZE = 16 * 1024 + 1 };
static struct {
    const char *device, *server, *directory;
    const char *allow[MAX_ALLOW];
    char executable[MAX_ALLOW][PATH_MAX];
    size_t allowed;
    uint64_t cap;
    enum cd_mode mode;
    int keep;
    char staging[PATH_MAX];
} settings = {
    .directory = "/data/var/crashdesk", .cap = 4 * CD_CAPSULE_MAX, .mode = CD_TRACE, .keep = 1
};

static enum cd_mode current_mode(void)
{
    return __atomic_load_n(&settings.mode, __ATOMIC_RELAXED);
}

static _Atomic int capture_error, upload_error;
/* Our own work per captured crash: notice in hand to report in the queue. */
static _Atomic uint64_t last_capture_us;
static _Atomic unsigned int excluded;
static int prepare_staging(void);

static void usage(FILE *stream)
{
    fputs("Usage: crashd --device ID --server URL [--queue PATH] [--allow EXECUTABLE]...\n"
          "       [--mode trace|full] [--keep-cores yes|no] [--queue-cap BYTES]\n"
          "Use an absolute executable path with each allow option.\n"
          "Defaults are trace mode, core retention, 64 MiB and /data/var/crashdesk.\n",
          stream);
}

static int configure(int argc, char **argv)
{
    size_t allow_text = 0;
    if (argc % 2 != 1)
        return EINVAL;
    for (int i = 1; i < argc; i += 2) {
        const char *option = argv[i], *value = argv[i + 1];
        if (strcmp(option, "--device") == 0) {
            settings.device = value;
        } else if (strcmp(option, "--server") == 0) {
            settings.server = value;
        } else if (strcmp(option, "--queue") == 0 && value[0] == '/') {
            settings.directory = value;
        } else if (strcmp(option, "--allow") == 0 && value[0] == '/') {
            allow_text += strlen(value) + sizeof("allow=\n") - 1;
            if (allow_text > MAX_ALLOW_TEXT || settings.allowed == MAX_ALLOW ||
                strpbrk(value, "\r\n"))
                return EINVAL;
            if (!realpath(value, settings.executable[settings.allowed]))
                return errno;
            settings.allow[settings.allowed++] = value;
        } else if (strcmp(option, "--mode") == 0 && strcmp(value, "full") == 0) {
            settings.mode = CD_FULL;
        } else if (strcmp(option, "--mode") == 0 && strcmp(value, "trace") == 0) {
            settings.mode = CD_TRACE;
        } else if (strcmp(option, "--keep-cores") == 0 && strcmp(value, "yes") == 0) {
            settings.keep = 1;
        } else if (strcmp(option, "--keep-cores") == 0 && strcmp(value, "no") == 0) {
            settings.keep = 0;
        } else if (strcmp(option, "--queue-cap") == 0 && *value &&
                   value[strspn(value, "0123456789")] == '\0') {
            errno = 0;
            uintmax_t cap = strtoumax(value, NULL, 10);
            if (errno || !cap || cap > UINT64_MAX)
                return EINVAL;
            settings.cap = (uint64_t)cap;
        } else {
            return EINVAL;
        }
    }
    char key[CD_KEY_SIZE];
    int error = cd_make_key(key, sizeof(key), settings.device, "check");
    return error ? error : cd_upload_validate_url(settings.server);
}

static int read_at(int fd, uint64_t offset, void *buffer, size_t size)
{
    ssize_t count;
    do {
        count = pread(fd, buffer, size, (off_t)offset);
    } while (count < 0 && errno == EINTR);
    return count < 0 ? errno : (size_t)count == size ? 0 : EINVAL;
}

/* Read the executable entry from the version 1 loader map note. */
static int read_executable(int fd, uint64_t offset, uint32_t length, char *path)
{
    enum { HEADER = 32, LOADER = 56, MAP = 64 };
    uint32_t header[HEADER / sizeof(uint32_t)];
    if (length < HEADER + LOADER + MAP)
        return EINVAL;
    int error = read_at(fd, offset, header, sizeof(header));
    if (error)
        return error;
    uint64_t strings = HEADER + (uint64_t)header[1];
    if (header[0] != 1 || strings > length || header[2] > length - strings ||
        strings < HEADER + LOADER + MAP || (strings - HEADER - LOADER) % MAP)
        return EINVAL;
    for (uint64_t pos = HEADER + LOADER; pos < strings; pos += MAP) {
        uint64_t map[MAP / sizeof(uint64_t)];
        error = read_at(fd, offset + pos, map, sizeof(map));
        if (error)
            return error;
        if (map[3] == 1 && map[4] == 1)
            continue;
        uint64_t start = map[7];
        if (start >= header[2])
            return EINVAL;
        size_t available = header[2] - start < PATH_MAX ? (size_t)(header[2] - start) : PATH_MAX;
        error = read_at(fd, offset + strings + start, path, available);
        if (error)
            return error;
        return path[0] == '/' && memchr(path, '\0', available) ? 0 : EINVAL;
    }
    return ENOENT;
}

struct identity {
    int have_process, have_path;
    uint64_t start_time;
    char path[PATH_MAX];
};

static uint64_t aligned_note(uint32_t size)
{
    return ((uint64_t)size + 3) & ~UINT64_C(3);
}

static int read_identity_notes(int fd, uint64_t offset, uint64_t size, int pid,
                               struct identity *identity)
{
    while (size >= sizeof(Elf64_Nhdr)) {
        Elf64_Nhdr note;
        int error = read_at(fd, offset, &note, sizeof(note));
        if (error)
            return error;
        uint64_t desc = sizeof(note) + aligned_note(note.n_namesz);
        uint64_t length = desc + aligned_note(note.n_descsz);
        if (length > size)
            return EINVAL;
        if ((note.n_type == QNT_CORE_INFO || note.n_type == QNT_LINK_MAP) &&
            (note.n_namesz == 3 || note.n_namesz == 4)) {
            char name[4] = {0};
            error = read_at(fd, offset + sizeof(note), name, note.n_namesz);
            if (error)
                return error;
            if (memcmp(name, "QNX", sizeof(name)) == 0) {
                if (note.n_type == QNT_CORE_INFO && !identity->have_process) {
                    enum { PREFIX = offsetof(debug_process_t, start_time) + sizeof(uint64_t) };
                    debug_process_t process;
                    if (note.n_descsz < PREFIX)
                        return EINVAL;
                    error = read_at(fd, offset + desc, &process, PREFIX);
                    if (!error && process.pid != pid)
                        error = ESTALE;
                    if (!error) {
                        identity->start_time = process.start_time;
                        identity->have_process = 1;
                    }
                } else if (note.n_type == QNT_LINK_MAP && !identity->have_path) {
                    error = read_executable(fd, offset + desc, note.n_descsz, identity->path);
                    if (!error)
                        identity->have_path = 1;
                }
                if (error)
                    return error;
                if (identity->have_process && identity->have_path)
                    return 0;
            }
        }
        offset += length;
        size -= length;
    }
    return size ? EINVAL : 0;
}

static int identify_core(int fd, uint64_t size, int pid, struct identity *identity)
{
    Elf64_Ehdr elf;
    int error = read_at(fd, 0, &elf, sizeof(elf));
    if (error)
        return error;
    if (memcmp(elf.e_ident, ELFMAG, SELFMAG) != 0 ||
        elf.e_ident[EI_CLASS] != ELFCLASS64 || elf.e_ident[EI_DATA] != ELFDATA2LSB ||
        elf.e_type != ET_CORE || elf.e_phentsize != sizeof(Elf64_Phdr) ||
        elf.e_phoff > size || elf.e_phnum > (size - elf.e_phoff) / sizeof(Elf64_Phdr))
        return EINVAL;
    for (size_t i = 0; i < elf.e_phnum; ++i) {
        Elf64_Phdr segment;
        error = read_at(fd, elf.e_phoff + i * sizeof(segment), &segment, sizeof(segment));
        if (error)
            return error;
        if (segment.p_type != PT_NOTE)
            continue;
        if (segment.p_offset > size || segment.p_filesz > size - segment.p_offset)
            return EINVAL;
        error = read_identity_notes(fd, segment.p_offset, segment.p_filesz, pid, identity);
        if (error || (identity->have_process && identity->have_path))
            return error;
    }
    return ENOENT;
}

static int allowed(const struct identity *identity)
{
    char path[PATH_MAX];
    if (!settings.allowed || !realpath(identity->path, path))
        return 0;
    for (size_t i = 0; i < settings.allowed; ++i)
        if (strcmp(path, settings.executable[i]) == 0)
            return 1;
    return 0;
}

static int unchanged(const char *path, const struct stat *original)
{
    struct stat current;
    return lstat(path, &current) == 0 && current.st_dev == original->st_dev &&
           current.st_ino == original->st_ino && current.st_size == original->st_size &&
           current.st_mtim.tv_sec == original->st_mtim.tv_sec &&
           current.st_mtim.tv_nsec == original->st_mtim.tv_nsec;
}

static int stage_report(int pid, const char *path, const struct stat *st,
                        const struct identity *identity)
{
    char id[CD_ID_MAX + 1], key[CD_KEY_SIZE], log[LOG_SIZE] = {0};
    snprintf(id, sizeof(id), "%016" PRIx64 "_%08x_%016" PRIx64 "_%08lx",
             identity->start_time, (unsigned)pid, (uint64_t)st->st_mtim.tv_sec,
             (unsigned long)st->st_mtim.tv_nsec);
    int error = cd_make_key(key, sizeof(key), settings.device, id);
    if (!error && !unchanged(path, st))
        error = ESTALE;
    const enum cd_mode mode = current_mode();
    if (!error && mode == CD_FULL)
        error = cd_read_log_tail(pid, log, sizeof(log));
    if (!error) {
        const struct cd_report report = {settings.device, id, path, log, mode};
        error = cd_build_capsule(&report, settings.staging);
    }
    if (!error && !unchanged(path, st))
        error = ESTALE;
    if (!error)
        error = cd_queue_put_limited(settings.directory, key, settings.staging, settings.cap);
    if (unlink(settings.staging) < 0 && errno != ENOENT && !error)
        error = errno;
    if (!error && !settings.keep && unchanged(path, st) && unlink(path) < 0 && errno != ENOENT)
        error = errno;
    return error;
}

static int capture(int pid, const char *path, void *context)
{
    (void)context;
    if (!settings.allowed) {
        ++excluded;
        return 0;
    }
    struct timespec start;
    clock_gettime(CLOCK_MONOTONIC, &start);
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat st;
    struct identity identity = {0};
    int error = fd < 0 || fstat(fd, &st) < 0 ? errno : 0;
    if (!error && (!S_ISREG(st.st_mode) || st.st_size <= 0))
        error = EINVAL;
    if (!error)
        error = identify_core(fd, (uint64_t)st.st_size, pid, &identity);
    if (!error && !allowed(&identity)) {
        ++excluded;
    } else {
        if (!error)
            error = stage_report(pid, path, &st, &identity);
        capture_error = error;
        if (!error) {
            struct timespec end;
            clock_gettime(CLOCK_MONOTONIC, &end);
            last_capture_us = (uint64_t)(end.tv_sec - start.tv_sec) * 1000000u +
                              (uint64_t)((end.tv_nsec - start.tv_nsec) / 1000);
        }
        if (error)
            fprintf(stderr, "crashd: capture %s: %s\n", path, strerror(error));
    }
    if (fd >= 0)
        close(fd);
    return 0;
}

static void *watch(void *context)
{
    int error = cd_run_notices(capture, context);
    fprintf(stderr, "crashd: notice listener: %s\n", strerror(error));
    exit(EXIT_FAILURE);
}

static void *deliver(void *context)
{
    (void)context;
    unsigned delay = 1;
    for (;;) {
        char key[CD_KEY_SIZE], path[PATH_MAX];
        int error = cd_queue_next(settings.directory, key, sizeof(key), path, sizeof(path));
        if (error == ENOENT) {
            delay = 1;
            sleep(1);
            continue;
        }
        if (!error)
            error = cd_upload(settings.server, key, path);
        if (!error)
            error = cd_queue_ack(settings.directory, key);
        upload_error = error;
        if (error) {
            sleep(delay);
            if (delay < 60)
                delay = delay < 30 ? delay * 2 : 60;
        } else {
            delay = 1;
        }
    }
    return NULL;
}

int cd_start_workers(void)
{
    pthread_t thread;
    int error = prepare_staging();
    if (!error)
        error = pthread_create(&thread, NULL, watch, NULL);
    if (!error)
        error = pthread_create(&thread, NULL, deliver, NULL);
    return error;
}

/* The resource manager thread changes the mode while capture threads read it. */
int cd_apply_setting(const char *text)
{
    enum cd_mode mode;
    if (strcmp(text, "mode=full") == 0)
        mode = CD_FULL;
    else if (strcmp(text, "mode=trace") == 0)
        mode = CD_TRACE;
    else
        return EINVAL;
    __atomic_store_n(&settings.mode, mode, __ATOMIC_RELAXED);
    return 0;
}

int cd_status_snapshot(const char *directory, char *text, size_t size)
{
    uint64_t count = 0, bytes = 0;
    int error = cd_queue_usage(directory, &count, &bytes);
    int written = snprintf(text, size,
                           "version=" CD_FORMAT "\nmode=%s\nkeep_cores=%s\nqueue_cap=%" PRIu64
                           "\nqueue_items=%" PRIu64 "\nqueue_bytes=%" PRIu64
                           "\nqueue_error=%d\nlast_capture_error=%d\nlast_upload_error=%d\nexcluded=%u\n"
                           "last_capture_us=%" PRIu64 "\n",
                           current_mode() == CD_FULL ? "full" : "trace", settings.keep ? "yes" : "no",
                           settings.cap, count, bytes, error, capture_error, upload_error, excluded,
                           (uint64_t)last_capture_us);
    if (written < 0 || (size_t)written >= size)
        return ENOSPC;
    size_t used = (size_t)written;
    for (size_t i = 0; i < settings.allowed; ++i) {
        written = snprintf(text + used, size - used, "allow=%s\n", settings.allow[i]);
        if (written < 0 || (size_t)written >= size - used)
            return ENOSPC;
        used += (size_t)written;
    }
    return 0;
}

static int prepare_staging(void)
{
    const char prefix[] = ".capture.zip.tmp.";
    int written = snprintf(settings.staging, sizeof(settings.staging), "%s/.capture.zip",
                           settings.directory);
    if (written < 0 || (size_t)written >= sizeof(settings.staging))
        return ENAMETOOLONG;
    DIR *directory = opendir(settings.directory);
    if (!directory)
        return errno;
    int error = 0;
    while (!error) {
        errno = 0;
        struct dirent *entry = readdir(directory);
        if (!entry) {
            error = errno;
            break;
        }
        if ((strcmp(entry->d_name, ".capture.zip") == 0 ||
             strncmp(entry->d_name, prefix, sizeof(prefix) - 1) == 0) &&
            unlinkat(dirfd(directory), entry->d_name, 0) < 0)
            error = errno;
    }
    closedir(directory);
    return error;
}

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--version") == 0) {
        puts("crashd " CD_FORMAT);
        return 0;
    }
    if (argc == 2 && strcmp(argv[1], "--help") == 0) {
        usage(stdout);
        return 0;
    }
    int error = configure(argc, argv);
    if (error)
        usage(stderr);
    if (!error)
        error = cd_serve_status(settings.directory);
    if (error)
        fprintf(stderr, "crashd: %s\n", strerror(error));
    return error ? EXIT_FAILURE : EXIT_SUCCESS;
}
