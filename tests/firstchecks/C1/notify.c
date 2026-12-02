#include <devctl.h>
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dcmd_dumper.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

enum { DUMP_PULSE = _PULSE_CODE_MINAVAIL };

static void print_notice(int dumper, int pid)
{
    dump_info_t request = {.i.pid = pid};
    char path[PATH_MAX] = {0};
    iov_t input, output;
    SETIOV(&input, &request.i, sizeof(request.i));
    SETIOV(&output, path, sizeof(path));
    int result = devctlv(dumper, DCMD_DUMPER_GETPATH, 1, 1, &input, &output,
                         NULL);
    if (result != EOK) {
        fprintf(stderr, "DCMD_DUMPER_GETPATH for pid %d: %s\n", pid,
                strerror(result));
        return;
    }

    time_t now = time(NULL);
    struct tm utc;
    char stamp[sizeof("2000-01-01T00:00:00Z")];
    if (now == (time_t)-1 || gmtime_r(&now, &utc) == NULL ||
        strftime(stamp, sizeof(stamp), "%Y-%m-%dT%H:%M:%SZ", &utc) == 0) {
        fputs("Could not format notice time\n", stderr);
        return;
    }
    printf("%s pid=%d path=%s\n", stamp, pid, path);
    fflush(stdout);
}

int main(void)
{
    int dumper = open("/proc/dumper", O_RDONLY | O_CLOEXEC);
    if (dumper == -1) {
        perror("/proc/dumper");
        return EXIT_FAILURE;
    }

    int channel = ChannelCreate(_NTO_CHF_FIXED_PRIORITY);
    if (channel == -1) {
        perror("ChannelCreate");
        return EXIT_FAILURE;
    }
    int connection = ConnectAttach(0, 0, channel, _NTO_SIDE_CHANNEL,
                                   _NTO_COF_CLOEXEC);
    if (connection == -1) {
        perror("ConnectAttach");
        return EXIT_FAILURE;
    }

    struct sigevent event;
    SIGEV_PULSE_INT_INIT(&event, connection, sched_get_priority_max(SCHED_RR),
                        DUMP_PULSE, 0);
    SIGEV_MAKE_UPDATEABLE(&event);
    if (MsgRegisterEvent(&event, dumper) == -1) {
        perror("MsgRegisterEvent");
        return EXIT_FAILURE;
    }
    int result = devctl(dumper, DCMD_DUMPER_NOTIFYEVENT, &event, sizeof(event),
                       NULL);
    if (result != EOK) {
        fprintf(stderr, "DCMD_DUMPER_NOTIFYEVENT: %s\n", strerror(result));
        return EXIT_FAILURE;
    }

    puts("READY");
    fflush(stdout);
    for (;;) {
        struct _pulse pulse;
        if (MsgReceivePulse(channel, &pulse, sizeof(pulse), NULL) == -1) {
            if (errno == EINTR) {
                continue;
            }
            perror("MsgReceivePulse");
            return EXIT_FAILURE;
        }
        if (pulse.code == DUMP_PULSE) {
            print_notice(dumper, pulse.value.sival_int);
        }
    }
}
