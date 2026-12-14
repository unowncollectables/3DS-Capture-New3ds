/* fbsrc.h -- where the live framebuffers are, and how to read them.
 *
 * The console implementation is fbsrc_3ds.c; module-stream/hosttest
 * links a fake (fake_fbsrc.c) so capture.c's dispatch and fallback
 * logic is host-tested. Only capture.c calls these, and only from
 * one thread at a time (boot, then the encode thread).
 *
 * Methods (config key fb_method=, see README / BUILDING):
 *   bit31  addresses from the GPU PDC registers and pixels, both read
 *          through Luma3DS's kernel-extension physical-memory window
 *          (VA = PA | 0x80000000). Needs Luma; no exheader grant.
 *   vram   addresses from the PDC registers (bit-31 window), pixels
 *          through the read-only static VRAM mapping 0x1F000000
 *          (needs the -ext CXI's MemoryMapping; VRAM framebuffers only).
 *   gsp    addresses from gsp::Gpu ImportDisplayCaptureInfo (no GPU
 *          right is taken), pixels through the static VRAM window or
 *          the bit-31 window. Needs the -ext CXI's gsp::Gpu grant.
 *   auto   bit31 if Luma is present, else gsp, else nothing.
 */
#ifndef FBSRC_H
#define FBSRC_H

#include <stddef.h>
#include <stdint.h>
#include "fbconv.h"

enum FbMethod { FBM_AUTO = 0, FBM_BIT31 = 1, FBM_VRAM = 2, FBM_GSP = 3 };
enum FbSelect { FBSEL_OWN = 0, FBSEL_BOTTOM = 1 };

struct FbLatch {
    struct FbDesc d;       /* ready for fbconv_slice */
    uint32_t pa;           /* physical address of stored row 0 */
    uint32_t fmt_reg;      /* full format register / GSP format word */
    int is3d;              /* top only: stereoscopic mode */
    int eye_right;         /* 1 if d points at the right-eye buffer */
};

const char *fbsrc_method_name(int method);

/* Probe which paths exist and pick one. Returns the chosen method
 * (FBM_BIT31/VRAM/GSP) or -1; info gets a one-line summary
 * ("luma=yes vram_window=no gsp=n/a ...") either way. Never reads
 * the bit-31 window unless Luma is detected first. */
int fbsrc_init(int method, int select, char *info, size_t n);

/* Latch screen's (0 top, 1 bottom) currently displayed buffer.
 * want_right asks for the top right-eye buffer (honoured only when
 * the top screen is in 3D mode with a distinct right buffer).
 * Returns NULL on success, else a short reason token; on failure
 * *out is untouched. */
const char *fbsrc_latch(int screen, int want_right, struct FbLatch *out);

/* fb_cache=flush (default off): clean+invalidate this process's data
 * cache over the latched frame before it is read, so a cached window
 * (the static VRAM mapping is cached) cannot hand back a previous
 * frame's lines. Clean+invalidate, never invalidate-only: an
 * invalidate could discard dirty lines another core wrote to the same
 * physical memory. Only the -ext CXI grants the SVC, so this refuses
 * ("needs-ext-cxi") unless the -ext mapping was detected. Returns NULL
 * on success, else a reason token. */
const char *fbsrc_cache_flush(const struct FbLatch *l);

/* Hardware round 1 (a freeze on leaving the Homebrew Launcher):
 *
 * fbsrc_set_gpu_guard(1) -- config fb_gpu_guard=on, DEFAULT OFF.
 *   Before touching any GPU register, read PDN_GPU_CNT (PA 0x10141200,
 *   the power/reset control block, not the GPU itself) and refuse
 *   ("gpu-off") while the GPU is held in reset. Touching GPU
 *   registers while the GPU is in reset can stall the bus, which is a
 *   hard freeze with no exception screen. Call before fbsrc_init so
 *   the init line can report the register.
 *
 * fbsrc_revalidate -- called before each later slice of a frame: the
 *   screen's format and stride registers must still match the latch
 *   (a plain buffer flip, i.e. a new pa, is allowed and only counted
 *   as a possible tear). NULL if still good, else a reason token. */
void fbsrc_set_gpu_guard(int on);
const char *fbsrc_revalidate(int screen, const struct FbLatch *l);

void fbsrc_shutdown(void);

#endif
