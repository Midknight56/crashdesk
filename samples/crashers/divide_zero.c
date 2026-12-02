// SPDX-License-Identifier: Apache-2.0
#include <signal.h>
static void divide_sample(void)
{
    volatile int denominator = 0;
    volatile int numerator = 7;
    volatile int quotient;
    quotient = numerator / denominator;
    (void)quotient;
#if defined(__aarch64__)
    raise(SIGFPE);
#endif
}

int main(void)
{
    divide_sample();
    return 0;
}
