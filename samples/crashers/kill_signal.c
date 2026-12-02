// SPDX-License-Identifier: Apache-2.0
#include <signal.h>
#include <unistd.h>
static void send_quit(void)
{
    signal(SIGQUIT, SIG_DFL);
    kill(getpid(), SIGQUIT);
}

int main(void)
{
    send_quit();
    return 0;
}
