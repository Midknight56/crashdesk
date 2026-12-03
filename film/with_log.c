// SPDX-License-Identifier: Apache-2.0
/* Film helper: write two log lines, then become the given program in the same process.
 * The crash report's log tail then shows what the program was doing before it crashed. */
#include <stdio.h>
#include <sys/slog2.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "usage: with_log program [args]\n");
        return 2;
    }
    const slog2_buffer_set_config_t config = {
        .buffer_set_name = "seatctl",
        .num_buffers = 1,
        .verbosity_level = SLOG2_INFO,
        .buffer_config = {{.buffer_name = "events", .num_pages = 1}},
    };
    slog2_buffer_t buffer;
    if (slog2_register(&config, &buffer, 0) == 0) {
        slog2c(buffer, 1, SLOG2_INFO, "seat heater request: level 3");
        slog2c(buffer, 2, SLOG2_INFO, "writing level to the seat controller");
    }
    execv(argv[1], argv + 1);
    perror("execv");
    return 127;
}
