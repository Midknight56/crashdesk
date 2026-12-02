// SPDX-License-Identifier: Apache-2.0
#include <pthread.h>

static void *worker_store(void *unused)
{
    volatile int *address = 0;
    (void)unused;
    *address = 2;
    return 0;
}

int main(void)
{
    pthread_t worker;
    if (pthread_create(&worker, 0, worker_store, 0) != 0)
        return 1;
    return pthread_join(worker, 0);
}
