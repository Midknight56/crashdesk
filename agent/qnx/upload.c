/* SPDX-License-Identifier: Apache-2.0 */
#include "../core/capsule.h"
#include <curl/curl.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

extern int cd_key_valid(const char *key);

static struct {
    CURL *(*easy)(void);
    void (*done)(CURL *);
    CURLcode (*set)(CURL *, CURLoption, ...);
    CURLcode (*info)(CURL *, CURLINFO, ...);
    CURLcode (*perform)(CURL *);
    struct curl_slist *(*append)(struct curl_slist *, const char *);
    void (*free_list)(struct curl_slist *);
    int ready;
} curl;
static pthread_once_t curl_once = PTHREAD_ONCE_INIT;

/* Keep the client library loaded for the life of the uploader. */
static void load_curl(void)
{
    void *library = dlopen("libcurl.so.12", RTLD_NOW | RTLD_LOCAL);
    if (!library)
        return;
    CURLcode (*init)(long) = dlsym(library, "curl_global_init");
    curl.easy = dlsym(library, "curl_easy_init");
    curl.done = dlsym(library, "curl_easy_cleanup");
    curl.set = dlsym(library, "curl_easy_setopt");
    curl.info = dlsym(library, "curl_easy_getinfo");
    curl.perform = dlsym(library, "curl_easy_perform");
    curl.append = dlsym(library, "curl_slist_append");
    curl.free_list = dlsym(library, "curl_slist_free_all");
    curl.ready = init && curl.easy && curl.done && curl.set && curl.info && curl.perform &&
                 curl.append && curl.free_list && init(CURL_GLOBAL_DEFAULT) == CURLE_OK;
    if (!curl.ready)
        dlclose(library);
}

static int authority_end(char ch)
{
    return !ch || ch == ':' || ch == '/';
}

int cd_upload_validate_url(const char *base)
{
    if (!base || strpbrk(base, "?#@\\\r\n\t ") || strlen(base) > 1024)
        return EINVAL;
    int secure = strncmp(base, "https://", 8) == 0;
    if (!secure && strncmp(base, "http://", 7) != 0)
        return EINVAL;
    const char *authority = base + (secure ? 8 : 7);
    size_t length = strcspn(authority, "/");
    if (!length || (authority[length] && authority[length + 1]))
        return EINVAL;
    if (secure)
        return 0;
    const char *const local[] = {"10.0.2.2", "127.0.0.1", "localhost", "[::1]"};
    for (size_t i = 0; i < sizeof(local) / sizeof(*local); ++i) {
        size_t host = strlen(local[i]);
        if (length < host || strncmp(authority, local[i], host) != 0)
            continue;
        if (!authority_end(authority[host]))
            continue;
        if (authority[host] == ':') {
            size_t digits = strspn(authority + host + 1, "0123456789");
            if (!digits || host + 1 + digits != length)
                return EINVAL;
        }
        return 0;
    }
    return EACCES;
}

struct receipt {
    char body[256];
    size_t used;
};

static size_t receive_receipt(char *data, size_t size, size_t count, void *context)
{
    struct receipt *reply = context;
    size_t length = size * count;
    if (length >= sizeof(reply->body) - reply->used)
        return 0;
    memcpy(reply->body + reply->used, data, length);
    reply->used += length;
    return length;
}

static size_t read_capsule(char *out, size_t size, size_t count, void *context)
{
    FILE *file = context;
    size_t length = fread(out, 1, size * count, file);
    return ferror(file) ? CURL_READFUNC_ABORT : length;
}

static int receipt_token(const char **text, const char *token)
{
    *text += strspn(*text, " \t\r\n");
    size_t length = strlen(token);
    if (strncmp(*text, token, length) != 0)
        return 0;
    *text += length;
    return 1;
}

static int check_receipt(long status, const struct receipt *reply, const char *key)
{
    switch (status) {
    case 201:
    case 200: {
        const char *text = reply->body;
        char quoted[CD_KEY_SIZE + 2];
        snprintf(quoted, sizeof(quoted), "\"%s\"", key);
        if (!memchr(reply->body, '\0', reply->used) &&
            receipt_token(&text, "{") && receipt_token(&text, "\"id\"") &&
            receipt_token(&text, ":") && receipt_token(&text, quoted) &&
            receipt_token(&text, "}") && text + strspn(text, " \t\r\n") == reply->body + reply->used)
            return 0;
        return EPROTO;
    }
    case 400: return EINVAL;
    case 401:
    case 403: return EACCES;
    case 409: return EEXIST;
    case 413: return EFBIG;
    case 415: return ENOTSUP;
    case 429: return EAGAIN;
    default: return status >= 500 && status <= 599 ? EAGAIN : EPROTO;
    }
}

