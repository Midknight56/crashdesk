/* SPDX-License-Identifier: Apache-2.0 */
#define _POSIX_C_SOURCE 200809L
#include "capsule.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { ORDER_DIGITS = 20, ZIP_SUFFIX = 4, NAME_SIZE = ORDER_DIGITS + 1 + CD_KEY_SIZE + ZIP_SUFFIX };

struct entry {
    uint64_t order;
    char key[CD_KEY_SIZE];
    char name[NAME_SIZE];
};

struct scan {
    uint64_t count, bytes, last;
    struct entry oldest, match;
};

struct queue {
    DIR *directory;
    int lock;
};

/* Record locks serialize processes. The mutex also serializes their threads. */
static pthread_mutex_t queue_mutex = PTHREAD_MUTEX_INITIALIZER;
static const char incoming[] = ".incoming";

int cd_key_valid(const char *key)
{
    if (!key)
        return 0;
    size_t before = strcspn(key, ":");
    if (before == 0 || before > CD_ID_MAX || key[before] != ':')
        return 0;
    char device[CD_ID_MAX + 1], checked[CD_KEY_SIZE];
    memcpy(device, key, before);
    device[before] = '\0';
    return cd_make_key(checked, sizeof(checked), device, key + before + 1) == 0;
}

static int sync_fd(int fd)
{
    int result;
    do {
        result = fsync(fd);
    } while (result < 0 && errno == EINTR);
    return result < 0 ? errno : 0;
}

static int sync_directory(const struct queue *queue)
{
    int error = sync_fd(dirfd(queue->directory));
#ifdef __QNXNTO__
    /* A snapshot flushes the whole Power Safe filesystem. */
    if (error == EBADF || error == EINVAL || error == ENOSYS || error == ENOTSUP)
        error = sync_fd(queue->lock);
#endif
    return error;
}

static void close_queue(struct queue *queue)
{
    if (queue->lock >= 0)
        close(queue->lock);
    if (queue->directory)
        closedir(queue->directory);
    pthread_mutex_unlock(&queue_mutex);
}

