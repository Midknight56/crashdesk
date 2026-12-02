/* SPDX-License-Identifier: Apache-2.0 */
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/statvfs.h>
#include <unistd.h>

static uint64_t free_bytes(const struct statvfs *volume)
{
    return (uint64_t)volume->f_bavail * (volume->f_frsize ? volume->f_frsize : volume->f_bsize);
}

int main(int argc, char **argv)
{
    static unsigned char block[1024 * 1024];
    const uint64_t reserve = 8 * sizeof(block);
    struct statvfs volume;
    if (argc != 2)
        return 2;
    if (statvfs(".", &volume) < 0) {
        perror("Read space on the test volume");
        return 2;
    }
    uint64_t available = free_bytes(&volume);
    if (available <= reserve) {
        fputs("FAIL disposable queue volume has too little room to start\n", stderr);
        return 2;
    }

    int fd = open(argv[1], O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0) {
        perror("Open the filler file");
        return 2;
    }
    for (uint64_t remaining = available - reserve; remaining > 0;) {
        size_t count = remaining > sizeof(block) ? sizeof(block) : remaining;
        ssize_t written = write(fd, block, count);
        if (written <= 0) {
            perror("Write the filler file");
            return 2;
        }
        remaining -= (uint64_t)written;
    }
    if (fsync(fd) < 0 || close(fd) < 0 || statvfs(".", &volume) < 0) {
        perror("Commit the filler file");
        return 2;
    }
    available = free_bytes(&volume);
    if (available < reserve / 2 || available > reserve + sizeof(block)) {
        fputs("FAIL disposable queue volume is outside the pressure range\n", stderr);
        return 2;
    }
    puts("PASS application queue volume nearly full");
    return 0;
}
