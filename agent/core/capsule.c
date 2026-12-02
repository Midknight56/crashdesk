/* SPDX-License-Identifier: Apache-2.0 */
#include "capsule.h"
#include <errno.h>
#include <stdio.h>
#include <string.h>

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

int cd_build_capsule(const struct cd_report *report, const char *path)
{
    (void)report;
    (void)path;
    return ENOSYS;
}