static int send_capsule(CURL *client, const char *url, const char *key, FILE *file, off_t length)
{
    char header[sizeof(CD_KEY_HEADER) + CD_KEY_SIZE + 2];
    snprintf(header, sizeof(header), CD_KEY_HEADER ": %s", key);
    const char *const fields[] = {"Content-Type: application/zip", header, "Expect:"};
    struct curl_slist *headers = NULL;
    int error = 0;
    for (size_t i = 0; i < sizeof(fields) / sizeof(*fields); ++i) {
        struct curl_slist *next = curl.append(headers, fields[i]);
        if (!next) {
            error = ENOMEM;
            break;
        }
        headers = next;
    }
    struct receipt reply = {0};
    const char *ca_file = getenv("CRASHDESK_CA_FILE");
    if (!error &&
        (curl.set(client, CURLOPT_URL, url) ||
         curl.set(client, CURLOPT_PROTOCOLS_STR, "http,https") ||
         curl.set(client, CURLOPT_PROXY, "") ||
         curl.set(client, CURLOPT_NOSIGNAL, 1L) ||
         curl.set(client, CURLOPT_CONNECTTIMEOUT, 5L) ||
         curl.set(client, CURLOPT_TIMEOUT, 30L) ||
         curl.set(client, CURLOPT_SSL_VERIFYPEER, 1L) ||
         curl.set(client, CURLOPT_SSL_VERIFYHOST, 2L) ||
         (ca_file && curl.set(client, CURLOPT_CAINFO, ca_file)) ||
         curl.set(client, CURLOPT_POST, 1L) ||
         curl.set(client, CURLOPT_HTTPHEADER, headers) ||
         curl.set(client, CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)length) ||
         curl.set(client, CURLOPT_READFUNCTION, read_capsule) ||
         curl.set(client, CURLOPT_READDATA, file) ||
         curl.set(client, CURLOPT_WRITEFUNCTION, receive_receipt) ||
         curl.set(client, CURLOPT_WRITEDATA, &reply)))
        error = EINVAL;
    if (!error) {
        CURLcode code = curl.perform(client);
        long status;
        if (code != CURLE_OK) {
            error = code == CURLE_OPERATION_TIMEDOUT ? ETIMEDOUT : EIO;
            fprintf(stderr, "crashd: upload: client library code %d\n", (int)code);
        }
        else if (curl.info(client, CURLINFO_RESPONSE_CODE, &status) != CURLE_OK)
            error = EPROTO;
        else
            error = check_receipt(status, &reply, key);
    }
    curl.free_list(headers);
    return error;
}

int cd_upload(const char *base_url, const char *key, const char *capsule)
{
    if (!cd_key_valid(key) || !capsule)
        return EINVAL;
    int error = cd_upload_validate_url(base_url);
    if (error)
        return error;
    char url[1024 + sizeof(CD_UPLOAD_PATH)];
    size_t length = strlen(base_url);
    if (base_url[length - 1] == '/')
        --length;
    snprintf(url, sizeof(url), "%.*s" CD_UPLOAD_PATH, (int)length, base_url);
    int fd = open(capsule, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0)
        return errno;
    struct stat st;
    error = fstat(fd, &st) < 0 ? errno : 0;
    if (!error && (!S_ISREG(st.st_mode) || st.st_size <= 0))
        error = EINVAL;
    if (!error && st.st_size > CD_CAPSULE_MAX)
        error = EFBIG;
    FILE *file = NULL;
    if (!error) {
        file = fdopen(fd, "rb");
        if (!file)
            error = errno;
    }
    if (!error) {
        pthread_once(&curl_once, load_curl);
        CURL *client = curl.ready ? curl.easy() : NULL;
        error = client ? send_capsule(client, url, key, file, st.st_size) :
                         (curl.ready ? ENOMEM : ENOENT);
        if (client)
            curl.done(client);
    }
    if (file)
        fclose(file);
    else
        close(fd);
    return error;
}
