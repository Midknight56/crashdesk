/* SPDX-License-Identifier: Apache-2.0 */
/* Start a crashing program N times at a set priority and read crashd's own capture time.
 * Usage: crashtime <program> <priority> <count> <timeout seconds>
 * Prints one line per crash: "crash I captured last_capture_us=N" or "crash I not captured". */
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static long status_value(const char *key)
{
    char text[4096];
    int fd = open("/dev/crashdesk", O_RDONLY);
    if (fd < 0)
        return -1;
    ssize_t length = read(fd, text, sizeof(text) - 1);
    close(fd);
    if (length <= 0)
        return -1;
    text[length] = '\0';
    size_t key_length = strlen(key);
    for (char *line = text; line && *line; line = strchr(line, '\n') ? strchr(line, '\n') + 1 : NULL)
        if (strncmp(line, key, key_length) == 0 && line[key_length] == '=')
            return strtol(line + key_length + 1, NULL, 10);
    return -1;
}

int main(int argc, char **argv)
{
    if (argc != 5)
        return 2;
    const char *program = argv[1];
    int priority = atoi(argv[2]), count = atoi(argv[3]), timeout = atoi(argv[4]);
    long last = -1;
    for (int i = 1; i <= count; ++i) {
        long before = status_value("queue_items");
        if (before < 0) {
            printf("crash %d: status unavailable\n", i);
            return 1;
        }
        pid_t child = fork();
        if (child < 0)
            return 1;
        if (child == 0) {
            struct sched_param param = {.sched_priority = priority};
            if (sched_setparam(0, &param) < 0)
                _exit(126);
            execl(program, program, (char *)NULL);
            _exit(127);
        }
        int status;
        while (waitpid(child, &status, 0) < 0 && errno == EINTR) {
        }
        if (!WIFSIGNALED(status)) {
            printf("crash %d: program did not crash (status %d)\n", i, status);
            return 1;
        }
        struct timespec pause = {0, 10 * 1000 * 1000};
        long rounds = (long)timeout * 100, after = before;
        for (long r = 0; r < rounds && after <= before; ++r) {
            nanosleep(&pause, NULL);
            after = status_value("queue_items");
        }
        /* crashd queues the report a moment before it stores its time, so wait up to 1 s
         * for a new value. Run 1 of 3 Dec read 0 once because this wait was missing. */
        long micros = status_value("last_capture_us");
        for (int r = 0; after > before && r < 100 && (micros <= 0 || micros == last); ++r) {
            nanosleep(&pause, NULL);
            micros = status_value("last_capture_us");
        }
        if (after > before)
            last = micros;
        if (after > before)
            printf("crash %d: captured last_capture_us=%ld\n", i, micros);
        else
            printf("crash %d: not captured in %d s\n", i, timeout);
        fflush(stdout);
    }
    return 0;
}
