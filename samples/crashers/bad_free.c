// SPDX-License-Identifier: Apache-2.0
#include <stdlib.h>
#include <stdint.h>
static void release_invalid(void)
{
    void *volatile address = (void *)(uintptr_t)1;
    free(address);
}

int main(void)
{
    release_invalid();
    return 0;
}
