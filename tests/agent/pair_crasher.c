/* SPDX-License-Identifier: Apache-2.0 */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

int main(int argc, char **argv)
{
    struct timespec now;
    if (argc == 1) {
        if (clock_gettime(CLOCK_REALTIME, &now) < 0)
            return 2;
        printf("%lld\n", (long long)now.tv_sec + 2);
        return 0;
    }
    if (argc != 2)
        return 2;
    struct timespec release = {.tv_sec = strtoll(argv[1], NULL, 10)};
    int error;
    do {
        error = clock_nanosleep(CLOCK_REALTIME, TIMER_ABSTIME, &release, NULL);
    } while (error == EINTR);
    if (error || clock_gettime(CLOCK_REALTIME, &now) < 0)
        return 2;
    printf("%lld\n", (long long)now.tv_sec);
    if (fflush(stdout) != 0)
        return 2;
    volatile int *address = NULL;
    *address = 42;
    return 3;
}
