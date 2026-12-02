// SPDX-License-Identifier: Apache-2.0
static void exhaust_stack(unsigned depth)
{
    volatile unsigned page[512];
    page[0] = depth;
    if (page[0] != 0)
        exhaust_stack(depth + 1);
    page[1] = page[0];
}
int main(void)
{
    exhaust_stack(1);
    return 0;
}
