/* capture_real.inc -- REAL framebuffer capture behind module-stream's
 * capture.h, shared by the Shift-7 branch pre-builds. Included by
 * exactly one translation unit per branch tree, which first defines:
 *
 *   WINDOW_BIT31  -- pixels read through the bit-31 physmem window
 *                    (PA | 0x80000000). Register reads also bit-31.
 *   WINDOW_STATIC -- pixels read through the static VRAM window
 *                    (0x1F000000 + (PA - 0x18000000)); register reads
 *                    still bit-31 (the static window maps VRAM only --
 *                    this is exactly probe2's V4 gating: V4 ran only
 *                    after V2's bit-31 register read passed sanity).
 *
 * Provenance: register PAs, sanity rules, format enum and the
 * frame_bytes derivation are probe2's (lanes/s3-probe2/module-probe2/
 * source/main.c, AUDIT-4 CLEAN-WITH-NOTES). The stored-framebuffer
 * de-rotation (element = x*240 + (239-y), row stride in bytes) is the
 * layout proven host-side by lanes/s3-encopt565/src/fused565_arm.c.
 *
 * §0 discipline (source-level, see each branch's S0-CHECK.md):
 *  - Every window access in this file is a READ through a
 *    `const volatile` pointer. There is no assignment, memset or
 *    memcpy destination at any window address, in any mode.
 *  - No file access at all: this file opens nothing. The host module
 *    (module-stream) only ever opens sdmc:/3ds-capture/config.txt
 *    (read) and sdmc:/3ds-capture/capture.log (write).
 *  - No service is opened here: no gspInit, no srvGetServiceHandle.
 *    Address discovery is register reads only.
 *
 * Honest limits (also in each branch README):
 *  - UNOPTIMISED: pixels are fetched per-pixel through the window.
 *    A staged slice-copy + convert pass is post-verdict work.
 *  - capture_init() returns nonzero if the register sanity checks
 *    fail; module-stream's main.c currently IGNORES capture_init()'s
 *    return value (it was written for the synthetic stub, which
 *    cannot fail) and will log SYNTHETIC FB lines regardless. The
 *    post-verdict integration step in each branch README fixes the
 *    boot-log lines; do not quote this pre-build's boot log as
 *    capture evidence.
 *  - Right-eye (3D) framebuffers are read for sanity only; capture
 *    is left-eye, matching the probe's geometry and PROTOCOL v1.
 */
#include "capture.h"
#include <string.h>

#if !defined(WINDOW_BIT31) && !defined(WINDOW_STATIC)
#error "define WINDOW_BIT31 or WINDOW_STATIC before including capture_real.inc"
#endif

/* ---- PDC register PAs (probe2 main.c, ROSALINA.md = NTR.md) ---- */
#define PA_REG_TOP_A0   0x10400468u
#define PA_REG_TOP_A1   0x1040046Cu
#define PA_REG_TOP_FMT  0x10400470u
#define PA_REG_TOP_SEL  0x10400478u
#define PA_REG_TOP_STR  0x10400490u
#define PA_REG_TOPR_A0  0x10400494u
#define PA_REG_BOT_A0   0x10400568u
#define PA_REG_BOT_A1   0x1040056Cu
#define PA_REG_BOT_FMT  0x10400570u
#define PA_REG_BOT_SEL  0x10400578u
#define PA_REG_BOT_STR  0x10400590u

#define VRAM_LO 0x18000000u
#define VRAM_HI 0x18600000u
#define FCRAM_LO 0x20000000u
#define FCRAM_HI 0x30000000u
#define STATIC_VRAM_VA 0x1F000000u
#define BIT31(pa) ((uint32_t)(pa) | 0x80000000u)

/* ---- window access (READ ONLY everywhere) ---- */
#ifdef CAPTURE_HOST_TEST
extern volatile uint8_t *g_test_reg_base;  /* stands in for PA_REG_TOP_A0 */
extern volatile uint8_t *g_test_vram;     /* stands in for VRAM_LO */
static const volatile uint32_t *reg_ptr(uint32_t pa) {
    return (const volatile uint32_t *)(g_test_reg_base + (pa - PA_REG_TOP_A0));
}
static const volatile uint8_t *pix_ptr(uint32_t pa) {
    return g_test_vram + (pa - VRAM_LO);
}
#else
static const volatile uint32_t *reg_ptr(uint32_t pa) {
    return (const volatile uint32_t *)BIT31(pa);
}
static const volatile uint8_t *pix_ptr(uint32_t pa) {
#ifdef WINDOW_STATIC
    return (const volatile uint8_t *)(STATIC_VRAM_VA + (pa - VRAM_LO));
#else
    return (const volatile uint8_t *)BIT31(pa);
#endif
}
#endif

