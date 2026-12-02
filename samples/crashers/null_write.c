// SPDX-License-Identifier: Apache-2.0
static void null_store(void)
{
    volatile int *address = 0;
    *address = 42;
}

int main(void)
{
    null_store();
    return 0;
}
