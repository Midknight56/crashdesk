// SPDX-License-Identifier: Apache-2.0
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include "../../agent/core/capsule.h"

int main(void)
{
    char key[32] = "stale";
    assert(cd_make_key(key, sizeof key, "node-1", "case_2") == 0);
    assert(strcmp(key, "node-1:case_2") == 0);
    assert(cd_make_key(key, 2, "node", "id") == ENOSPC);
    assert(key[0] == '\0');
    assert(cd_make_key(key, sizeof key, "a:b", "c") == EINVAL);
    assert(cd_make_key(key, sizeof key, "a", "") == EINVAL);
    assert(cd_make_key(key, sizeof key, "a", "b\nc") == EINVAL);
    puts("PASS capsule identity");
    return 0;
}