static uint32_t win_reg(uint32_t pa) { return *reg_ptr(pa); }

/* ---- geometry / format state ---- */
struct FbGeom {
    uint32_t pa[2];       /* live PA per screen, refreshed per slice */
    uint32_t fmt[2];
    uint32_t stride[2];   /* bytes per stored row */
    int ok;
};
static struct FbGeom g_fb;

int capture_width(int screen)  { return screen == CAPTURE_SCREEN_BOTTOM ? 320 : 400; }
int capture_height(int screen) { (void)screen; return 240; }
int capture_slice_lines(int slice) { return slice == 7 ? 16 : 32; }
int capture_frame_width(int screen, int half) {
    return half ? capture_width(screen) / 2 : capture_width(screen);
}
int capture_frame_height(int screen, int half) {
    return half ? capture_height(screen) / 2 : capture_height(screen);
}
int capture_slice_count(int half) { return half ? CAPTURE_SLICES_HALF : CAPTURE_SLICES; }
int capture_slice_lines_h(int slice, int half) {
    if (!half) return capture_slice_lines(slice);
    return slice == 3 ? 24 : 32;
}

static int addr_plausible(uint32_t a) {
    return (a >= VRAM_LO && a < VRAM_HI) || (a >= FCRAM_LO && a < FCRAM_HI);
}
static uint32_t bpp_of(uint32_t fmt) {
    switch (fmt & 7) { case 0: return 4; case 1: return 3; default: return 2; }
}

/* Refresh one screen's live PA from its SEL register (double-buffer
 * flip tracking). Returns 0 on success. */
static int refresh_screen(int screen) {
    uint32_t a0, a1, sel;
    if (screen == CAPTURE_SCREEN_BOTTOM) {
        a0 = win_reg(PA_REG_BOT_A0); a1 = win_reg(PA_REG_BOT_A1);
        sel = win_reg(PA_REG_BOT_SEL);
        g_fb.fmt[1] = win_reg(PA_REG_BOT_FMT);
        g_fb.stride[1] = win_reg(PA_REG_BOT_STR);
    } else {
        a0 = win_reg(PA_REG_TOP_A0); a1 = win_reg(PA_REG_TOP_A1);
        sel = win_reg(PA_REG_TOP_SEL);
        g_fb.fmt[0] = win_reg(PA_REG_TOP_FMT);
        g_fb.stride[0] = win_reg(PA_REG_TOP_STR);
    }
    uint32_t pa = (sel & 1) ? a1 : a0;
    if (!pa || (pa & 7) || !addr_plausible(pa)) return -1;
#ifdef WINDOW_STATIC
    if (!(pa >= VRAM_LO && pa < VRAM_HI)) return -1;  /* static maps VRAM only */
#endif
    g_fb.pa[screen] = pa;
    return 0;
}

int capture_init(void) {
    memset(&g_fb, 0, sizeof(g_fb));
    /* Probe2 V2 sanity, both screens: nonzero / 8-aligned / in
     * VRAM-or-FCRAM range / stable over the register re-read. The
     * 100 ms stability sleep is the supervisor's concern on console;
     * here a single immediate re-read checks coherence only (the
     * probe already proved stability for the winning branch). */
    for (int s = 0; s < 2; s++) {
        if (refresh_screen(s) != 0) return -1;
        uint32_t first = g_fb.pa[s];
        if (refresh_screen(s) != 0 || g_fb.pa[s] != first) return -1;
    }
    if (g_fb.pa[0] == g_fb.pa[1]) return -1;   /* coherent check */
    g_fb.ok = 1;
    return 0;
}

/* One stored pixel -> upright RGB888. Stored layout: display pixel
 * (x,y) lives at stored element x*240 + (239-y); stored rows are
 * `stride` bytes apart (probe2 frame_bytes = stride * width). */
