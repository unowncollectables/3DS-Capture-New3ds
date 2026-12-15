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

int fbconv_region(uint32_t pa, uint32_t bytes, uint32_t fcram_hi) {
    if (!bytes) return 0;
    uint32_t end = pa + bytes;
    if (end < pa) return 0;                        /* wraps */
    if (pa >= FBCONV_VRAM_LO && end <= FBCONV_VRAM_HI)
        return FBCONV_REGION_VRAM;
    if (fcram_hi > FBCONV_FCRAM_LO && pa >= FBCONV_FCRAM_LO && end <= fcram_hi)
        return FBCONV_REGION_FCRAM;
    return 0;
}

const char *fbconv_validate(int screen, uint32_t pa, uint32_t fmt_reg,
                            uint32_t stride, uint32_t fcram_hi) {
    if (!pa) return "addr-zero";
    if (pa == 0xFFFFFFFFu || fmt_reg == 0xFFFFFFFFu || stride == 0xFFFFFFFFu)
        return "reg-garbage";                      /* bus/float value */
    int rows = fbconv_rows(screen, fmt_reg);
    uint32_t fmt = fmt_reg & 7;
    const char *why = fbconv_check(fmt, stride, rows);
    if (why) return why;
    if (pa & 7) return "addr-align";
    if (!fbconv_region(pa, fbconv_frame_bytes(fmt, stride, rows), fcram_hi))
        return "addr-range";
    return NULL;
}

static int s_burst, s_motion;
void fbconv_set_motion(int on) { s_motion = !!on; }
void fbconv_set_burst(int on) { s_burst = on ? 1 : 0; }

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

/* Copy one stored-row span into local memory. Framebuffer memory may
 * be mapped uncached (the bit-31 window also covers IO registers), so
 * the expensive part is the number of bus reads: aligned spans are
 * fetched as 32-bit words (4x fewer reads than bytes). Slice spans
 * start at element multiples of 8 and PA/stride are 8/4-aligned on
 * every real layout, so the word path is the normal one. */
static void copy_span(uint8_t *dst, const uint8_t *src, size_t bytes) {
    if (s_burst && (((uintptr_t)src | (uintptr_t)dst | bytes) & 3u) == 0) {
        const uint32_t *s32 = (const uint32_t *)(const void *)src;
        uint32_t *d32 = (uint32_t *)(void *)dst;
        size_t n = bytes / 4, i = 0;
        for (; i + 8 <= n; i += 8) {
            uint32_t a = s32[i], b = s32[i + 1], c = s32[i + 2], d = s32[i + 3];
            uint32_t e = s32[i + 4], f = s32[i + 5], g = s32[i + 6], h = s32[i + 7];
            d32[i] = a; d32[i + 1] = b; d32[i + 2] = c; d32[i + 3] = d;
            d32[i + 4] = e; d32[i + 5] = f; d32[i + 6] = g; d32[i + 7] = h;
        }
        for (; i < n; i++) d32[i] = s32[i];
        return;
    }
    if ((((uintptr_t)src | bytes) & 3u) == 0) {
        const volatile uint32_t *s32 = (const volatile uint32_t *)(const void *)src;
        uint32_t *d32 = (uint32_t *)(void *)dst;
        for (size_t i = 0; i < bytes / 4; i++) d32[i] = s32[i];
    } else {
        const volatile uint8_t *s8 = src;
        for (size_t i = 0; i < bytes; i++) dst[i] = s8[i];
    }
}

#define MAX_SPAN_PX 64          /* 32 output lines x vertical factor 2 */

