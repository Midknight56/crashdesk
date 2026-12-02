/* SPDX-License-Identifier: Apache-2.0 */
#define _POSIX_C_SOURCE 200809L
#include "capsule.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum {
    ELF_CORE = 4, ELF_X86_64 = 62, ELF_AARCH64 = 183,
    ELF_LOAD = 1, ELF_NOTE = 4,
    NOTE_PROCESS = 7, NOTE_THREAD = 8, NOTE_GREG = 9, NOTE_FPREG = 10,
    NOTE_LINK_MAP = 11,
    STACK_MAX = 64 * 1024, FRAME_MAX = 64
};

struct bytes {
    unsigned char *data;
    size_t used;
    size_t capacity;
    int error;
};

struct segment {
    uint64_t address, offset, size;
};

struct thread {
    uint32_t tid;
    uint32_t stack_size;
    uint64_t pc, sp, fp, stack_base;
};

struct core {
    int fd;
    const char *arch;
    unsigned machine;
    struct bytes notes, modules;
    struct segment *loads;
    size_t load_count;
    struct thread *threads;
    size_t thread_count, thread_capacity;
    uint32_t expected_threads;
    int have_process, have_modules;
};

struct zip {
    FILE *file;
    struct bytes directory;
    size_t offset;
    unsigned members;
};