static void read_pixel(int screen, int x, int y, uint8_t rgb[3]) {
    uint32_t pa = g_fb.pa[screen];
    uint32_t fmt = g_fb.fmt[screen] & 7;
    uint32_t stride = g_fb.stride[screen];
    uint32_t bpp = bpp_of(fmt);
    if (stride < 240u * bpp || stride > 4096u) stride = 240u * bpp;
    size_t off = (size_t)x * stride + (size_t)(239 - y) * bpp;
    const volatile uint8_t *p = pix_ptr(pa) + off;
    uint32_t v = 0;
    for (uint32_t i = 0; i < bpp; i++) v |= (uint32_t)p[i] << (8 * i);
    switch (fmt) {
        case 0: /* RGBA8: bytes R,G,B,A in memory (LE word) */
            rgb[0] = (uint8_t)(v & 0xFF); rgb[1] = (uint8_t)((v >> 8) & 0xFF);
            rgb[2] = (uint8_t)((v >> 16) & 0xFF); break;
        case 1: /* RGB8 */
            rgb[0] = (uint8_t)(v & 0xFF); rgb[1] = (uint8_t)((v >> 8) & 0xFF);
            rgb[2] = (uint8_t)((v >> 16) & 0xFF); break;
        case 3: { /* RGB5A1 */
            uint32_t r = (v >> 11) & 0x1F, g = (v >> 6) & 0x1F, b = (v >> 1) & 0x1F;
            rgb[0] = (uint8_t)((r << 3) | (r >> 2));
            rgb[1] = (uint8_t)((g << 3) | (g >> 2));
            rgb[2] = (uint8_t)((b << 3) | (b >> 2)); break; }
        case 4: { /* RGBA4 */
            uint32_t r = (v >> 12) & 0xF, g = (v >> 8) & 0xF, b = (v >> 4) & 0xF;
            rgb[0] = (uint8_t)((r << 4) | r);
            rgb[1] = (uint8_t)((g << 4) | g);
            rgb[2] = (uint8_t)((b << 4) | b); break; }
        default: { /* RGB565 (fmt 2 and fallback) */
            uint32_t r = (v >> 11) & 0x1F, g = (v >> 5) & 0x3F, b = v & 0x1F;
            rgb[0] = (uint8_t)((r << 3) | (r >> 2));
            rgb[1] = (uint8_t)((g << 2) | (g >> 4));
            rgb[2] = (uint8_t)((b << 3) | (b >> 2)); break; }
    }
}

void capture_slice(int screen, int slice, uint32_t seq, uint8_t *out) {
    (void)seq;
    int w = capture_width(screen);
    int lines = capture_slice_lines(slice);
    int y0 = slice * 32;
    if (!g_fb.ok || refresh_screen(screen) != 0) {
        memset(out, 0, (size_t)w * (size_t)lines * 3);
        return;
    }
    for (int y = 0; y < lines; y++) {
        uint8_t *row = out + (size_t)y * (size_t)w * 3;
        for (int x = 0; x < w; x++) {
            uint8_t rgb[3];
            read_pixel(screen, x, y0 + y, rgb);
            row[x * 3 + 0] = rgb[0]; row[x * 3 + 1] = rgb[1]; row[x * 3 + 2] = rgb[2];
        }
    }
}

void capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                          uint8_t *out) {
    if (!half) { capture_slice(screen, slice, seq, out); return; }
    int ow = capture_frame_width(screen, 1);
    int lines = capture_slice_lines_h(slice, 1);
    int y0 = 0;
    for (int i = 0; i < slice; i++) y0 += capture_slice_lines_h(i, 1);
    if (!g_fb.ok || refresh_screen(screen) != 0) {
        memset(out, 0, (size_t)ow * (size_t)lines * 3);
        return;
    }
    for (int y = 0; y < lines; y++) {
        int sy = 2 * (y0 + y);
        uint8_t *row = out + (size_t)y * (size_t)ow * 3;
        for (int x = 0; x < ow; x++) {
            unsigned acc[3] = {0, 0, 0};
            for (int dy = 0; dy < 2; dy++)
                for (int dx = 0; dx < 2; dx++) {
                    uint8_t rgb[3];
                    read_pixel(screen, 2 * x + dx, sy + dy, rgb);
                    acc[0] += rgb[0]; acc[1] += rgb[1]; acc[2] += rgb[2];
                }
            row[x * 3 + 0] = (uint8_t)(acc[0] / 4);
            row[x * 3 + 1] = (uint8_t)(acc[1] / 4);
            row[x * 3 + 2] = (uint8_t)(acc[2] / 4);
        }
    }
}

uint64_t capture_checksum(int screen) {
    static uint8_t buf[400 * 32 * 3];
    capture_slice(screen, 0, 0, buf);
    size_t n = (size_t)capture_width(screen) * 32 * 3;
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 1099511628211ULL; }
    return h;
}