static int open_queue(const char *path, int create, struct queue *queue)
{
    if (!path || !*path)
        return EINVAL;
    int error = pthread_mutex_lock(&queue_mutex);
    if (error)
        return error;
    *queue = (struct queue){.lock = -1};
    if (create && mkdir(path, 0700) < 0 && errno != EEXIST) {
        error = errno;
    } else {
        int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (fd < 0) {
            error = errno;
        } else {
            queue->directory = fdopendir(fd);
            if (!queue->directory) {
                error = errno;
                close(fd);
            }
        }
    }
    if (!error) {
        int fd = dirfd(queue->directory);
        struct stat st;
        if (fstat(fd, &st) < 0)
            error = errno;
        else if (st.st_uid != geteuid() || (st.st_mode & (S_IWGRP | S_IWOTH)))
            error = EACCES;
        else {
            queue->lock = openat(fd, ".lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
            if (queue->lock < 0)
                error = errno;
        }
    }
    if (!error) {
        struct flock lock = {.l_type = F_WRLCK, .l_whence = SEEK_SET};
        int result;
        do {
            result = fcntl(queue->lock, F_SETLKW, &lock);
        } while (result < 0 && errno == EINTR);
        if (result < 0)
            error = errno;
    }
    if (error)
        close_queue(queue);
    return error;
}

static int parse_entry(const char *name, struct entry *entry)
{
    size_t length = strlen(name);
    if (length <= ORDER_DIGITS + 1 + ZIP_SUFFIX || length >= sizeof(entry->name) ||
        name[ORDER_DIGITS] != '.' || strcmp(name + length - ZIP_SUFFIX, ".zip") != 0)
        return 0;
    uint64_t order = 0;
    for (size_t i = 0; i < ORDER_DIGITS; ++i) {
        unsigned digit = (unsigned char)name[i] - '0';
        if (digit > 9 || order > (UINT64_MAX - digit) / 10)
            return 0;
        order = order * 10 + digit;
    }
    size_t key_length = length - ORDER_DIGITS - 1 - ZIP_SUFFIX;
    memcpy(entry->key, name + ORDER_DIGITS + 1, key_length);
    entry->key[key_length] = '\0';
    if (!order || !cd_key_valid(entry->key))
        return 0;
    entry->order = order;
    memcpy(entry->name, name, length + 1);
    return 1;
}

static int scan_queue(const struct queue *queue, const char *key, struct scan *scan)
{
    *scan = (struct scan){0};
    for (;;) {
        errno = 0;
        struct dirent *item = readdir(queue->directory);
        if (!item)
            return errno;
        struct entry entry = {0};
        if (!parse_entry(item->d_name, &entry))
            continue;
        struct stat st;
        if (fstatat(dirfd(queue->directory), entry.name, &st, AT_SYMLINK_NOFOLLOW) < 0)
            return errno;
        if (!S_ISREG(st.st_mode) || st.st_size <= 0)
            return EIO;
        if ((uint64_t)st.st_size > UINT64_MAX - scan->bytes)
            return EOVERFLOW;
        scan->bytes += (uint64_t)st.st_size;
        ++scan->count;
        if (!scan->oldest.order || entry.order < scan->oldest.order)
            scan->oldest = entry;
        if (entry.order > scan->last)
            scan->last = entry.order;
        if (key && strcmp(entry.key, key) == 0)
            scan->match = entry;
    }
}

static int read_bytes(int fd, void *buffer, size_t size)
{
    unsigned char *out = buffer;
    while (size) {
        ssize_t n = read(fd, out, size);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return n < 0 ? errno : EIO;
        out += n;
        size -= (size_t)n;
    }
    return 0;
}

static int write_bytes(int fd, const void *buffer, size_t size)
{
    const unsigned char *data = buffer;
    while (size) {
        ssize_t n = write(fd, data, size);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return n < 0 ? errno : EIO;
        data += n;
        size -= (size_t)n;
    }
    return 0;
}

static int copy_or_compare(int input, int output, uint64_t size, int compare)
{
    unsigned char source[8192], queued[sizeof(source)];
    while (size) {
        size_t chunk = size < sizeof(source) ? (size_t)size : sizeof(source);
        int error = read_bytes(input, source, chunk);
        if (!error && compare) {
            error = read_bytes(output, queued, chunk);
            if (!error && memcmp(source, queued, chunk) != 0)
                error = EEXIST;
        } else if (!error) {
            error = write_bytes(output, source, chunk);
        }
        if (error)
            return error;
        size -= chunk;
    }
    return 0;
}

static int repeat_put(const struct queue *queue, const struct entry *match, int input, uint64_t size)
{
    int old = openat(dirfd(queue->directory), match->name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (old < 0)
        return errno;
    struct stat st;
    int error = fstat(old, &st) < 0 ? errno : 0;
    if (!error && (uint64_t)st.st_size != size)
        error = EEXIST;
    if (!error)
        error = copy_or_compare(input, old, size, 1);
    close(old);
    return error ? error : sync_directory(queue);
}

static int publish(const struct queue *queue, const char *key, uint64_t order, int input, uint64_t size)
{
    char name[NAME_SIZE];
    snprintf(name, sizeof(name), "%020" PRIu64 ".%s.zip", order, key);
    int fd = dirfd(queue->directory);
    if (unlinkat(fd, incoming, 0) < 0 && errno != ENOENT)
        return errno;
    int staged = openat(fd, incoming, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (staged < 0)
        return errno;
    int error = copy_or_compare(input, staged, size, 0);
    if (!error)
        error = sync_fd(staged);
    if (close(staged) < 0 && !error)
        error = errno;
    if (!error && renameat(fd, incoming, fd, name) < 0)
        error = errno;
    if (error)
        unlinkat(fd, incoming, 0);
    return error ? error : sync_directory(queue);
}

int cd_queue_put_limited(const char *directory, const char *key, const char *capsule, uint64_t cap)
{
    if (!cd_key_valid(key) || !capsule || !cap)
        return EINVAL;
    int input = open(capsule, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (input < 0)
        return errno;
    struct stat st;
    int error = fstat(input, &st) < 0 ? errno : 0;
    if (!error && (!S_ISREG(st.st_mode) || st.st_size <= 0))
        error = EINVAL;
    if (!error && st.st_size > CD_CAPSULE_MAX)
        error = EFBIG;
    struct queue queue;
    if (!error)
        error = open_queue(directory, 1, &queue);
    if (!error) {
        struct scan scan;
        uint64_t size = (uint64_t)st.st_size;
        error = scan_queue(&queue, key, &scan);
        if (!error && scan.match.order)
            error = repeat_put(&queue, &scan.match, input, size);
        else if (!error && (size > cap || scan.bytes > cap - size))
            error = ENOSPC;
        else if (!error && scan.last == UINT64_MAX)
            error = EOVERFLOW;
        else if (!error)
            error = publish(&queue, key, scan.last + 1, input, size);
        close_queue(&queue);
    }
    close(input);
    return error;
}

int cd_queue_put(const char *directory, const char *key, const char *capsule)
{
    return cd_queue_put_limited(directory, key, capsule, 4 * CD_CAPSULE_MAX);
}

int cd_queue_prepare(const char *directory)
{
    struct queue queue;
    int error = open_queue(directory, 1, &queue);
    if (error)
        return error;
    if (unlinkat(dirfd(queue.directory), incoming, 0) < 0 && errno != ENOENT)
        error = errno;
    if (!error)
        error = sync_directory(&queue);
    close_queue(&queue);
    return error;
}

int cd_queue_usage(const char *directory, uint64_t *count, uint64_t *bytes)
{
    struct queue queue;
    int error = open_queue(directory, 0, &queue);
    if (error)
        return error;
    struct scan scan;
    error = scan_queue(&queue, NULL, &scan);
    close_queue(&queue);
    *count = scan.count;
    *bytes = scan.bytes;
    return error;
}

int cd_queue_next(const char *directory, char *key, size_t key_size,
                  char *path, size_t path_size)
{
    if (!key || !key_size || !path || !path_size)
        return EINVAL;
    key[0] = path[0] = '\0';
    struct queue queue;
    int error = open_queue(directory, 0, &queue);
    if (error)
        return error;
    struct scan scan;
    error = scan_queue(&queue, NULL, &scan);
    close_queue(&queue);
    if (error)
        return error;
    if (!scan.oldest.order)
        return ENOENT;
    if (strlen(scan.oldest.key) >= key_size)
        return ENOSPC;
    int length = snprintf(path, path_size, "%s/%s", directory, scan.oldest.name);
    if (length < 0 || (size_t)length >= path_size) {
        path[0] = '\0';
        return ENOSPC;
    }
    strcpy(key, scan.oldest.key);
    return 0;
}

int cd_queue_ack(const char *directory, const char *key)
{
    if (!cd_key_valid(key))
        return EINVAL;
    struct queue queue;
    int error = open_queue(directory, 0, &queue);
    if (error)
        return error == ENOENT ? 0 : error;
    struct scan scan;
    error = scan_queue(&queue, key, &scan);
    if (!error && scan.match.order && unlinkat(dirfd(queue.directory), scan.match.name, 0) < 0)
        error = errno;
    if (!error)
        error = sync_directory(&queue);
    close_queue(&queue);
    return error;
}
