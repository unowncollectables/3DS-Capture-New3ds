/* fbsrc_3ds.c -- console framebuffer discovery and access (fbsrc.h).
 *
 * Everything here is READ ONLY: register and pixel memory is only
 * ever read through const volatile / const pointers. Opened only when
 * config capture_source=fb (the default build streams the pattern
 * and never calls this file).
 *
 * Facts used (all public): the GPU PDC framebuffer registers at PA
 * 0x10400468.. (top) / 0x10400568.. (bottom) -- the same registers
 * Luma3DS's Rosalina screenshot code reads; Luma's kernel extension
 * mapping physical memory at VA = PA | 0x80000000 in every process
 * (the "bit-31 window" NTR 3.6.1 also copies framebuffers through);
 * gsp::Gpu command 0x0018 ImportDisplayCaptureInfo (as in libctru's
 * GSPGPU_ImportDisplayCaptureInfo), which returns the displayed left
 * and right framebuffer VAs, format and stride per screen. This is an
 * independent implementation; no code was copied.
 */
#include <3ds.h>
#include <stdio.h>
#include <string.h>
#include "fbsrc.h"

#define PA_TOP_A0   0x10400468u
#define PA_TOP_A1   0x1040046Cu
#define PA_TOP_FMT  0x10400470u
#define PA_TOP_SEL  0x10400478u
#define PA_TOP_STR  0x10400490u
#define PA_TOPR_A0  0x10400494u
#define PA_TOPR_A1  0x10400498u
#define PA_BOT_A0   0x10400568u
#define PA_BOT_A1   0x1040056Cu
#define PA_BOT_FMT  0x10400570u
#define PA_BOT_SEL  0x10400578u
#define PA_BOT_STR  0x10400590u

#define PA_PDN_GPU_CNT 0x10141200u   /* bit 0: GPU out of reset */

#define VRAM_PA_LO  FBCONV_VRAM_LO
#define VRAM_PA_HI  FBCONV_VRAM_HI
#define VRAM_VA     0x1F000000u
#define FCRAM_PA_LO FBCONV_FCRAM_LO

static int s_method = -1, s_select = FBSEL_OWN;
static int s_luma, s_vram, s_gsp;
static Handle s_gsp_h;
static uint32_t s_fcram_hi;

static int s_flush_off;                /* flush SVC refused once */
static int s_gpu_guard;                /* fb_gpu_guard=on */

static uint32_t reg(uint32_t pa) {
    return *(const volatile uint32_t *)(uintptr_t)(pa | 0x80000000u);
}

void fbsrc_set_gpu_guard(int on) { s_gpu_guard = on ? 1 : 0; }

/* fb_gpu_guard: 1 if GPU registers may be touched. Only consulted on
 * the register path (bit31/vram); always 1 with the guard off. */
static int gpu_ok(void) {
    if (!s_gpu_guard || !s_luma) return 1;
    return (reg(PA_PDN_GPU_CNT) & 1u) != 0;
}

const char *fbsrc_method_name(int m) {
    switch (m) {
    case FBM_AUTO: return "auto";
    case FBM_BIT31: return "bit31";
    case FBM_VRAM: return "vram";
    case FBM_GSP: return "gsp";
    default: return "none";
    }
}

/* Luma3DS answers svcGetSystemInfo(0x10000, 0) with its version; the
 * stock kernel returns an error for the unknown type (no fault). */
static int detect_luma(void) {
    s64 v = 0;
    Result r = svcGetSystemInfo(&v, 0x10000, 0);
    return R_SUCCEEDED(r) && v != 0;
}

/* The -ext CXI maps VRAM read-only at 0x1F000000; QueryMemory on our
 * own VA is the sound way to know whether that mapping exists. */
