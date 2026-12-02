// SPDX-License-Identifier: Apache-2.0
static void throw_sample(void)
{
    throw 7;
}

int main(void)
{
    throw_sample();
    return 0;
}