int fbconv_slice(const struct FbDesc *d, int out_w, int half, int y0,
                 int lines, uint8_t *out) {
    if (!d || !d->base || !out || out_w <= 0 || lines <= 0) return -1;
    if (fbconv_check(d->fmt, d->stride, d->rows)) return -1;
    int hf = d->rows / out_w;
    if (hf * out_w != d->rows || (hf != 1 && hf != 2 && hf != 4)) return -1;
    int vf = half ? 2 : 1;
    if (y0 < 0 || (y0 + lines) * vf > 240 || lines * vf > MAX_SPAN_PX) return -1;

    const int bpp = fbconv_bpp(d->fmt);
    const int npx = lines * vf;                 /* display rows covered */
    const int first_elem = 239 - (y0 * vf + npx - 1);
    const size_t span = (size_t)npx * (size_t)bpp;
    const size_t ostride = (size_t)out_w * 3;
    const unsigned n = (unsigned)(hf * vf);
    /* span buffers: [dx][elem]; uint32_t for alignment */
    uint32_t spanbuf[4][MAX_SPAN_PX];

    /* Read just one stored row per output column. Keep the vertical
     * two-pixel filter to preserve thin horizontal strokes. */
    if (s_motion && half && hf >= 2) {
        for (int x = 0; x < out_w; x++) {
            const uint8_t *src = d->base + (size_t)(x * hf) * d->stride
                                 + (size_t)first_elem * bpp;
            copy_span((uint8_t *)spanbuf[0], src, span);
            for (int y = 0; y < lines; y++) {
                const uint8_t *p = (const uint8_t *)spanbuf[0]
                                   + (lines - 1 - y) * 2 * bpp;
                uint8_t *o = out + y * ostride + 3 * x;
                if (d->fmt == FB_FMT_BGR8) {
                    o[0] = (p[2] + p[5]) >> 1;
                    o[1] = (p[1] + p[4]) >> 1;
                    o[2] = (p[0] + p[3]) >> 1;
                } else {
                    unsigned r, g, b, r2, g2, b2;
                    px(p, d->fmt, &r, &g, &b);
                    px(p + bpp, d->fmt, &r2, &g2, &b2);
                    o[0] = (r + r2) >> 1;
                    o[1] = (g + g2) >> 1;
                    o[2] = (b + b2) >> 1;
                }
            }
        }
        return 0;
    }

    for (int x = 0; x < out_w; x++) {
        for (int dx = 0; dx < hf; dx++)
            copy_span((uint8_t *)spanbuf[dx],
                      d->base + (size_t)(x * hf + dx) * d->stride +
                      (size_t)first_elem * (size_t)bpp, span);
        uint8_t *o = out + (size_t)x * 3;
        if (n == 1) {
            /* element e of the span is display row y0+(npx-1-e) */
            const uint8_t *sp = (const uint8_t *)spanbuf[0] + span - (size_t)bpp;
            switch (d->fmt) {
            case FB_FMT_RGBA8:
                for (int y = 0; y < lines; y++, sp -= 4, o += ostride) {
                    o[0] = sp[3]; o[1] = sp[2]; o[2] = sp[1];
                }
                break;
            case FB_FMT_BGR8:
                for (int y = 0; y < lines; y++, sp -= 3, o += ostride) {
                    o[0] = sp[2]; o[1] = sp[1]; o[2] = sp[0];
                }
                break;
            case FB_FMT_RGB565:
                /* The common case (HOME, most ports): one halfword
                 * load per pixel and no per-pixel format switch. spanbuf
                 * is word aligned and the span is a multiple of 2 bytes,
                 * so every halfword is aligned. Bytes identical to px(). */
                for (int y = 0; y < lines; y++, sp -= 2, o += ostride) {
                    unsigned v = *(const uint16_t *)(const void *)sp;
                    unsigned c = (v >> 11) & 0x1F;
                    o[0] = (uint8_t)((c << 3) | (c >> 2));
                    c = (v >> 5) & 0x3F;
                    o[1] = (uint8_t)((c << 2) | (c >> 4));
                    c = v & 0x1F;
                    o[2] = (uint8_t)((c << 3) | (c >> 2));
                }
                break;
            default:
                for (int y = 0; y < lines; y++, sp -= bpp, o += ostride) {
                    unsigned r, g, b;
                    px(sp, d->fmt, &r, &g, &b);
                    o[0] = (uint8_t)r; o[1] = (uint8_t)g; o[2] = (uint8_t)b;
                }
                break;
            }
            continue;
        }
        for (int y = 0; y < lines; y++, o += ostride) {
            unsigned ar = 0, ag = 0, ab = 0, r, g, b;
            for (int dx = 0; dx < hf; dx++) {
                const uint8_t *sb = (const uint8_t *)spanbuf[dx];
                for (int dy = 0; dy < vf; dy++) {
                    int e = npx - 1 - (y * vf + dy);
                    px(sb + (size_t)e * (size_t)bpp, d->fmt, &r, &g, &b);
                    ar += r; ag += g; ab += b;
                }
            }
            o[0] = (uint8_t)(ar / n);
            o[1] = (uint8_t)(ag / n);
            o[2] = (uint8_t)(ab / n);
        }
    }
    return 0;
}
