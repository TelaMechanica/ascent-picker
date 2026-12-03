#include "ascent_tap_core.h"

static int in_range(int fd){ return fd >= 0 && fd < A_TAP_FDMAX; }

/* The bitmap lives inside the stock daemon and is touched from whichever
 * thread happens to perform the I/O. Descriptors 0..7 share a byte, so a
 * plain read-modify-write could lose another thread's bit and misclassify a
 * descriptor. These are single instructions on AArch64 and cost nothing on
 * the hot path, which is the only path that matters here. */
static void bset(au8 *m, int fd){ __atomic_fetch_or (&m[fd >> 3], (au8)(1u << (fd & 7)), __ATOMIC_RELAXED); }
static void bclr(au8 *m, int fd){ __atomic_fetch_and(&m[fd >> 3], (au8)~(1u << (fd & 7)), __ATOMIC_RELAXED); }
static int  bget(const au8 *m, int fd){
    au8 v = __atomic_load_n(&m[fd >> 3], __ATOMIC_RELAXED);
    return (v >> (fd & 7)) & 1;
}

void a_tap_fds_init(a_tap_fds *t){ a_memset(t, 0, sizeof(*t)); }

/* The device path the tap classifies as the RC UART. Defaults to the
 * compile-time A_TAP_TTY_PATH (ttyS2 on MAX). A single init-time override lets
 * ONE binary serve platforms whose RC UART differs (the VRX Pro uses ttyS0),
 * WITHOUT weakening the contract: this is still only a string the tap COMPARES
 * against readlink()/open() paths. Nothing here opens, owns or configures it. */
static char        a_tap_target_buf[16] = A_TAP_TTY_PATH;
static const char *a_tap_active_target  = a_tap_target_buf;

/* Accept only "/dev/ttyS" + 1..N digits, bounded. Anything else is rejected and
 * the previous target is kept, so a stray or hostile env value can never
 * redirect the tap to an arbitrary path. Returns 1 if accepted. */
int a_tap_set_target(const char *path)
{
    if (!path) return 0;
    static const char pre[] = "/dev/ttyS";
    ausize i = 0;
    for (; pre[i]; i++) if (path[i] != pre[i]) return 0;   /* prefix must match */
    if (path[i] < '0' || path[i] > '9') return 0;          /* at least one digit */
    ausize n = i;
    while (path[n] >= '0' && path[n] <= '9') n++;
    if (path[n] != 0) return 0;                            /* nothing may follow */
    if (n >= sizeof a_tap_target_buf) return 0;            /* bounded copy */
    a_memcpy(a_tap_target_buf, path, n);
    a_tap_target_buf[n] = 0;
    a_tap_active_target = a_tap_target_buf;
    return 1;
}

int a_tap_path_is_target(const char *path)
{
    return path && a_streq(path, a_tap_active_target);
}

void a_tap_note_open(a_tap_fds *t, int fd, const char *path)
{
    if (!in_range(fd)) { if (fd >= 0) t->out_of_range++; return; }
    t->opens++;
    bset(t->known, fd);
    if (a_tap_path_is_target(path)) bset(t->target, fd);
    else                            bclr(t->target, fd);
}

void a_tap_note_close(a_tap_fds *t, int fd)
{
    if (!in_range(fd)) return;
    t->closes++;
    bclr(t->known, fd);
    bclr(t->target, fd);
}

void a_tap_note_dup(a_tap_fds *t, int oldfd, int newfd)
{
    if (!in_range(newfd)) { if (newfd >= 0) t->out_of_range++; return; }
    t->dups++;
    /* dup2/dup3 silently close newfd first; the alias then takes the
     * original's identity. An unknown original yields an unknown alias, which
     * will be probed once if it is ever used. */
    if (in_range(oldfd) && bget(t->known, oldfd)) {
        bset(t->known, newfd);
        if (bget(t->target, oldfd)) bset(t->target, newfd);
        else                        bclr(t->target, newfd);
    } else {
        bclr(t->known, newfd);
        bclr(t->target, newfd);
    }
}

int a_tap_is_target(const a_tap_fds *t, int fd)
{
    if (!in_range(fd)) return 0;
    return bget(t->known, fd) && bget(t->target, fd);
}

int a_tap_needs_probe(const a_tap_fds *t, int fd)
{
    if (!in_range(fd)) return 0;
    return !bget(t->known, fd);
}

void a_tap_note_probe(a_tap_fds *t, int fd, int is_target)
{
    if (!in_range(fd)) return;
    t->probes++;
    bset(t->known, fd);
    if (is_target) { bset(t->target, fd); t->probe_hits++; }
    else             bclr(t->target, fd);
}
