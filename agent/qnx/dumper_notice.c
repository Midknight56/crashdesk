/* SPDX-License-Identifier: Apache-2.0 */
#include "../core/capsule.h"
#include <errno.h>

int cd_watch_notices(cd_notice_fn consume, void *context)
{
    (void)consume;
    (void)context;
    return ENOSYS;
}
