/* SPDX-License-Identifier: Apache-2.0 */
#include "../core/capsule.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/stat.h>

extern int cd_status_snapshot(const char *directory, char *text, size_t size);
extern int cd_start_workers(void);
extern int cd_queue_prepare(const char *directory);
extern int cd_apply_setting(const char *text);

struct status_read {
    iofunc_ocb_t base;
    size_t length;
    char text[4096];
};

static const char *status_directory;

static iofunc_ocb_t *allocate_status(resmgr_context_t *context, iofunc_attr_t *attributes)
{
    (void)context;
    (void)attributes;
    struct status_read *open = calloc(1, sizeof(*open));
    return open ? &open->base : NULL;
}

static void free_status(iofunc_ocb_t *ocb)
{
    free(ocb);
}

static int read_status(resmgr_context_t *context, io_read_t *message, iofunc_ocb_t *ocb)
{
    int error = iofunc_read_verify(context, message, ocb, NULL);
    if (error)
        return error;
    if ((message->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;
    if (ocb->offset < 0)
        return EINVAL;
    struct status_read *open = (struct status_read *)ocb;
    if (!open->length) {
        error = cd_status_snapshot(status_directory, open->text, sizeof(open->text));
        if (error)
            return error;
        open->length = strlen(open->text);
    }
    uint64_t requested = _IO_READ_GET_NBYTES(message);
    size_t length = 0;
    if ((uint64_t)ocb->offset < open->length) {
        length = open->length - (size_t)ocb->offset;
        if (requested < length)
            length = (size_t)requested;
    }
    _IO_SET_READ_NBYTES(context, length);
    if (length) {
        SETIOV(context->iov, open->text + ocb->offset, length);
        ocb->offset += length;
    }
    return _RESMGR_NPARTS(length != 0);
}

/* Accept one setting per write, such as "mode=trace". Owner (root) only, by the node's mode bits. */
static int write_setting(resmgr_context_t *context, io_write_t *message, iofunc_ocb_t *ocb)
{
    int error = iofunc_write_verify(context, message, ocb, NULL);
    if (error)
        return error;
    if ((message->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;
    size_t length = _IO_WRITE_GET_NBYTES(message);
    char text[32];
    if (!length || length >= sizeof(text))
        return EINVAL;
    if (resmgr_msgread(context, text, length, sizeof(message->i)) != (ssize_t)length)
        return EIO;
    text[length] = '\0';
    if (text[length - 1] == '\n')
        text[length - 1] = '\0';
    error = cd_apply_setting(text);
    if (error)
        return error;
    _IO_SET_WRITE_NBYTES(context, length);
    return EOK;
}

int cd_serve_status(const char *queue_directory)
{
    if (!queue_directory || !*queue_directory)
        return EINVAL;
    status_directory = queue_directory;
    name_attach_t *service = name_attach(NULL, "crashdesk", 0);
    if (!service)
        return errno;
    dispatch_t *dispatch = service->dpp;
    iofunc_funcs_t hooks = {
        .nfuncs = _IOFUNC_NFUNCS, .ocb_calloc = allocate_status, .ocb_free = free_status
    };
    iofunc_mount_t mount = {.funcs = &hooks};
    iofunc_attr_t attributes;
    iofunc_attr_init(&attributes, S_IFCHR | 0644, NULL, NULL);
    attributes.mount = &mount;
    resmgr_connect_funcs_t connect;
    resmgr_io_funcs_t io;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect, _RESMGR_IO_NFUNCS, &io);
    io.read = read_status;
    io.write = write_setting;
    int id = resmgr_attach(dispatch, NULL, "/dev/crashdesk", _FTYPE_ANY, 0,
                           &connect, &io, &attributes);
    int error = id < 0 ? errno : 0;
    dispatch_context_t *context = NULL;
    if (!error) {
        context = dispatch_context_alloc(dispatch);
        if (!context)
            error = errno;
    }
    /* Root work first: the queue folder, the dump service subscription and the
     * /dev/crashdesk node above. Then every root power but file access is locked. */
    if (!error)
        error = cd_queue_prepare(queue_directory);
    if (!error)
        error = cd_open_notices();
    if (!error)
        error = cd_lock_abilities();
    if (!error)
        error = cd_start_workers();
    while (!error) {
        dispatch_context_t *next = dispatch_block(context);
        if (next)
            dispatch_handler(next);
        else if (errno != EINTR)
            error = errno;
    }
    if (context)
        dispatch_context_free(context);
    if (id >= 0)
        resmgr_detach(dispatch, id, _RESMGR_DETACH_ALL);
    name_detach(service, 0);
    return error;
}