static int valid_id(const char *id)
{
    if (!id || !*id || strlen(id) > CD_ID_MAX)
        return 0;
    return id[strspn(id, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")] == '\0';
}

int cd_make_key(char *out, size_t size, const char *device, const char *crash)
{
    if (!out || size == 0)
        return EINVAL;
    out[0] = '\0';
    if (!valid_id(device) || !valid_id(crash))
        return EINVAL;
    if (strlen(device) + strlen(crash) + 2 > size)
        return ENOSPC;
    snprintf(out, size, "%s:%s", device, crash);
    return 0;
}

static unsigned char *reserve(struct bytes *out, size_t length)
{
    if (out->error)
        return NULL;
    if (length > CD_CAPSULE_MAX - out->used) {
        out->error = EFBIG;
        return NULL;
    }
    size_t needed = out->used + length;
    if (needed > out->capacity) {
        size_t capacity = out->capacity ? out->capacity * 2 : 256;
        if (capacity < needed)
            capacity = needed;
        if (capacity > CD_CAPSULE_MAX)
            capacity = CD_CAPSULE_MAX;
        unsigned char *data = realloc(out->data, capacity);
        if (!data) {
            out->error = ENOMEM;
            return NULL;
        }
        out->data = data;
        out->capacity = capacity;
    }
    return out->data + out->used;
}

static void append(struct bytes *out, const void *data, size_t length)
{
    if (!length)
        return;
    unsigned char *dest = reserve(out, length);
    if (dest) {
        memcpy(dest, data, length);
        out->used += length;
    }
}

static void literal(struct bytes *out, const char *text)
{
    append(out, text, strlen(text));
}

/* All format strings here expand to fixed keys, integers and validated IDs. */
static void format(struct bytes *out, const char *pattern, ...)
{
    char text[384];
    va_list args;
    va_start(args, pattern);
    int length = vsnprintf(text, sizeof(text), pattern, args);
    va_end(args);
    if (length < 0 || (size_t)length >= sizeof(text)) {
        out->error = EINVAL;
        return;
    }
    append(out, text, (size_t)length);
}

static uint16_t u16(const unsigned char *p)
{
    return (uint16_t)(p[0] | p[1] << 8);
}

static uint32_t u32(const unsigned char *p)
{
    return u16(p) | (uint32_t)u16(p + 2) << 16;
}

static uint64_t u64(const unsigned char *p)
{
    return u32(p) | (uint64_t)u32(p + 4) << 32;
}

static void le16(unsigned char *p, uint16_t value)
{
    p[0] = (unsigned char)value;
    p[1] = (unsigned char)(value >> 8);
}

static void le32(unsigned char *p, uint32_t value)
{
    le16(p, (uint16_t)value);
    le16(p + 2, (uint16_t)(value >> 16));
}

static uint64_t align4(uint64_t size)
{
    return (size + 3) & ~UINT64_C(3);
}

static int read_at(int fd, uint64_t offset, void *data, size_t size)
{
    unsigned char *dest = data;
    while (size) {
        ssize_t count = pread(fd, dest, size, (off_t)offset);
        if (count < 0) {
            if (errno == EINTR)
                continue;
            return errno;
        }
        if (count == 0)
            return EINVAL;
        dest += count;
        offset += (size_t)count;
        size -= (size_t)count;
    }
    return 0;
}

static size_t utf8_width(const unsigned char *p, size_t left)
{
    unsigned first = p[0];
    if (first < 0x80)
        return 1;
    size_t width = first < 0xe0 ? 2 : first < 0xf0 ? 3 : 4;
    if (first < 0xc2 || first > 0xf4 || width > left)
        return 0;
    for (size_t i = 1; i < width; ++i)
        if ((p[i] & 0xc0) != 0x80)
            return 0;
    if ((first == 0xe0 && p[1] < 0xa0) || (first == 0xed && p[1] >= 0xa0) ||
        (first == 0xf0 && p[1] < 0x90) || (first == 0xf4 && p[1] >= 0x90))
        return 0;
    return width;
}

static void json_string(struct bytes *out, const unsigned char *text, size_t length)
{
    literal(out, "\"");
    for (size_t i = 0; i < length && !out->error;) {
        unsigned char c = text[i];
        size_t width = utf8_width(text + i, length - i);
        if (c == '"' || c == '\\') {
            literal(out, "\\");
            append(out, text + i, 1);
        } else if (c < 0x20) {
            format(out, "\\u%04x", (unsigned)c);
        } else if (!width) {
            literal(out, "\\ufffd");
        } else {
            append(out, text + i, width);
        }
        i += width ? width : 1;
    }
    literal(out, "\"");
}

static const unsigned char *table_string(const unsigned char *table, size_t size,
                                         uint64_t offset, size_t *length)
{
    if (offset >= size)
        return NULL;
    const unsigned char *text = table + offset;
    const unsigned char *end = memchr(text, 0, size - offset);
    if (end)
        *length = (size_t)(end - text);
    return end ? text : NULL;
}

static int read_modules(struct bytes *out, const unsigned char *note, size_t length)
{
    /* The version 1 note holds a header, loader state, maps, strings and IDs. */
    enum { HEADER = 32, LOADER = 56, MAP = 64 };
    if (length < HEADER || u32(note) != 1)
        return EINVAL;
    uint64_t maps_end = HEADER + (uint64_t)u32(note + 4);
    uint64_t strings_end = maps_end + u32(note + 8);
    size_t ids_size = u32(note + 12);
    uint64_t ids_start = ids_size ? align4(strings_end) : strings_end;
    if (maps_end < HEADER + LOADER || (maps_end - HEADER - LOADER) % MAP ||
        ids_start > length || ids_size > length - ids_start)
        return EINVAL;

    const unsigned char *strings = note + maps_end;
    size_t strings_size = (size_t)(strings_end - maps_end);
    const unsigned char *ids = note + ids_start;
    size_t id_offset = 0;
    int comma = 0;
    for (size_t i = HEADER + LOADER; i < maps_end; i += MAP) {
        const unsigned char *map = note + i;
        if (u64(map + 24) == 1 && u64(map + 32) == 1)
            continue;
        size_t path_size, name_size;
        const unsigned char *path = table_string(strings, strings_size,
                                                  u64(map + 56), &path_size);
        const unsigned char *name = table_string(strings, strings_size,
                                                  u64(map + 8), &name_size);
        if (!path || !name || (!path_size && !name_size))
            return EINVAL;
        const unsigned char *id = NULL;
        size_t id_size = 0;
        if (id_offset < ids_size) {
            if (ids_size - id_offset < 4)
                return EINVAL;
            const unsigned char *record = ids + id_offset;
            size_t n = u16(record + 2);
            if (n > ids_size - id_offset - 4)
                return EINVAL;
            if (u16(record) == 0 && n) {
                id = record + 4;
                id_size = n;
            }
            id_offset += 4 + n;
        }
        if (comma)
            literal(out, ",");
        comma = 1;
        literal(out, "{\"path\":");
        if (path_size && path[path_size - 1] == '/' && name_size) {
            struct bytes joined = {0};
            append(&joined, path, path_size);
            append(&joined, name, name_size);
            if (!joined.error)
                json_string(out, joined.data, joined.used);
            free(joined.data);
            if (joined.error)
                return joined.error;
        } else {
            json_string(out, path_size ? path : name, path_size ? path_size : name_size);
        }
        format(out, ",\"base\":%" PRIu64 ",\"build_id\":", u64(map));
        if (id) {
            static const char hex[] = "0123456789abcdef";
            literal(out, "\"");
            for (size_t n = 0; n < id_size; ++n) {
                char pair[] = {hex[id[n] >> 4], hex[id[n] & 15]};
                append(out, pair, sizeof(pair));
            }
            literal(out, "\"");
        } else {
            literal(out, "null");
        }
        literal(out, "}");
        if (out->error)
            return out->error;
    }
    return 0;
}

static int add_thread(struct core *core, const unsigned char *note, size_t length)
{
    if (length < 240 || !u32(note + 4))
        return EINVAL;
    if (core->thread_count == UINT16_MAX - 4)
        return EFBIG;
    if (core->thread_count == core->thread_capacity) {
        size_t capacity = core->thread_capacity ? core->thread_capacity * 2 : 8;
        struct thread *threads = realloc(core->threads, capacity * sizeof(*threads));
        if (!threads)
            return ENOMEM;
        core->threads = threads;
        core->thread_capacity = capacity;
    }
    core->threads[core->thread_count++] = (struct thread){
        .tid = u32(note + 4), .pc = u64(note + 16), .sp = u64(note + 24),
        .stack_base = u64(note + 32), .stack_size = u32(note + 48)
    };
    return 0;
}

static int inspect_note(struct core *core, uint32_t kind,
                        const unsigned char *note, size_t length)
{
    switch (kind) {
    case NOTE_PROCESS:
        if (length < 108 || core->have_process)
            return EINVAL;
        core->expected_threads = u32(note + 104);
        core->have_process = 1;
        return 0;
    case NOTE_THREAD:
        return add_thread(core, note, length);
    case NOTE_GREG: {
        if (!core->thread_count)
            return EINVAL;
        struct thread *thread = &core->threads[core->thread_count - 1];
        if (core->machine == ELF_X86_64) {
            if (length < 152)
                return EINVAL;
            thread->fp = u64(note + 64);
            thread->pc = u64(note + 120);
            thread->sp = u64(note + 144);
        } else {
            if (length < 264)
                return EINVAL;
            thread->fp = u64(note + 29 * 8);
            thread->sp = u64(note + 31 * 8);
            thread->pc = u64(note + 32 * 8);
        }
        return 0;
    }
    case NOTE_LINK_MAP:
        if (core->have_modules)
            return EINVAL;
        core->have_modules = 1;
        return read_modules(&core->modules, note, length);
    default:
        return 0;
    }
}

static int read_notes(struct core *core, const struct segment *segment, enum cd_mode mode)
{
    uint64_t cursor = 0;
    while (cursor < segment->size) {
        unsigned char header[12], name[4];
        uint64_t remaining = segment->size - cursor;
        if (remaining < sizeof(header))
            return EINVAL;
        uint64_t offset = segment->offset + cursor;
        int error = read_at(core->fd, offset, header, sizeof(header));
        if (error)
            return error;
        uint32_t name_size = u32(header), desc_size = u32(header + 4), kind = u32(header + 8);
        uint64_t desc = sizeof(header) + align4(name_size);
        uint64_t length = desc + align4(desc_size);
        if (length > remaining)
            return EINVAL;
        int qnx = 0;
        if (name_size == 3 || name_size == 4) {
            error = read_at(core->fd, offset + sizeof(header), name, name_size);
            if (error)
                return error;
            qnx = memcmp(name, "QNX", name_size) == 0;
        }
        if (mode == CD_FULL || (qnx && kind >= NOTE_PROCESS && kind <= NOTE_FPREG)) {
            if (length > CD_CAPSULE_MAX)
                return EFBIG;
            unsigned char *data = reserve(&core->notes, (size_t)length);
            if (!data)
                return core->notes.error;
            error = read_at(core->fd, offset, data, (size_t)length);
            if (!error && qnx)
                error = inspect_note(core, kind, data + desc, desc_size);
            if (error)
                return error;
            core->notes.used += (size_t)length;
        } else if (qnx && kind == NOTE_LINK_MAP) {
            if (!desc_size)
                return EINVAL;
            if (desc_size > CD_CAPSULE_MAX)
                return EFBIG;
            unsigned char *data = malloc(desc_size);
            if (!data)
                return ENOMEM;
            error = read_at(core->fd, offset + desc, data, desc_size);
            if (!error)
                error = inspect_note(core, kind, data, desc_size);
            free(data);
            if (error)
                return error;
        }
        cursor += length;
    }
    return 0;
}

static int compare_threads(const void *left, const void *right)
{
    uint32_t a = ((const struct thread *)left)->tid;
    uint32_t b = ((const struct thread *)right)->tid;
    return a < b ? -1 : a > b;
}

static int parse_core(struct core *core, enum cd_mode mode)
{
    struct stat st;
    unsigned char header[64];
    if (fstat(core->fd, &st) < 0)
        return errno;
    if (!S_ISREG(st.st_mode) || st.st_size < (off_t)sizeof(header))
        return EINVAL;
    int error = read_at(core->fd, 0, header, sizeof(header));
    if (error)
        return error;
    if (memcmp(header, "\x7f" "ELF\x02\x01\x01", 7) || u16(header + 16) != ELF_CORE)
        return EINVAL;
    core->machine = u16(header + 18);
    if (core->machine == ELF_X86_64)
        core->arch = "x86_64";
    else if (core->machine == ELF_AARCH64)
        core->arch = "aarch64";
    else
        return ENOTSUP;
    uint16_t count = u16(header + 56);
    uint64_t start = u64(header + 32), size = (uint64_t)st.st_size;
    if (!count || u16(header + 54) != 56 || start > size || size - start < (uint64_t)count * 56)
        return EINVAL;
    core->loads = calloc(count, sizeof(*core->loads));
    if (!core->loads)
        return ENOMEM;

    literal(&core->modules, "[");
    for (unsigned i = 0; i < count; ++i) {
        unsigned char entry[56];
        error = read_at(core->fd, start + (uint64_t)i * sizeof(entry), entry, sizeof(entry));
        if (error)
            return error;
        uint32_t kind = u32(entry);
        struct segment segment = {u64(entry + 16), u64(entry + 8), u64(entry + 32)};
        if ((kind != ELF_LOAD && kind != ELF_NOTE) || !segment.size)
            continue;
        if (segment.offset > size || segment.size > size - segment.offset)
            return EINVAL;
        if (kind == ELF_NOTE) {
            error = read_notes(core, &segment, mode);
            if (error)
                return error;
        } else {
            if (segment.size - 1 > UINT64_MAX - segment.address)
                return EINVAL;
            core->loads[core->load_count++] = segment;
        }
    }
    literal(&core->modules, "]");
    if (!core->thread_count || core->thread_count != core->expected_threads)
        return EINVAL;
    qsort(core->threads, core->thread_count, sizeof(*core->threads), compare_threads);
    for (size_t i = 1; i < core->thread_count; ++i)
        if (core->threads[i - 1].tid == core->threads[i].tid)
            return EINVAL;
    return core->modules.error;
}

static uint32_t crc32(const unsigned char *data, size_t length)
{
    uint32_t crc = UINT32_MAX;
    while (length--) {
        crc ^= *data++;
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ (UINT32_C(0xedb88320) & (0u - (crc & 1)));
    }
    return ~crc;
}

static int zip_write(struct zip *zip, const void *data, size_t length)
{
    if (length && fwrite(data, 1, length, zip->file) != length)
        return errno ? errno : EIO;
    zip->offset += length;
    return 0;
}

static int zip_add(struct zip *zip, const char *name, const void *data, size_t length)
{
    unsigned char local[30] = {0}, central[46] = {0};
    size_t name_size = strlen(name);
    /* Count the directory and its end record before writing member bytes. */
    size_t overhead = sizeof(local) + sizeof(central) + 2 * name_size + 22;
    if (length > CD_CAPSULE_MAX || zip->members == UINT16_MAX ||
        zip->offset + zip->directory.used + length + overhead > CD_CAPSULE_MAX)
        return EFBIG;
    uint32_t checksum = crc32(data, length);
    le32(local, UINT32_C(0x04034b50));
    le16(local + 4, 20);
    le16(local + 12, 0x21); /* First valid date in the archive format. */
    le32(local + 14, checksum);
    le32(local + 18, (uint32_t)length);
    le32(local + 22, (uint32_t)length);
    le16(local + 26, (uint16_t)name_size);
    le32(central, UINT32_C(0x02014b50));
    le16(central + 4, 20);
    memcpy(central + 6, local + 4, 26);
    le32(central + 42, (uint32_t)zip->offset);
    append(&zip->directory, central, sizeof(central));
    append(&zip->directory, name, name_size);
    if (zip->directory.error)
        return zip->directory.error;

    int error = zip_write(zip, local, sizeof(local));
    if (!error)
        error = zip_write(zip, name, name_size);
    if (!error)
        error = zip_write(zip, data, length);
    if (!error)
        ++zip->members;
    return error;
}

static int zip_finish(struct zip *zip)
{
    unsigned char end[22] = {0};
    le32(end, UINT32_C(0x06054b50));
    le16(end + 8, (uint16_t)zip->members);
    le16(end + 10, (uint16_t)zip->members);
    le32(end + 12, (uint32_t)zip->directory.used);
    le32(end + 16, (uint32_t)zip->offset);
    int error = zip_write(zip, zip->directory.data, zip->directory.used);
    return error ? error : zip_write(zip, end, sizeof(end));
}

static struct segment stack_window(const struct core *core, const struct thread *thread)
{
    uint64_t sp = thread->sp;
    if (!sp || sp < thread->stack_base || sp - thread->stack_base >= thread->stack_size)
        return (struct segment){0};
    uint64_t stack_left = thread->stack_size - (sp - thread->stack_base);
    if (stack_left > STACK_MAX)
        stack_left = STACK_MAX;
    for (size_t i = 0; i < core->load_count; ++i) {
        const struct segment *load = &core->loads[i];
        if (sp >= load->address && sp - load->address < load->size) {
            uint64_t delta = sp - load->address;
            uint64_t length = load->size - delta;
            return (struct segment){sp, load->offset + delta, length < stack_left ? length : stack_left};
        }
    }
    return (struct segment){0};
}

static int add_stacks(struct zip *zip, struct bytes *meta, const struct core *core)
{
    unsigned char *scratch = malloc(STACK_MAX);
    if (!scratch)
        return ENOMEM;
    int error = 0, comma = 0;
    for (size_t i = 0; !error && i < core->thread_count; ++i) {
        const struct thread *thread = &core->threads[i];
        struct segment stack = stack_window(core, thread);
        if (!stack.size)
            continue;
        char member[32];
        snprintf(member, sizeof(member), "stacks/%" PRIu32 ".bin", thread->tid);
        error = read_at(core->fd, stack.offset, scratch, (size_t)stack.size);
        if (!error)
            error = zip_add(zip, member, scratch, (size_t)stack.size);
        format(meta, "%s{\"tid\":%" PRIu32 ",\"address\":%" PRIu64 ",\"file\":\"%s\"}",
               comma ? "," : "", thread->tid, stack.address, member);
        if (!error)
            error = meta->error;
        comma = 1;
    }
    free(scratch);
    return error;
}

static int add_frames(struct bytes *meta, const struct core *core)
{
    literal(meta, ",\"frames\":{");
    for (size_t i = 0; i < core->thread_count && !meta->error; ++i) {
        const struct thread *thread = &core->threads[i];
        format(meta, "%s\"%" PRIu32 "\":[%" PRIu64, i ? "," : "", thread->tid, thread->pc);
        struct segment stack = stack_window(core, thread);
        uint64_t fp = thread->fp;
        /* A frame record holds the caller frame pointer and return address. */
        for (unsigned n = 1; n < FRAME_MAX && stack.size >= 16 && fp >= stack.address &&
             fp - stack.address <= stack.size - 16 && fp % 8 == 0; ++n) {
            unsigned char record[16];
            int error = read_at(core->fd, stack.offset + (fp - stack.address),
                                record, sizeof(record));
            if (error)
                return error;
            uint64_t next = u64(record), pc = u64(record + 8);
            if (!pc)
                break;
            format(meta, ",%" PRIu64, pc);
            if (next <= fp)
                break;
            fp = next;
        }
        literal(meta, "]");
    }
    literal(meta, "}");
    return meta->error;
}

static int write_archive(FILE *file, const struct cd_report *report, const struct core *core)
{
    struct zip zip = {.file = file};
    struct bytes meta = {0};
    const char *log = report->mode == CD_FULL && report->log_tail ? report->log_tail : "";
    size_t log_size = strnlen(log, CD_CAPSULE_MAX);
    int error = zip_add(&zip, CD_NOTES, core->notes.data, core->notes.used);
    if (!error)
        error = zip_add(&zip, CD_MODULES, core->modules.data, core->modules.used);
    if (!error)
        error = zip_add(&zip, CD_LOG, log, log_size);

    format(&meta, "{\"version\":\"" CD_FORMAT "\",\"device_id\":\"%s\",\"crash_id\":\"%s\","
           "\"arch\":\"%s\",\"mode\":\"%s\",\"stacks\":[", report->device_id, report->crash_id,
           core->arch, report->mode == CD_FULL ? "full" : "trace");
    if (!error && report->mode == CD_FULL)
        error = add_stacks(&zip, &meta, core);
    literal(&meta, "]");
    if (!error && report->mode == CD_TRACE)
        error = add_frames(&meta, core);
    literal(&meta, "}");
    if (!error)
        error = meta.error;
    if (!error)
        error = zip_add(&zip, CD_META, meta.data, meta.used);
    if (!error)
        error = zip_finish(&zip);
    free(zip.directory.data);
    free(meta.data);
    return error;
}

static int publish(const struct cd_report *report, const struct core *core, const char *path)
{
    static const char suffix[] = ".tmp.XXXXXX";
    size_t length = strlen(path);
    if (length > SIZE_MAX - sizeof(suffix))
        return ENAMETOOLONG;
    char *temp = malloc(length + sizeof(suffix));
    if (!temp)
        return ENOMEM;
    memcpy(temp, path, length);
    memcpy(temp + length, suffix, sizeof(suffix));

    int fd = mkstemp(temp);
    int error = fd < 0 ? errno : 0;
    if (!error) {
        FILE *file = fdopen(fd, "wb");
        if (file) {
            error = write_archive(file, report, core);
            if (!error && fflush(file) == EOF)
                error = errno;
            if (!error && fsync(fd) < 0)
                error = errno;
            if (fclose(file) == EOF && !error)
                error = errno;
        } else {
            error = errno;
            close(fd);
        }
        if (!error && rename(temp, path) < 0)
            error = errno;
        if (error)
            unlink(temp);
    }
    free(temp);
    return error;
}

int cd_build_capsule(const struct cd_report *report, const char *path)
{
    if (!report || !report->core_path || !path || !*path ||
        !valid_id(report->device_id) || !valid_id(report->crash_id) ||
        (report->mode != CD_FULL && report->mode != CD_TRACE))
        return EINVAL;
    int fd = open(report->core_path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return errno;

    struct core core = {.fd = fd};
    int error = parse_core(&core, report->mode);
    if (!error)
        error = publish(report, &core, path);
    close(fd);
    free(core.notes.data);
    free(core.modules.data);
    free(core.loads);
    free(core.threads);
    return error;
}