static int detect_vram_window(void) {
    MemInfo mi; PageInfo pi;
    if (R_FAILED(svcQueryMemory(&mi, &pi, VRAM_VA))) return 0;
    if (mi.state == MEMSTATE_FREE || !(mi.perm & MEMPERM_READ)) return 0;
    return mi.base_addr <= VRAM_VA &&
           mi.base_addr + mi.size >= VRAM_VA + (VRAM_PA_HI - VRAM_PA_LO);
}

static int open_gsp(void) {
    bool reg_ok = false;
    if (R_FAILED(srvIsServiceRegistered(&reg_ok, "gsp::Gpu")) || !reg_ok) return 0;
    return R_SUCCEEDED(srvGetServiceHandle(&s_gsp_h, "gsp::Gpu"));
}

int fbsrc_init(int method, int select, char *info, size_t n) {
    s_select = select == FBSEL_BOTTOM ? FBSEL_BOTTOM : FBSEL_OWN;
    s_luma = detect_luma();
    s_vram = detect_vram_window();
    /* FCRAM bound: the sum of the kernel's memory regions, raised to
     * the physical size on a New 3DS (256 MB) -- the region sum can be
     * smaller than the RAM that exists (e.g. an old-model title's
     * memory layout), which would wrongly reject a real buffer as
     * addr-range. Luma answers GetSystemInfo(0x10000, 0x201) with
     * "is New 3DS"; without Luma it is 0 and the region sum stands. */
    s_fcram_hi = FCRAM_PA_LO + (uint32_t)osGetMemRegionSize(MEMREGION_ALL);
    if (s_luma) {
        s64 n3 = 0;
        uint32_t phys_hi = FCRAM_PA_LO + 0x08000000u;   /* 128 MB */
        if (R_SUCCEEDED(svcGetSystemInfo(&n3, 0x10000, 0x201)) && n3)
            phys_hi = FCRAM_PA_LO + 0x10000000u;        /* 256 MB */
        if (phys_hi > s_fcram_hi) s_fcram_hi = phys_hi;
    }
    s_flush_off = 0;
    int want_gsp = method == FBM_GSP || (method == FBM_AUTO && !s_luma);
    s_gsp = want_gsp ? open_gsp() : 0;

    int chosen = -1;
    const char *why = "ok";
    switch (method) {
    case FBM_BIT31:
        if (s_luma) chosen = FBM_BIT31; else why = "no-luma";
        break;
    case FBM_VRAM:
        if (!s_luma) why = "no-luma";
        else if (!s_vram) why = "no-vram-window";
        else chosen = FBM_VRAM;
        break;
    case FBM_GSP:
        if (!s_gsp) why = "no-gsp-grant";
        else if (!s_vram && !s_luma) why = "no-pixel-path";
        else chosen = FBM_GSP;
        break;
    default:
        if (s_luma) chosen = FBM_BIT31;
        else if (s_gsp && s_vram) chosen = FBM_GSP;
        else why = "no-path";
        break;
    }
    if (chosen != FBM_GSP && s_gsp) { svcCloseHandle(s_gsp_h); s_gsp = 0; }
    s_method = chosen;
    char guard[40] = "gpu_guard=off";
    if (s_gpu_guard && s_luma)
        snprintf(guard, sizeof guard, "gpu_guard=on pdn_gpu=0x%08lX",
                 (unsigned long)reg(PA_PDN_GPU_CNT));
    snprintf(info, n, "requested=%s method=%s luma=%s vram_window=%s gsp=%s select=%s fcram_mb=%lu result=%s %s",
             fbsrc_method_name(method), fbsrc_method_name(chosen),
             s_luma ? "yes" : "no", s_vram ? "yes" : "no",
             want_gsp ? (s_gsp ? "yes" : "no") : "n/a",
             s_select == FBSEL_BOTTOM ? "bottom" : "own",
             (unsigned long)((s_fcram_hi - FCRAM_PA_LO) >> 20), why, guard);
    return chosen;
}

