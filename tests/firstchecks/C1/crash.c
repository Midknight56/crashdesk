#include <stdio.h>
#include <stdlib.h>
#include <sys/slog2.h>

/* Keep the deliberate access in the test binary. */
static volatile unsigned char *volatile crash_address;

int main(void)
{
    const slog2_buffer_set_config_t config = {
        .buffer_set_name = "crashtest",
        .num_buffers = 1,
        .verbosity_level = SLOG2_INFO,
        .buffer_config = {{.buffer_name = "events", .num_pages = 1}},
    };
    slog2_buffer_t buffer;
    if (slog2_register(&config, &buffer, 0) == -1) {
        perror("slog2_register");
        return EXIT_FAILURE;
    }

    const char *const lines[] = {
        "crashtest line 1",
        "crashtest line 2",
        "crashtest line 3",
    };
    for (unsigned int i = 0; i < sizeof(lines) / sizeof(lines[0]); ++i) {
        if (slog2c(buffer, i + 1, SLOG2_INFO, lines[i]) == -1) {
            perror("slog2c");
            return EXIT_FAILURE;
        }
        printf("%s\n", lines[i]);
    }
    if (fflush(stdout) == EOF) {
        perror("fflush");
        return EXIT_FAILURE;
    }

    *crash_address = 1;
    fputs("Expected a fault at address zero\n", stderr);
    return EXIT_FAILURE;
}
