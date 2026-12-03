/* SPDX-License-Identifier: Apache-2.0 */
#include "../core/capsule.h"
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/procmgr.h>
#include <unistd.h>

static int lock_error(const char *step, int error)
{
    fprintf(stderr, "crashd: lock abilities (%s): %s\n", step, strerror(error));
    return error ? error : EPERM;
}

/* The dump service writes each core into the home folder of the user whose program
 * crashed (on the QNX 8.0 image, /data/home/<user>/cores). Run as the dump service's own
 * account, crashd could not open those cores (EACCES). So crashd keeps root's file access,
 * and gives up every other root power for good. Call after the /dev/crashdesk node,
 * the dump service subscription and the queue folder are set up. */
int cd_lock_abilities(void)
{
    const unsigned domains = PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT;
    const unsigned allow = domains | PROCMGR_AOP_ALLOW | PROCMGR_AOP_LOCK;
    const unsigned deny = domains | PROCMGR_AOP_DENY | PROCMGR_AOP_LOCK;
    /* PROCMGR_AID_PROT_EXEC and PROCMGR_AID_MAP_FIXED: load the log reader and upload shared
     * libraries. Everything else is denied and locked:
     * crashd never starts, signals or inspects another process, never maps
     * physical memory, never attaches a new path and never changes user. */
    /* network/jailroot: the network stack asks for it before it opens a socket
     * (any user has it by default); crashd needs it to upload. */
    int socket_ability = procmgr_ability_lookup("network/jailroot");
    if (socket_ability < 0)
        return lock_error("find network/jailroot", -socket_ability);
    int error = procmgr_ability(0,
        allow | PROCMGR_AID_PROT_EXEC,
        allow | PROCMGR_AID_MAP_FIXED,
        allow | (unsigned)socket_ability,
        deny | PROCMGR_AID_EOL);
    if (error)
        return lock_error("set the list", error);

    /* Prove the lock with a real call: changing to another user must be refused.
     * If it ever succeeds, crashd stops rather than run unlocked. */
    if (setuid(1) == 0)
        return lock_error("a change of user was not refused", EPERM);
    fprintf(stderr, "crashd: abilities locked; a call to change to another user was refused: %s\n",
            strerror(errno));
    return 0;
}