/* Pixel pointer for [pa, pa+bytes), or NULL with *why set. */
static const uint8_t *pixel_ptr(uint32_t pa, uint32_t bytes, const char **why) {
    int region = fbconv_region(pa, bytes, s_fcram_hi);
    int in_vram = region == FBCONV_REGION_VRAM;
    int in_fcram = region == FBCONV_REGION_FCRAM;
    if (!in_vram && !in_fcram) { *why = "addr-range"; return NULL; }
    if (pa & 7) { *why = "addr-align"; return NULL; }
    if (s_method == FBM_BIT31)
        return (const uint8_t *)(uintptr_t)(pa | 0x80000000u);
    if (in_vram && s_vram)
        return (const uint8_t *)(uintptr_t)(VRAM_VA + (pa - VRAM_PA_LO));
    if (s_method == FBM_GSP && s_luma)
        return (const uint8_t *)(uintptr_t)(pa | 0x80000000u);
    *why = in_vram ? "no-pixel-path" : "pa-not-vram";
    return NULL;
}

/* GSP returns VAs in the presenting process: the VRAM window is the
 * same everywhere; the linear heaps translate by fixed offsets. */
static uint32_t gsp_va_to_pa(uint32_t va) {
    if (va >= 0x1F000000u && va < 0x1F600000u) return va - 0x1F000000u + VRAM_PA_LO;
    if (va >= 0x30000000u && va < 0x40000000u) return va - 0x10000000u;
    if (va >= 0x14000000u && va < 0x1C000000u) return va - 0x14000000u + FCRAM_PA_LO;
    return 0;
}

static const char *latch_gsp(int screen, int want_right, uint32_t *pa,
                             uint32_t *fmt, uint32_t *stride, int *right) {
    uint32_t *cmd = getThreadCommandBuffer();
    cmd[0] = IPC_MakeHeader(0x18, 0, 0);
    if (R_FAILED(svcSendSyncRequest(s_gsp_h))) return "gsp-ipc";
    if (R_FAILED((Result)cmd[1])) return "gsp-result";
    const uint32_t *e = &cmd[2 + 4 * screen];   /* left, right, fmt, stride */
    *fmt = e[2];
    *stride = e[3];
    uint32_t left = gsp_va_to_pa(e[0]);
    uint32_t rpa = gsp_va_to_pa(e[1]);
    *right = 0;
    if (screen == 0 && want_right && (*fmt & FB_REG_FMT_3D) && rpa && rpa != left) {
        *pa = rpa; *right = 1;
    } else {
        *pa = left;
    }
    return *pa ? NULL : "gsp-va";
}

/* One read of the registers that describe a screen. */
struct RegSnap { uint32_t sel, fmt, stride, left, right; };

static void snap_regs(int screen, struct RegSnap *r) {
    r->sel = s_select == FBSEL_BOTTOM ? reg(PA_BOT_SEL)
           : reg(screen ? PA_BOT_SEL : PA_TOP_SEL);
    int b = r->sel & 1;
    if (screen) {
        r->fmt = reg(PA_BOT_FMT);
        r->stride = reg(PA_BOT_STR);
        r->left = reg(b ? PA_BOT_A1 : PA_BOT_A0);
        r->right = 0;
    } else {
        r->fmt = reg(PA_TOP_FMT);
        r->stride = reg(PA_TOP_STR);
        r->left = reg(b ? PA_TOP_A1 : PA_TOP_A0);
        r->right = reg(b ? PA_TOPR_A1 : PA_TOPR_A0);
    }
}

/* The five registers are separate reads; a mode switch (2D <-> 3D,
 * wide, a format change) landing between them would pair one mode's
 * address with another's format or stride. Take two snapshots and
 * accept only an identical pair (up to 3 tries, then "reg-unstable",
 * which makes just this frame the pattern). */
