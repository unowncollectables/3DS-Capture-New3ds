/* sysinit.h -- process start-up done the sysmodule way (freeze fix,
 * hardware round 3). See sysinit.c for why. */
#ifndef SYSINIT_H
#define SYSINIT_H
#include <3ds.h>

/* What __system_allocateHeaps saw and took (logged by main as SYSINIT). */
struct SysInitInfo {
    u32 commit_free_at_start;  /* resource-limit commit left before our heaps */
    u32 heap_size;             /* newlib (malloc) heap we took */
    u32 linear_size;           /* linear heap we took */
    int reslimit_ok;           /* 1 if the resource-limit query worked */
};
extern struct SysInitInfo g_sysinit;

/* Bytes of commit still free in our resource limit now (0 on error). */
u32 sysinit_commit_free(void);

/* Diagnostics only (config toggles, default OFF): put back the two
 * things the old start-up did, to prove which one froze the console. */
void sysinit_legacy_appinit(Result *apt_rc, Result *hid_rc); /* legacy_appinit=on */
Result sysinit_heap_greedy(u32 *grabbed);                    /* heap_greedy=on */

/* malloc heap bytes in use right now (newlib mallinfo). */
u32 sysinit_heap_used(void);
#endif
