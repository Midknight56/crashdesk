/* SPDX-License-Identifier: Apache-2.0 */
#include "capsule.h"
#include <errno.h>

int cd_queue_put(const char *directory, const char *key, const char *capsule)
{
    (void)directory;
    (void)key;
    (void)capsule;
    return ENOSYS;
}

int cd_queue_next(const char *directory, char *key, size_t key_size,
                  char *path, size_t path_size)
{
    (void)directory;
    (void)key;
    (void)key_size;
    (void)path;
    (void)path_size;
    return ENOSYS;
}

int cd_queue_ack(const char *directory, const char *key)
{
    (void)directory;
    (void)key;
    return ENOSYS;
}