static const char *latch_regs(int screen, int want_right, uint32_t *pa,
                              uint32_t *fmt, uint32_t *stride, int *right) {
    struct RegSnap r1, r2;
    int ok = 0;
    if (!gpu_ok()) return "gpu-off";
    snap_regs(screen, &r1);
    for (int i = 0; i < 3 && !ok; i++) {
        snap_regs(screen, &r2);
        ok = memcmp(&r1, &r2, sizeof r1) == 0;
        r1 = r2;
    }
    if (!ok) return "reg-unstable";
    *fmt = r1.fmt;
    *stride = r1.stride;
    *right = 0;
    if (!screen && want_right && (r1.fmt & FB_REG_FMT_3D) &&
        r1.right && r1.right != r1.left) {
        *pa = r1.right; *right = 1;
    } else {
        *pa = r1.left;
    }
    return *pa ? NULL : "addr-zero";
}

const char *fbsrc_latch(int screen, int want_right, struct FbLatch *out) {
    if (s_method < 0) return "no-method";
    if (screen != 0 && screen != 1) return "bad-screen";
    uint32_t pa = 0, fmt = 0, stride = 0;
    int right = 0;
    const char *why = s_method == FBM_GSP
        ? latch_gsp(screen, want_right, &pa, &fmt, &stride, &right)
        : latch_regs(screen, want_right, &pa, &fmt, &stride, &right);
    if (why) return why;
    int rows = fbconv_rows(screen, fmt);
    /* Everything is checked before the pixel pointer exists: format,
     * stride, rows, alignment, and that stride*rows lies wholly in
     * VRAM or FCRAM (a transition can leave zero, all-ones or a
     * half-written value in these registers). */
    if ((why = fbconv_validate(screen, pa, fmt, stride, s_fcram_hi)) != NULL) return why;
    const uint8_t *base = pixel_ptr(pa, fbconv_frame_bytes(fmt & 7, stride, rows), &why);
    if (!base) return why;
    out->d.base = base;
    out->d.fmt = fmt & 7;
    out->d.stride = stride;
    out->d.rows = rows;
    out->pa = pa;
    out->fmt_reg = fmt;
    out->is3d = screen == 0 && (fmt & FB_REG_FMT_3D) != 0;
    out->eye_right = right;
    return NULL;
}

const char *fbsrc_revalidate(int screen, const struct FbLatch *l) {
    if (s_method < 0) return "no-method";
    if (s_method == FBM_GSP) return NULL;     /* no registers; IPC per slice is not worth it */
    if (!gpu_ok()) return "gpu-off";
    struct RegSnap r;
    snap_regs(screen, &r);
    /* Layout, not the raw register: pixel format and row class decide
     * where every byte is; the 3D bit only matters while we are
     * reading the right-eye buffer (it would then switch eyes). */
    if (l->eye_right ? r.fmt != l->fmt_reg
                     : ((r.fmt & 7u) != (l->fmt_reg & 7u) ||
                        fbconv_rows(screen, r.fmt) != fbconv_rows(screen, l->fmt_reg)))
        return "fmt-changed";
    if (r.stride != l->d.stride) return "stride-changed";
    return NULL;
}

const char *fbsrc_cache_flush(const struct FbLatch *l) {
    if (s_method < 0) return "no-method";
    if (!s_vram) return "needs-ext-cxi";   /* SVC 0x54 is an -ext grant */
    if (s_flush_off) return "refused";
    uint32_t bytes = (uint32_t)fbconv_frame_bytes(l->d.fmt, l->d.stride, l->d.rows);
    if (!l->d.base || !bytes) return "bad-latch";
    if (R_FAILED(svcFlushProcessDataCache(CUR_PROCESS_HANDLE,
                                          (u32)(uintptr_t)l->d.base, bytes))) {
        s_flush_off = 1;                     /* e.g. a window the kernel */
        return "refused";                    /* does not track: stop asking */
    }
    return NULL;
}

void fbsrc_shutdown(void) {
    if (s_gsp) { svcCloseHandle(s_gsp_h); s_gsp = 0; }
    s_method = -1;
}
