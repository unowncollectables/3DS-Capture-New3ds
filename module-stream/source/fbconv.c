/* fbconv.c -- see fbconv.h. Portable C, no console dependencies. */
#include "fbconv.h"
#include <stddef.h>

int fbconv_bpp(uint32_t fmt) {
    switch (fmt) {
    case FB_FMT_RGBA8: return 4;
    case FB_FMT_BGR8: return 3;
    case FB_FMT_RGB565: case FB_FMT_RGB5A1: case FB_FMT_RGBA4: return 2;
    default: return 0;
    }
}

int fbconv_rows(int screen, uint32_t fmt_reg) {
    if (screen == 1) return 320;
    if (fmt_reg & (FB_REG_FMT_3D | FB_REG_FMT_NORMAL)) return 400;
    return 800;
}

const char *fbconv_check(uint32_t fmt, uint32_t stride, int rows) {
    int bpp = fbconv_bpp(fmt);
    if (!bpp) return "bad-format";
    if (rows != 320 && rows != 400 && rows != 800) return "bad-rows";
    if (stride < 240u * (uint32_t)bpp) return "stride-small";
    if (stride > 4096u) return "stride-large";
    return NULL;
}

uint32_t fbconv_frame_bytes(uint32_t fmt, uint32_t stride, int rows) {
    int bpp = fbconv_bpp(fmt);
    if (!bpp || rows <= 0) return 0;
    return (uint32_t)(rows - 1) * stride + 240u * (uint32_t)bpp;
}

/* One stored pixel -> expanded RGB. Byte reads only (no alignment
 * assumptions; BGR8 rows are not word aligned). */
static inline void px(const uint8_t *p, uint32_t fmt, unsigned *r,
                      unsigned *g, unsigned *b) {
    unsigned v, c;
    switch (fmt) {
    case FB_FMT_RGBA8:              /* memory A B G R */
        *r = p[3]; *g = p[2]; *b = p[1]; return;
    case FB_FMT_BGR8:               /* memory B G R */
        *r = p[2]; *g = p[1]; *b = p[0]; return;
    case FB_FMT_RGB565:
        v = (unsigned)p[0] | ((unsigned)p[1] << 8);
        c = (v >> 11) & 0x1F; *r = (c << 3) | (c >> 2);
        c = (v >> 5) & 0x3F;  *g = (c << 2) | (c >> 4);
        c = v & 0x1F;         *b = (c << 3) | (c >> 2);
        return;
    case FB_FMT_RGB5A1:
        v = (unsigned)p[0] | ((unsigned)p[1] << 8);
        c = (v >> 11) & 0x1F; *r = (c << 3) | (c >> 2);
        c = (v >> 6) & 0x1F;  *g = (c << 3) | (c >> 2);
        c = (v >> 1) & 0x1F;  *b = (c << 3) | (c >> 2);
        return;
    default:                        /* RGBA4 */
        v = (unsigned)p[0] | ((unsigned)p[1] << 8);
        c = (v >> 12) & 0xF; *r = (c << 4) | c;
        c = (v >> 8) & 0xF;  *g = (c << 4) | c;
        c = (v >> 4) & 0xF;  *b = (c << 4) | c;
        return;
    }
}

/* Fast path: 1:1, one stored row (= one output column) at a time.
 * The slice's pixels in a stored row are contiguous, so each column
 * is a short sequential read; the switch is hoisted out of the loop. */
#define COLUMN_LOOP(BODY)                                              \
    for (int x = 0; x < out_w; x++) {                                  \
        const uint8_t *p = d->base + (size_t)x * d->stride +           \
                           (size_t)(239 - y0) * bpp;                   \
        uint8_t *o = out + (size_t)x * 3;                              \
        for (int y = 0; y < lines; y++, p -= bpp, o += ostride) {      \
            BODY                                                       \
        }                                                              \
    }

static void slice_1to1(const struct FbDesc *d, int out_w, int y0,
                       int lines, uint8_t *out) {
    const int bpp = fbconv_bpp(d->fmt);
    const size_t ostride = (size_t)out_w * 3;
    unsigned r, g, b;
    switch (d->fmt) {
    case FB_FMT_RGBA8:
        COLUMN_LOOP(o[0] = p[3]; o[1] = p[2]; o[2] = p[1];)
        break;
    case FB_FMT_BGR8:
        COLUMN_LOOP(o[0] = p[2]; o[1] = p[1]; o[2] = p[0];)
        break;
    default:
        COLUMN_LOOP(px(p, d->fmt, &r, &g, &b);
                    o[0] = (uint8_t)r; o[1] = (uint8_t)g; o[2] = (uint8_t)b;)
        break;
    }
}

int fbconv_slice(const struct FbDesc *d, int out_w, int half, int y0,
                 int lines, uint8_t *out) {
    if (!d || !d->base || !out || out_w <= 0 || lines <= 0) return -1;
    if (fbconv_check(d->fmt, d->stride, d->rows)) return -1;
    int hf = d->rows / out_w;
    if (hf * out_w != d->rows || (hf != 1 && hf != 2 && hf != 4)) return -1;
    int vf = half ? 2 : 1;
    if (y0 < 0 || (y0 + lines) * vf > 240) return -1;

    /* Whatever produced the framebuffer did so behind the compiler's
     * back: make sure no earlier read of this memory is reused. */
    __asm__ __volatile__("" ::: "memory");

    if (hf == 1 && vf == 1) {
        slice_1to1(d, out_w, y0, lines, out);
        return 0;
    }
    const int bpp = fbconv_bpp(d->fmt);
    const unsigned n = (unsigned)(hf * vf);
    for (int y = 0; y < lines; y++) {
        int sy = (y0 + y) * vf;            /* first display row */
        uint8_t *o = out + (size_t)y * (size_t)out_w * 3;
        for (int x = 0; x < out_w; x++) {
            unsigned ar = 0, ag = 0, ab = 0, r, g, b;
            for (int dx = 0; dx < hf; dx++) {
                const uint8_t *row = d->base + (size_t)(x * hf + dx) * d->stride;
                for (int dy = 0; dy < vf; dy++) {
                    px(row + (size_t)(239 - (sy + dy)) * bpp, d->fmt, &r, &g, &b);
                    ar += r; ag += g; ab += b;
                }
            }
            o[x * 3 + 0] = (uint8_t)(ar / n);
            o[x * 3 + 1] = (uint8_t)(ag / n);
            o[x * 3 + 2] = (uint8_t)(ab / n);
        }
    }
    return 0;
}
