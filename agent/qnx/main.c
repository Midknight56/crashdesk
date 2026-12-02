/* SPDX-License-Identifier: Apache-2.0 */
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--version") == 0) {
        puts("crashd 0.1");
        return 0;
    }
    fputs("crashd: collection is pending\n", stderr);
    return 1;
}
