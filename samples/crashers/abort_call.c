// SPDX-License-Identifier: Apache-2.0
#include <stdlib.h>
static void stop_request(void)
{
    abort();
}

int main(void)
{
    stop_request();
    return 0;
}
