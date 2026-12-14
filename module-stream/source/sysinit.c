/* sysinit.c -- process start-up done the sysmodule way (freeze fix,
 * hardware round 3).
 *
 * The module is built with libctru's normal 3dsx crt0 (-specs=3dsx.specs),
 * which was written for APPLICATIONS. Before main() it runs two weak
 * hooks that are wrong for a resident sysmodule:
 *
 *  1. __appInit() = srvInit, aptInit, hidInit, fsInit, archiveMountSdmc.
 *     aptInit() asks srv for "APT:S"/"APT:A"/"APT:U". Stock sm would
 *     refuse (none is in stream.rsf), but Luma3DS's sm has the service
 *     access checks removed (sysmodules/sm/source/services.c:
 *     checkServiceAccess() returns true), so it SUCCEEDS. aptInit then
 *     calls APT_Initialize(envGetAptAppId(), APTPOS_APP ...) -- outside
 *     the Homebrew Launcher envGetAptAppId() is 0x300, the APPLICATION
 *     slot -- APT_Enable, and starts libctru's APT event thread. The
 *     module has signed itself up with APT as a second "application"
 *     next to the real one (the Homebrew Launcher). Nothing ever runs
 *     aptMainLoop(), so when HOME / close-application asks the
 *     application to prepare and close, the sysmodule's half of that
 *     handshake never completes and the HOME Menu transition waits
 *     forever: a hard freeze with no exception screen, only while the
 *     module is running, even with zero capture or network activity.
 *     __appExit() (on X/stop) then ran aptExit(), i.e.
 *     APT_PrepareToCloseApplication/CloseApplication as "the app".
 *     Fix: our own __appInit/__appExit with only srv, fs and sdmc --
 *     what Luma's own sysmodules (rosalina, pm, sm...) and sysmodule
 *     templates do.
 *
 *  2. __system_allocateHeaps() (libctru allocateHeaps.c) takes ALL of
 *     the commit left in the process's resource limit and splits it
 *     between the malloc heap and the linear heap. For an application
 *     that is its own APPLICATION budget; for a sysmodule (RSF
 *     ResourceLimitCategory Other, MemoryType Base) it is the SHARED
 *     budget of every BASE-region system process. Every sysmodule or
 *     applet that allocates after us (the HOME Menu transition does)
 *     finds nothing left. Fix: a fixed, small heap (384 KiB) (the module's big
 *     buffers are static .bss; malloc only serves libjpeg's pools,
 *     thread stacks and FILE objects).
 *
 * Both fixes are the default. config keys legacy_appinit=on and
 * heap_greedy=on (default off) put each old behaviour back on its own,
 * only to confirm on hardware which one was the freeze.
 */
#include "sysinit.h"
#include <malloc.h>

#define SYSINIT_HEAP_WANT    0x60000u   /* 384 KiB malloc heap (peak use seen: ~92 KiB incl. thread stacks) */
#define SYSINIT_HEAP_MIN     0x30000u   /* below this, take what fits */
#define SYSINIT_LINEAR_WANT  0x10000u   /* 64 KiB: nothing uses linearAlloc */

extern char *fake_heap_start;
extern char *fake_heap_end;
/* Defined in libctru's allocateHeaps.o (pulled in by these references;
 * its weak __system_allocateHeaps loses to ours below). */
extern u32 __ctru_heap, __ctru_heap_size;
extern u32 __ctru_linear_heap, __ctru_linear_heap_size;

struct SysInitInfo g_sysinit;
static int s_legacy_apt, s_legacy_hid;

static int commit_free(u32 *out) {
    Handle rl = 0;
    s64 maxc = 0, curc = 0;
    ResourceLimitType t = RESLIMIT_COMMIT;
    if (R_FAILED(svcGetResourceLimit(&rl, CUR_PROCESS_HANDLE))) return 0;
    Result a = svcGetResourceLimitLimitValues(&maxc, rl, &t, 1);
    Result b = svcGetResourceLimitCurrentValues(&curc, rl, &t, 1);
    svcCloseHandle(rl);
    if (R_FAILED(a) || R_FAILED(b) || maxc < curc) return 0;
    *out = (u32)(maxc - curc) & ~0xFFFu;
    return 1;
}

u32 sysinit_commit_free(void) {
    u32 v = 0;
    return commit_free(&v) ? v : 0;
}

void __system_allocateHeaps(void) {
    u32 linear = SYSINIT_LINEAR_WANT, heap = SYSINIT_HEAP_WANT, free_c = 0;
    g_sysinit.reslimit_ok = commit_free(&free_c);
    g_sysinit.commit_free_at_start = free_c;
    if (g_sysinit.reslimit_ok && heap + linear > free_c) {
        /* Tight BASE budget: take what fits rather than panic; a short
         * heap shows up as thread-create INERT in the log, not a hang. */
        heap = free_c > linear + SYSINIT_HEAP_MIN ? (free_c - linear) & ~0xFFFu
                                                  : SYSINIT_HEAP_MIN;
    }
    __ctru_heap_size = heap;
    __ctru_linear_heap_size = linear;

    if (R_FAILED(svcControlMemory(&__ctru_heap, OS_HEAP_AREA_BEGIN, 0x0, heap,
                                  MEMOP_ALLOC, MEMPERM_READ | MEMPERM_WRITE)))
        svcBreak(USERBREAK_PANIC);
    if (R_FAILED(svcControlMemory(&__ctru_linear_heap, 0x0, 0x0, linear,
                                  MEMOP_ALLOC_LINEAR, MEMPERM_READ | MEMPERM_WRITE)))
        svcBreak(USERBREAK_PANIC);
    mappableInit(OS_MAP_AREA_BEGIN, OS_MAP_AREA_END);
    fake_heap_start = (char *)__ctru_heap;
    fake_heap_end = fake_heap_start + heap;
    g_sysinit.heap_size = heap;
    g_sysinit.linear_size = linear;
}

void __appInit(void) {
    /* srv + fs + sdmc only. No APT (we are not an application) and no
     * HID (nothing reads buttons). main() calls srvInit/fsInit again to
     * log their results; both are reference counted. */
    srvInit();
    fsInit();
    archiveMountSdmc();
}

void __appExit(void) {
    if (s_legacy_hid) hidExit();
    if (s_legacy_apt) aptExit();
    archiveUnmountAll();
    fsExit();
    srvExit();
}

void sysinit_legacy_appinit(Result *apt_rc, Result *hid_rc) {
    *apt_rc = aptInit();
    s_legacy_apt = R_SUCCEEDED(*apt_rc);
    *hid_rc = hidInit();
    s_legacy_hid = R_SUCCEEDED(*hid_rc);
}

Result sysinit_heap_greedy(u32 *grabbed) {
    u32 free_c = 0, out = 0;
    *grabbed = 0;
    if (!commit_free(&free_c)) return -1;
    if (!free_c) return 0;
    /* Right after our heap in the heap area; never freed (process exit
     * returns it), never touched. Same footprint as the old start-up. */
    Result r = svcControlMemory(&out, OS_HEAP_AREA_BEGIN + __ctru_heap_size, 0x0,
                                free_c, MEMOP_ALLOC, MEMPERM_READ | MEMPERM_WRITE);
    if (R_SUCCEEDED(r)) *grabbed = free_c;
    return r;
}

u32 sysinit_heap_used(void) {
    struct mallinfo mi = mallinfo();
    return (u32)mi.uordblks;
}
