/* test_fb.c -- host tests for the real-framebuffer path:
 *   fbconv.c   format conversion + de-rotation + stride + wide mode +
 *              half-res box mean, against an INDEPENDENT encoder of the
 *              stored layout (written from the layout spec, not from
 *              fbconv's code).
 *   capture.c  source dispatch, per-frame latching, fallback to the
 *              pattern, recovery, log capping (fake fbsrc).
 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "capture.h"
#include "fbconv.h"
#include "fake_fbsrc.h"

static int *pchecks, *pfails;
#define CHECK(cond, ...) do { (*pchecks)++; if (!(cond)) { (*pfails)++; \
    printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); \
    printf("\n"); } } while (0)

/* ---- independent stored-layout encoder ---- */
static uint32_t lcg = 12345;
static uint8_t rnd8(void) { lcg = lcg * 1103515245u + 12345u; return (uint8_t)(lcg >> 16); }

static int bpp_spec(int fmt) { static const int b[5] = {4, 3, 2, 2, 2}; return b[fmt]; }

/* Store display pixel (r,g,b) into stored element at p, per format. */
static void store_px(uint8_t *p, int fmt, uint8_t r, uint8_t g, uint8_t b) {
    uint32_t v;
    switch (fmt) {
    case 0: v = ((uint32_t)r << 24) | ((uint32_t)g << 16) | ((uint32_t)b << 8) | 0xA5u;
        p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
        return;
    case 1: p[0] = b; p[1] = g; p[2] = r; return;
    case 2: v = ((uint32_t)(r >> 3) << 11) | ((uint32_t)(g >> 2) << 5) | (b >> 3); break;
    case 3: v = ((uint32_t)(r >> 3) << 11) | ((uint32_t)(g >> 3) << 6) | ((uint32_t)(b >> 3) << 1) | 1u; break;
    default: v = ((uint32_t)(r >> 4) << 12) | ((uint32_t)(g >> 4) << 8) | ((uint32_t)(b >> 4) << 4) | 0xFu; break;
    }
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8);
}

/* What a stored (r,g,b) reads back as: channel quantisation with
 * bit-replication expansion. */
static uint8_t q(uint8_t c, int bits) {
    if (bits == 8) return c;
    unsigned v = c >> (8 - bits);
    unsigned out = 0; int have = 0;
    while (have < 8) { out = (out << bits) | v; have += bits; }
    return (uint8_t)(out >> (have - 8));
}
static void quant(int fmt, uint8_t *rgb) {
    static const int bits[5][3] = {{8,8,8},{8,8,8},{5,6,5},{5,5,5},{4,4,4}};
    for (int c = 0; c < 3; c++) rgb[c] = q(rgb[c], bits[fmt][c]);
}

#define MAXROWS 800
static uint8_t img[MAXROWS][240][3];       /* [display x][display y] */
static uint8_t fbmem[MAXROWS * 1024];
static uint8_t outbuf[400 * 32 * 3];

/* Build a random image of "rows" display columns, store it, return desc. */
static struct FbDesc make_fb(int fmt, int rows, uint32_t stride) {
    memset(fbmem, 0xEE, sizeof(fbmem));          /* padding = garbage */
    for (int x = 0; x < rows; x++)
        for (int y = 0; y < 240; y++) {
            uint8_t *c = img[x][y];
            c[0] = rnd8(); c[1] = rnd8(); c[2] = rnd8();
            store_px(fbmem + (size_t)x * stride + (size_t)(239 - y) * bpp_spec(fmt),
                     fmt, c[0], c[1], c[2]);
            quant(fmt, c);
        }
    struct FbDesc d = { fbmem, (uint32_t)fmt, stride, rows };
    return d;
}

/* Expected output pixel: box mean over hf x vf expanded values. */
static void expect_px(int x, int y, int hf, int vf, uint8_t *o) {
    unsigned acc[3] = {0, 0, 0};
    for (int dx = 0; dx < hf; dx++)
        for (int dy = 0; dy < vf; dy++)
            for (int c = 0; c < 3; c++) acc[c] += img[x * hf + dx][y * vf + dy][c];
    for (int c = 0; c < 3; c++) o[c] = (uint8_t)(acc[c] / (unsigned)(hf * vf));
}

static int check_frame(const struct FbDesc *d, int out_w, int half) {
    int hf = d->rows / out_w, vf = half ? 2 : 1, bad = 0, y0 = 0;
    int n = capture_slice_count(half);
    for (int s = 0; s < n; s++) {
        int lines = capture_slice_lines_h(s, half);
        if (fbconv_slice(d, out_w, half, y0, lines, outbuf) != 0) return -1;
        for (int y = 0; y < lines; y++)
            for (int x = 0; x < out_w; x++) {
                uint8_t e[3];
                expect_px(x, y0 + y, hf, vf, e);
                if (memcmp(e, outbuf + ((size_t)y * out_w + x) * 3, 3)) bad++;
            }
        y0 += lines;
    }
    return bad;
}

static void test_fbconv(void) {
    static const char *fname[5] = {"RGBA8", "BGR8", "RGB565", "RGB5A1", "RGBA4"};
    for (int fmt = 0; fmt < 5; fmt++) {
        int bpp = bpp_spec(fmt);
        CHECK(fbconv_bpp((uint32_t)fmt) == bpp, "bpp %s", fname[fmt]);
        for (int screen = 0; screen < 2; screen++) {
            int rows = screen ? 320 : 400;
            static const int pads[3] = {0, 3, 24};   /* 3: unaligned rows */
            for (int pi = 0; pi < 3; pi++) {
                int pad = pads[pi];
                uint32_t stride = 240u * (uint32_t)bpp + (uint32_t)pad;
                struct FbDesc d = make_fb(fmt, rows, stride);
                int full = check_frame(&d, rows, 0);
                CHECK(full == 0, "%s %s stride=%u full-res: %d bad px", fname[fmt],
                      screen ? "bottom" : "top", stride, full);
                int half = check_frame(&d, rows / 2, 1);
                CHECK(half == 0, "%s %s stride=%u half-res: %d bad px", fname[fmt],
                      screen ? "bottom" : "top", stride, half);
            }
        }
        /* top wide mode: 800 stored rows -> 400 / 200 output */
        struct FbDesc w = make_fb(fmt, 800, 240u * (uint32_t)bpp);
        CHECK(check_frame(&w, 400, 0) == 0, "%s wide full-res", fname[fmt]);
        CHECK(check_frame(&w, 200, 1) == 0, "%s wide half-res", fname[fmt]);
    }

    /* Byte-order spot checks, straight from the format table. */
    {   /* single stored element at display (0, 239) = element 0 */
        static uint8_t buf[400 * 240 * 4];
        memset(buf, 0, sizeof(buf));
        buf[0] = 0x11; buf[1] = 0x22; buf[2] = 0x33; buf[3] = 0x44;   /* A B G R */
        struct FbDesc d = { buf, FB_FMT_RGBA8, 240 * 4, 400 };
        fbconv_slice(&d, 400, 0, 224, 16, outbuf);
        uint8_t *o = outbuf + (size_t)15 * 400 * 3;                   /* y = 239 */
        CHECK(o[0] == 0x44 && o[1] == 0x33 && o[2] == 0x22, "RGBA8 byte order (got %02x %02x %02x)", o[0], o[1], o[2]);
        memset(buf, 0, sizeof(buf));
        buf[0] = 1; buf[1] = 2; buf[2] = 3;                           /* B G R */
        struct FbDesc e = { buf, FB_FMT_BGR8, 240 * 3, 400 };
        fbconv_slice(&e, 400, 0, 224, 16, outbuf);
        CHECK(o[0] == 3 && o[1] == 2 && o[2] == 1, "BGR8 byte order");
        memset(buf, 0, sizeof(buf));
        buf[0] = 0x00; buf[1] = 0xF8;                                 /* 0xF800 red */
        struct FbDesc f = { buf, FB_FMT_RGB565, 240 * 2, 400 };
        fbconv_slice(&f, 400, 0, 224, 16, outbuf);
        CHECK(o[0] == 255 && o[1] == 0 && o[2] == 0, "RGB565 red");
        /* stored row 1 = display column 1; element 239 = display row 0 */
        memset(buf, 0, sizeof(buf));
        buf[240 * 2 + 239 * 2] = 0x1F;                                /* blue */
        fbconv_slice(&f, 400, 0, 0, 32, outbuf);
        CHECK(outbuf[3 + 2] == 255 && outbuf[2] == 0, "rotation: stored row 1 elem 239 -> (1,0)");
    }

    CHECK(fbconv_rows(0, FB_REG_FMT_3D | 2) == 400, "rows 3D");
    CHECK(fbconv_rows(0, FB_REG_FMT_NORMAL | 1) == 400, "rows 2D");
    CHECK(fbconv_rows(0, 2) == 800, "rows wide");
    CHECK(fbconv_rows(1, 2) == 320, "rows bottom");
    CHECK(fbconv_check(5, 960, 400) != NULL, "reject fmt 5");
    CHECK(fbconv_check(0, 959, 400) != NULL, "reject short stride");
    CHECK(fbconv_check(2, 8192, 400) != NULL, "reject huge stride");
    CHECK(fbconv_check(2, 480, 401) != NULL, "reject odd rows");
    CHECK(fbconv_check(2, 480, 320) == NULL, "accept 565 bottom");
    CHECK(fbconv_frame_bytes(2, 480, 320) == 319u * 480u + 480u, "frame bytes");
    struct FbDesc bad = make_fb(2, 400, 480);
    CHECK(fbconv_slice(&bad, 320, 0, 0, 32, outbuf) == -1, "reject out_w/rows mismatch");
    CHECK(fbconv_slice(&bad, 400, 0, 230, 32, outbuf) == -1, "reject slice past 240");
    CHECK(fbconv_slice(&bad, 200, 1, 100, 32, outbuf) == -1, "reject half slice past 120");
}

/* ---- capture.c dispatch ---- */
static char logs[256][200];
static int nlogs;
static void tlog(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt);
    if (nlogs < 256) vsnprintf(logs[nlogs++], 200, fmt, ap);
    va_end(ap);
}
static int log_count(const char *needle) {
    int n = 0;
    for (int i = 0; i < nlogs; i++) if (strstr(logs[i], needle)) n++;
    return n;
}

static uint8_t pat[400 * 32 * 3];
static uint8_t fbA[400 * 240 * 2], fbB[400 * 240 * 2], fbR[400 * 240 * 2], fbBot[320 * 240 * 2];

static void fill565(uint8_t *buf, int rows, uint16_t v) {
    for (int i = 0; i < rows * 240; i++) { buf[2 * i] = (uint8_t)v; buf[2 * i + 1] = (uint8_t)(v >> 8); }
}
static struct FbLatch latch_for(uint8_t *buf, int rows, uint32_t pa) {
    struct FbLatch l;
    memset(&l, 0, sizeof(l));
    l.d.base = buf; l.d.fmt = FB_FMT_RGB565; l.d.stride = 480; l.d.rows = rows;
    l.pa = pa; l.fmt_reg = FB_REG_FMT_NORMAL | FB_FMT_RGB565;
    return l;
}
static int all_px(const uint8_t *o, int w, int lines, uint8_t r, uint8_t g, uint8_t b) {
    for (int i = 0; i < w * lines; i++)
        if (o[3 * i] != r || o[3 * i + 1] != g || o[3 * i + 2] != b) return 0;
    return 1;
}

static void test_capture_dispatch(void) {
    capture_set_logger(tlog);

    /* 1. default: pattern, fbsrc never touched */
    memset(&g_fake, 0, sizeof(g_fake));
    nlogs = 0;
    capture_configure(CAPTURE_SOURCE_PATTERN, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    capture_slice_scaled(0, 0, 7, 0, outbuf);
    synth_slice_scaled(0, 0, 7, 0, pat);
    CHECK(!memcmp(outbuf, pat, 400 * 32 * 3), "pattern source == synth");
    CHECK(g_fake.init_calls == 0 && g_fake.latch_calls[0] == 0, "pattern never calls fbsrc");
    CHECK(nlogs == 0, "pattern source logs nothing");

    /* 2. fb requested but no method: pattern + log */
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = -1;
    nlogs = 0;
    capture_configure(CAPTURE_SOURCE_FB, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    CHECK(!capture_fb_ready(), "fb not ready when init fails");
    CHECK(log_count("reason=fb-unavailable") == 1, "fb-unavailable logged");
    capture_slice_scaled(1, 0, 3, 0, outbuf);
    synth_slice_scaled(1, 0, 3, 0, pat);
    CHECK(!memcmp(outbuf, pat, 320 * 32 * 3), "unavailable fb -> pattern");
    CHECK(g_fake.latch_calls[1] == 0, "no latch without a method");

    /* 3. fb live */
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = FBM_BIT31;
    fill565(fbA, 400, 0xF800);        /* red */
    fill565(fbB, 400, 0x07E0);        /* green */
    fill565(fbR, 400, 0x001F);        /* blue */
    fill565(fbBot, 320, 0xFFFF);      /* white */
    g_fake.latch[0] = latch_for(fbA, 400, 0x18000000);
    g_fake.latch[1] = latch_for(fbBot, 320, 0x18100000);
    nlogs = 0;
    capture_configure(CAPTURE_SOURCE_FB, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    CHECK(capture_fb_ready() && !strcmp(capture_fb_method(), "bit31"), "fb ready, method bit31");
    capture_slice_scaled(0, 0, 0, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 255, 0, 0), "top slice 0 is the fb (red)");
    /* buffer flips after slice 0: the frame keeps its latch */
    g_fake.latch[0] = latch_for(fbB, 400, 0x18200000);
    capture_slice_scaled(0, 1, 0, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 255, 0, 0), "slice 1 keeps the frame's latch");
    CHECK(g_fake.latch_calls[0] == 1, "one latch per frame (got %d)", g_fake.latch_calls[0]);
    capture_slice_scaled(0, 0, 1, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0), "next frame follows the flip (green)");
    capture_slice_scaled(1, 0, 0, 1, outbuf);
    CHECK(all_px(outbuf, 160, 32, 255, 255, 255), "bottom half-res from fb");
    CHECK(log_count("screen=top state=LIVE") == 1, "LIVE logged once for top");
    uint32_t pa, fr, st;
    CHECK(capture_latch_info(0, &pa, &fr, &st) == 0 && pa == 0x18200000 && st == 480, "latch info");

    /* 4. failure -> pattern for the whole frame, one FALLBACK line, recovery */
    g_fake.fail[0] = "addr-range";
    capture_slice_scaled(0, 0, 9, 0, outbuf);
    synth_slice_scaled(0, 0, 9, 0, pat);
    CHECK(!memcmp(outbuf, pat, 400 * 32 * 3), "failed latch -> pattern slice 0");
    g_fake.fail[0] = NULL;            /* recovers mid-frame: must NOT switch */
    capture_slice_scaled(0, 3, 9, 0, outbuf);
    synth_slice_scaled(0, 3, 9, 0, pat);
    CHECK(!memcmp(outbuf, pat, 400 * 32 * 3), "rest of a fallback frame stays pattern");
    g_fake.fail[0] = "addr-range";
    capture_slice_scaled(0, 0, 10, 0, outbuf);
    CHECK(log_count("state=FALLBACK reason=addr-range") == 1, "FALLBACK logged once across repeats");
    CHECK(capture_latch_info(0, &pa, &fr, &st) == -1, "no latch info on a pattern frame");
    g_fake.fail[0] = NULL;
    capture_slice_scaled(0, 0, 11, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0), "recovered to fb");
    CHECK(log_count("screen=top state=LIVE") == 2, "LIVE re-logged on recovery");
    uint32_t nf, np;
    capture_counters(&nf, &np);
    CHECK(nf == 4 && np == 2, "counters fb=%u pattern=%u", nf, np);

    /* 5. geometry change re-logs LIVE -- but only a LAYOUT change: the
     * 3D / display-mode bits alone do not move a pixel (hardware round
     * 4: they were counted as geometry changes) */
    g_fake.latch[0].fmt_reg = FB_REG_FMT_3D | FB_FMT_RGB565;
    capture_slice_scaled(0, 0, 12, 0, outbuf);
    CHECK(log_count("screen=top state=LIVE") == 2, "3D bit alone is not a layout change");
    g_fake.latch[0].fmt_reg = FB_REG_FMT_NORMAL | 0x300 | FB_FMT_RGB565;
    capture_slice_scaled(0, 0, 12, 0, outbuf);
    CHECK(log_count("screen=top state=LIVE") == 2, "display-mode bits alone are not a layout change");
    g_fake.latch[0].fmt_reg = FB_REG_FMT_3D | FB_FMT_RGB5A1;
    capture_slice_scaled(0, 0, 12, 0, outbuf);
    CHECK(log_count("screen=top state=LIVE") == 3, "pixel-format change re-logged");

    /* 6. right eye requested: top only */
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = FBM_BIT31;
    g_fake.latch[0] = latch_for(fbA, 400, 0x18000000);
    g_fake.latch[1] = latch_for(fbBot, 320, 0x18100000);
    g_fake.has_right = 1;
    g_fake.right = latch_for(fbR, 400, 0x18300000);
    g_fake.right.eye_right = 1;
    nlogs = 0;
    capture_configure(CAPTURE_SOURCE_FB, FBM_BIT31, 1, FBSEL_OWN);
    capture_init();
    capture_slice_scaled(0, 0, 0, 0, outbuf);
    CHECK(g_fake.last_want_right[0] == 1, "top asks for right eye");
    CHECK(all_px(outbuf, 400, 32, 0, 0, 255), "right eye buffer used");
    CHECK(log_count("eye=right") >= 1, "eye=right logged");
    capture_slice_scaled(1, 0, 0, 0, outbuf);
    CHECK(g_fake.last_want_right[1] == 0, "bottom never asks for right eye");

    /* 7. flapping is capped */
    nlogs = 0;
    for (int i = 0; i < 200; i++) {
        g_fake.fail[0] = (i & 1) ? "addr-zero" : NULL;
        capture_slice_scaled(0, 0, (uint32_t)i, 0, outbuf);
    }
    CHECK(nlogs <= 42, "flapping log capped (%d lines)", nlogs);
    CHECK(log_count("further=suppressed") == 1, "suppression noted once");

    capture_configure(CAPTURE_SOURCE_PATTERN, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    capture_set_logger(NULL);
}

#include <time.h>
static double now_s(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}
void bench_fb(void) {
    static const char *fname[5] = {"RGBA8", "BGR8", "RGB565", "RGB5A1", "RGBA4"};
    for (int fmt = 0; fmt <= 2; fmt++) {
        struct FbDesc d = make_fb(fmt, 400, 240u * (uint32_t)bpp_spec(fmt));
        for (int half = 0; half <= 1; half++) {
            int frames = 200, n = capture_slice_count(half);
            double t0 = now_s();
            for (int f = 0; f < frames; f++) {
                int y0 = 0;
                for (int s2 = 0; s2 < n; s2++) {
                    int lines = capture_slice_lines_h(s2, half);
                    fbconv_slice(&d, half ? 200 : 400, half, y0, lines, outbuf);
                    y0 += lines;
                }
            }
            printf("bench fbconv %-6s top %s: %.3f ms/frame (host)\n", fname[fmt],
                   half ? "half" : "full", (now_s() - t0) * 1000.0 / frames);
        }
    }
}

/* ---- chain: stored framebuffer -> capture.c -> JPEG -> decode ----
 * A smooth RGB565 test card goes through the real capture dispatch and
 * the module's slice encoder; decoding it back must match the
 * upright source within normal JPEG error (PSNR), at full and half res,
 * proving orientation, colour order and slicing end to end. */
#include <math.h>
#include <jpeglib.h>
#include "jpeg_slice_encoder.h"

static uint8_t jpg[163840];
static uint8_t dec[400 * 240 * 3];

static int decode(const uint8_t *buf, size_t len, int *w, int *h) {
    struct jpeg_decompress_struct c;
    struct jpeg_error_mgr e;
    c.err = jpeg_std_error(&e);
    jpeg_create_decompress(&c);
    jpeg_mem_src(&c, buf, (unsigned long)len);
    if (jpeg_read_header(&c, TRUE) != JPEG_HEADER_OK) { jpeg_destroy_decompress(&c); return -1; }
    jpeg_start_decompress(&c);
    *w = (int)c.output_width; *h = (int)c.output_height;
    while (c.output_scanline < c.output_height) {
        uint8_t *row = dec + (size_t)c.output_scanline * (size_t)c.output_width * 3;
        jpeg_read_scanlines(&c, &row, 1);
    }
    jpeg_finish_decompress(&c);
    jpeg_destroy_decompress(&c);
    return 0;
}

/* ---- review pass 3: fb_cache, fb_snapshot, flip counter, log cap ---- */
static uint8_t frameA[200 * 120 * 3], frameB[200 * 120 * 3];

static void run_frame(int screen, int half, uint8_t *dst) {
    int w = capture_frame_width(screen, half), y = 0;
    for (int s = 0; s < capture_slice_count(half); s++) {
        capture_slice_scaled(screen, s, 0, half, outbuf);
        int lines = capture_slice_lines_h(s, half);
        if (dst) memcpy(dst + (size_t)y * w * 3, outbuf, (size_t)lines * w * 3);
        y += lines;
    }
}

static void fb_setup(int flush, int snapshot) {
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = FBM_BIT31;
    fill565(fbA, 400, 0xF800);
    fill565(fbB, 400, 0x07E0);
    fill565(fbBot, 320, 0xFFFF);
    g_fake.latch[0] = latch_for(fbA, 400, 0x18000000);
    g_fake.latch[1] = latch_for(fbBot, 320, 0x18100000);
    nlogs = 0;
    capture_set_options(flush, snapshot);
    capture_configure(CAPTURE_SOURCE_FB, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
}

static void test_capture_pass3(void) {
    capture_set_logger(tlog);

    /* fb_cache off (default): never flushes */
    fb_setup(0, 0);
    run_frame(0, 0, NULL);
    CHECK(g_fake.flush_calls == 0, "fb_cache=off never flushes");
    CHECK(log_count("cache=off snapshot=off") == 1, "init line shows cache/snapshot off");

    /* fb_cache=flush: once per latched frame; a refusal turns it off
     * once (logged) and reading carries on as the default does */
    fb_setup(1, 0);
    run_frame(0, 0, NULL);
    CHECK(g_fake.flush_calls == 1, "flush once per frame (got %d)", g_fake.flush_calls);
    g_fake.flush_fail = "refused";
    capture_slice_scaled(0, 0, 0, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 255, 0, 0), "refused flush still reads the fb");
    CHECK(log_count("cache=off reason=refused") == 1, "refusal logged once");
    run_frame(0, 0, NULL);
    run_frame(1, 0, NULL);
    CHECK(g_fake.flush_calls == 2, "no flush after a refusal (got %d)", g_fake.flush_calls);
    CHECK(log_count("cache=off reason=") == 1, "refusal not re-logged");

    /* fb_snapshot: half-res output identical to the sliced path */
    fb_setup(0, 0);
    for (int i = 0; i < 400 * 240; i++) {      /* a gradient, not flat */
        uint16_t v = (uint16_t)(i * 2654435761u >> 16);
        fbA[2 * i] = (uint8_t)v; fbA[2 * i + 1] = (uint8_t)(v >> 8);
    }
    run_frame(0, 1, frameA);
    capture_set_options(0, 1);
    run_frame(0, 1, frameB);
    CHECK(!memcmp(frameA, frameB, sizeof(frameA)), "snapshot half-res == sliced half-res");
    CHECK(log_count("snapshot=off") == 1, "snapshot had memory");

    /* the point of it: the game redraws/flips after slice 0 */
    fb_setup(0, 1);
    capture_slice_scaled(0, 0, 0, 1, outbuf);
    fill565(fbA, 400, 0x001F);                 /* buffer redrawn blue */
    g_fake.latch[0] = latch_for(fbB, 400, 0x18200000);
    int torn = 0;
    for (int sl = 1; sl < 4; sl++) {
        capture_slice_scaled(0, sl, 0, 1, outbuf);
        if (!all_px(outbuf, 200, capture_slice_lines_h(sl, 1), 255, 0, 0)) torn = 1;
    }
    CHECK(!torn, "snapshot: whole half frame is the slice-0 picture");
    fb_setup(0, 0);
    capture_slice_scaled(0, 0, 0, 1, outbuf);
    fill565(fbA, 400, 0x001F);
    capture_slice_scaled(0, 1, 0, 1, outbuf);
    CHECK(all_px(outbuf, 200, 32, 0, 0, 255), "without snapshot the redraw shows (control)");

    /* full-res frames do not fit: read as before, logged once */
    fb_setup(0, 1);
    run_frame(0, 0, NULL);
    run_frame(0, 0, NULL);
    CHECK(log_count("snapshot=half-only") == 1, "full-res skip logged once");
    capture_slice_scaled(0, 7, 0, 0, outbuf);
    CHECK(all_px(outbuf, 400, capture_slice_lines_h(7, 0), 255, 0, 0), "full-res still live");
    /* the next half frame after full ones still snapshots correctly */
    run_frame(0, 1, frameB);
    CHECK(all_px(frameB, 200, 120, 255, 0, 0), "half after full: snapshot ok");

    /* flip counter: buffer changes between latch and end of read */
    fb_setup(0, 0);
    run_frame(0, 0, NULL);
    CHECK(capture_flips_mid() == 0, "steady buffer: no mid-frame flips");
    g_fake.flip_after = g_fake.latch_calls[0] + 2;   /* the end-of-frame check */
    g_fake.alt_pa = 0x18300000;
    run_frame(0, 0, NULL);
    CHECK(capture_flips_mid() == 1, "flip during read counted (got %u)", (unsigned)capture_flips_mid());
    fb_setup(0, 1);
    g_fake.flip_after = 2; g_fake.alt_pa = 0x18300000;
    run_frame(0, 1, NULL);
    CHECK(capture_flips_mid() == 1, "snapshot: flip during the burst counted");

    /* transition log: capped, then a summary every 1000 */
    fb_setup(0, 0);
    for (int i = 0; i < 2100; i++) {
        g_fake.fail[0] = (i & 1) ? NULL : "addr-range";
        capture_slice_scaled(0, 0, 0, 0, outbuf);
    }
    CHECK(log_count("further=suppressed") == 1, "cap notice once");
    CHECK(log_count("CAPTURE suppressed=1000 ") == 1 && log_count("CAPTURE suppressed=2000 ") == 1,
          "periodic suppressed summaries");
    CHECK(nlogs < 60, "log stays bounded (%d lines)", nlogs);

    /* shutdown: the fb is closed and the snapshot freed; frames after
     * it are the pattern (no stale pointer use) */
    fb_setup(0, 1);
    run_frame(0, 1, NULL);
    capture_shutdown();
    synth_slice_scaled(0, 0, 0, 1, pat);
    capture_slice_scaled(0, 0, 0, 1, outbuf);
    CHECK(!memcmp(outbuf, pat, 200 * 32 * 3), "after shutdown: pattern");
    capture_set_options(0, 0);
}

static void test_fb_jpeg_chain(void) {
    static uint8_t fbc[400 * 240 * 2];
    /* upright card: R ramps with x, G with y, B = checker-ish blocks */
    for (int x = 0; x < 400; x++)
        for (int y = 0; y < 240; y++) {
            uint8_t r = (uint8_t)(x * 255 / 399), g = (uint8_t)(y * 255 / 239);
            uint8_t b = (uint8_t)((((x / 50) + (y / 40)) & 1) ? 220 : 30);
            store_px(fbc + (size_t)x * 480 + (size_t)(239 - y) * 2, FB_FMT_RGB565, r, g, b);
        }
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = FBM_BIT31;
    g_fake.latch[0] = latch_for(fbc, 400, 0x18000000);
    capture_configure(CAPTURE_SOURCE_FB, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    for (int half = 0; half <= 1; half++) {
        int w = capture_frame_width(0, half), h = capture_frame_height(0, half);
        JsliceEnc *enc = jslice_open(w, h, 85, jpg, sizeof(jpg));
        int ok = enc != NULL, n = capture_slice_count(half);
        for (int s2 = 0; ok && s2 < n; s2++) {
            capture_slice_scaled(0, s2, 0, half, outbuf);
            ok = jslice_feed(enc, outbuf, capture_slice_lines_h(s2, half)) == JSLICE_OK;
        }
        size_t len = 0;
        ok = ok && jslice_finish(enc, &len) == JSLICE_OK;
        if (enc) jslice_close(enc);
        int dw = 0, dh = 0;
        ok = ok && decode(jpg, len, &dw, &dh) == 0 && dw == w && dh == h;
        double se = 0, se_flip = 0;
        if (ok) {
            int hf = half ? 2 : 1;
            for (int y = 0; y < h; y++)
                for (int x = 0; x < w; x++) {
                    unsigned acc[3] = {0, 0, 0};
                    for (int dx = 0; dx < hf; dx++)
                        for (int dy = 0; dy < hf; dy++) {
                            const uint8_t *p = fbc + (size_t)(x * hf + dx) * 480 +
                                               (size_t)(239 - (y * hf + dy)) * 2;
                            unsigned v = p[0] | (p[1] << 8), c;
                            c = (v >> 11) & 31; acc[0] += (c << 3) | (c >> 2);
                            c = (v >> 5) & 63;  acc[1] += (c << 2) | (c >> 4);
                            c = v & 31;         acc[2] += (c << 3) | (c >> 2);
                        }
                    for (int c = 0; c < 3; c++) {
                        double ref = acc[c] / (double)(hf * hf);
                        double d = (double)dec[((size_t)y * w + x) * 3 + c] - ref;
                        double f = (double)dec[((size_t)(h - 1 - y) * w + x) * 3 + c] - ref;
                        se += d * d;
                        se_flip += f * f;
                    }
                }
        }
        double mse = se / ((double)w * h * 3), msef = se_flip / ((double)w * h * 3);
        double psnr = mse > 0 ? 10.0 * log10(255.0 * 255.0 / mse) : 99.0;
        double psnr_flip = msef > 0 ? 10.0 * log10(255.0 * 255.0 / msef) : 99.0;
        /* half res has the same hard checker edges in a quarter of the
         * pixels, so JPEG costs it more; a wrong orientation or channel
         * order lands far below either bar (the flipped comparison). */
        CHECK(ok && psnr > (half ? 23.0 : 27.0) && psnr_flip < 15.0,
              "fb -> capture -> JPEG -> decode %s: ok=%d PSNR=%.1f dB (upside-down %.1f dB)",
              half ? "half" : "full", ok, psnr, psnr_flip);
        if (getenv("FB_CHAIN_VERBOSE"))
            printf("chain %s: PSNR %.1f dB, upside-down %.1f dB\n", half ? "half" : "full", psnr, psnr_flip);
    }
    capture_configure(CAPTURE_SOURCE_PATTERN, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
}

/* ---- hardware round 1: read validation, backoff, settle, revalidate ---- */
static uint32_t fake_now;
static uint32_t fake_clock(void) { return fake_now; }

static void test_validate(void) {
    const uint32_t HI = 0x30000000u;        /* New 3DS, 256 MB */
    /* the geometries Nate's console actually showed (step 10 log) */
    CHECK(fbconv_validate(0, 0x20000000u, 0x80142, 480, HI) == NULL, "HBL top rgb565 ok");
    CHECK(fbconv_validate(0, 0x2008CA00u, 0x80121, 720, HI) == NULL, "HBL top 3D bgr8 ok");
    CHECK(fbconv_validate(1, 0x20119400u, 0x80101, 720, HI) == NULL, "bottom bgr8 ok");
    /* transition garbage */
    CHECK(!strcmp(fbconv_validate(0, 0, 0x80142, 480, HI), "addr-zero"), "pa 0");
    CHECK(!strcmp(fbconv_validate(0, 0xFFFFFFFFu, 0x80142, 480, HI), "reg-garbage"), "pa all ones");
    CHECK(!strcmp(fbconv_validate(0, 0x20000000u, 0xFFFFFFFFu, 480, HI), "reg-garbage"), "fmt all ones");
    CHECK(!strcmp(fbconv_validate(0, 0x20000000u, 0x80142, 0, HI), "stride-small"), "stride 0");
    CHECK(!strcmp(fbconv_validate(0, 0x20000000u, 0x80147, 480, HI), "bad-format"), "fmt 7");
    CHECK(!strcmp(fbconv_validate(0, 0x20000000u, 0x80142, 8192, HI), "stride-large"), "stride huge");
    CHECK(!strcmp(fbconv_validate(0, 0x20000004u, 0x80142, 480, HI), "addr-align"), "pa misaligned");
    /* stride*rows must fit: last 100 KB of FCRAM cannot hold 192 KB */
    CHECK(!strcmp(fbconv_validate(0, HI - 100000u, 0x80142, 480, HI), "addr-range"), "over-reads FCRAM end");
    CHECK(!strcmp(fbconv_validate(0, 0x2FFE0000u, 0x80120, 4096, HI), "addr-range"), "wide stride over-read");
    /* 128 MB bound (old model): the extended FCRAM is out of range */
    CHECK(!strcmp(fbconv_validate(0, 0x28000000u, 0x80142, 480, 0x28000000u), "addr-range"), "beyond 128 MB");
    /* gaps between regions */
    CHECK(!strcmp(fbconv_validate(0, 0x1F000000u, 0x80142, 480, HI), "addr-range"), "QTM/IO gap");
    CHECK(!strcmp(fbconv_validate(0, 0x10400000u, 0x80142, 480, HI), "addr-range"), "IO registers");
    CHECK(!strcmp(fbconv_validate(0, 0x185F0000u, 0x80142, 480, HI), "addr-range"), "crosses VRAM end");
    uint32_t vbytes = fbconv_frame_bytes(2, 480, 400);
    CHECK(fbconv_validate(0, FBCONV_VRAM_HI - ((vbytes + 7u) & ~7u), 0x80142, 480, HI) == NULL, "fits VRAM end");
    CHECK(fbconv_region(0xFFFFF000u, 0x2000u, HI) == 0, "wrapping range rejected");
    CHECK(fbconv_region(0x20000000u, 0, HI) == 0, "zero bytes rejected");
    CHECK(fbconv_region(0x20000000u, 16, 0) == 0, "no FCRAM bound -> FCRAM rejected");
    CHECK(fbconv_region(0x18000000u, 16, 0) == FBCONV_REGION_VRAM, "VRAM ok without FCRAM bound");
}

static void test_burst_identity(void) {
    static uint8_t a[400 * 32 * 3], b[400 * 32 * 3];
    int bad = 0;
    for (int fmt = 0; fmt <= 4; fmt++) {
        for (int i = 0; i < (int)sizeof(fbmem); i++) fbmem[i] = rnd8();
        struct FbDesc d = { fbmem, (uint32_t)fmt, 240u * (uint32_t)bpp_spec(fmt), 400 };
        for (int half = 0; half <= 1; half++)
            for (int y0 = 0; y0 < (half ? 120 : 240); y0 += 32) {
                int lines = (half ? 120 : 240) - y0 < 32 ? (half ? 120 : 240) - y0 : 32;
                int w = half ? 200 : 400;
                fbconv_set_burst(0);
                int r1 = fbconv_slice(&d, w, half, y0, lines, a);
                fbconv_set_burst(1);
                int r2 = fbconv_slice(&d, w, half, y0, lines, b);
                if (r1 || r2 || memcmp(a, b, (size_t)w * lines * 3)) bad++;
            }
    }
    fbconv_set_burst(0);
    CHECK(bad == 0, "fb_burst output byte-identical (%d mismatches)", bad);
}

static void test_round1_guards(void) {
    capture_set_logger(tlog);
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = FBM_BIT31;
    fill565(fbA, 400, 0xF800);
    fill565(fbB, 400, 0x07E0);
    fill565(fbBot, 320, 0xFFFF);
    g_fake.latch[0] = latch_for(fbA, 400, 0x20000000);
    g_fake.latch[1] = latch_for(fbBot, 320, 0x20119400);
    fake_now = 1000;
    capture_set_clock(fake_clock);
    capture_set_gpu_guard(1);
    nlogs = 0;
    capture_configure(CAPTURE_SOURCE_FB, FBM_BIT31, 0, FBSEL_OWN);
    capture_init();
    CHECK(g_fake.gpu_guard == 1, "gpu guard passed to fbsrc before init");
    capture_slice_scaled(0, 0, 0, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 255, 0, 0), "live before the transition");
    for (int s = 1; s < 8; s++) capture_slice_scaled(0, s, 0, 0, outbuf);
    CHECK(g_fake.reval_calls == 7, "every later slice revalidates (%d)", g_fake.reval_calls);

    /* backoff: a failed latch stops ALL register access for 250 ms,
     * doubling while it keeps failing */
    g_fake.fail[0] = "addr-range";
    int lc = g_fake.latch_calls[0];
    capture_slice_scaled(0, 0, 1, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc + 1, "first failure latches once");
    fake_now += 100; capture_slice_scaled(0, 0, 2, 0, outbuf);
    fake_now += 149; capture_slice_scaled(0, 0, 3, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc + 1, "no register reads during backoff");
    fake_now += 1; capture_slice_scaled(0, 0, 4, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc + 2, "retries after 250 ms");
    fake_now += 499; capture_slice_scaled(0, 0, 5, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc + 2, "second backoff is 500 ms");
    g_fake.fail[0] = NULL;
    fake_now += 1; capture_slice_scaled(0, 0, 6, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 255, 0, 0), "recovers after backoff");
    uint32_t skipped = 0, mid = 0;
    capture_guard_counters(&skipped, &mid);
    CHECK(skipped == 3, "skipped frames counted (%u)", skipped);
    for (int i = 0; i < 20; i++) {               /* backoff caps at 2 s */
        g_fake.fail[0] = "reg-unstable";
        fake_now += 5000; capture_slice_scaled(0, 0, 7, 0, outbuf);
    }
    g_fake.fail[0] = NULL;
    lc = g_fake.latch_calls[0];
    fake_now += 1999; capture_slice_scaled(0, 0, 8, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc, "max backoff holds to 2 s");
    fake_now += 1; capture_slice_scaled(0, 0, 9, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 255, 0, 0), "and not longer");

    /* settle: an app exit changes fmt/stride -> 300 ms of pattern, no
     * pixel read, a change line in the log */
    nlogs = 0;
    g_fake.latch[0] = latch_for(fbB, 400, 0x18000000);
    g_fake.latch[0].fmt_reg = 0x80121; g_fake.latch[0].d.fmt = FB_FMT_BGR8;
    g_fake.latch[0].d.stride = 720;
    capture_slice_scaled(0, 0, 10, 0, outbuf);
    synth_slice_scaled(0, 0, 10, 0, pat);
    CHECK(!memcmp(outbuf, pat, 400 * 32 * 3), "geometry change -> pattern frame");
    CHECK(log_count("CAPTURE change screen=top kind=geometry pa=0x18000000 fmt=0x80121") == 1, "change line logged");
    lc = g_fake.latch_calls[0];
    fake_now += 299; capture_slice_scaled(0, 0, 11, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc, "nothing read while settling");
    g_fake.latch[0] = latch_for(fbB, 400, 0x18000000);     /* settles as rgb565 */
    fake_now += 1; capture_slice_scaled(0, 0, 12, 0, outbuf);
    CHECK(log_count("kind=geometry") == 1, "second change inside 1 s rate-limited");
    fake_now += 300; capture_slice_scaled(0, 0, 13, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0), "reads again once geometry is stable");
    fake_now += 1000;
    g_fake.latch[0].d.stride = 512;
    capture_slice_scaled(0, 0, 14, 0, outbuf);
    CHECK(log_count("kind=geometry") == 2 && log_count("suppressed=1") == 1, "next change after 1 s carries the suppressed count");
    g_fake.latch[0].d.stride = 480;
    fake_now += 10000; capture_slice_scaled(0, 0, 15, 0, outbuf);   /* back to stride 480: settle */
    fake_now += 10000; capture_slice_scaled(0, 0, 16, 0, outbuf);
    for (int s = 1; s < 8; s++) capture_slice_scaled(0, s, 16, 0, outbuf);

    /* revalidate: format changes mid-frame -> rest of the frame is the
     * pattern and the screen settles */
    capture_slice_scaled(0, 0, 17, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0), "live frame start");
    g_fake.reval_fail = "fmt-changed";
    capture_slice_scaled(0, 1, 17, 0, outbuf);
    synth_slice_scaled(0, 1, 17, 0, pat);
    CHECK(!memcmp(outbuf, pat, 400 * 32 * 3), "mid-frame change -> pattern slice");
    int rc = g_fake.reval_calls;
    capture_slice_scaled(0, 2, 17, 0, outbuf);
    CHECK(g_fake.reval_calls == rc, "abandoned frame reads nothing more");
    capture_guard_counters(&skipped, &mid);
    CHECK(mid == 1, "mid-frame abort counted (%u)", mid);
    g_fake.reval_fail = NULL;
    lc = g_fake.latch_calls[0];
    fake_now += 100; capture_slice_scaled(0, 0, 18, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == lc, "settle after a mid-frame abort");
    fake_now += 200; capture_slice_scaled(0, 0, 19, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0), "live again after it");

    /* round 4: flip bits that do not change the layout (3D enable,
     * display-mode bits 8-9) and double-buffer pa flips: no settle, no
     * change line, still reading */
    nlogs = 0;
    fake_now += 1000;
    g_fake.latch[0].fmt_reg |= 0x300;
    capture_slice_scaled(0, 0, 20, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0), "display-mode bit flip: still reading");
    CHECK(log_count("kind=geometry") == 0, "display-mode bit flip: no geometry change");
    g_fake.latch[0].pa = 0x18400000;
    capture_slice_scaled(0, 0, 21, 0, outbuf);
    CHECK(all_px(outbuf, 400, 32, 0, 255, 0) && log_count("kind=geometry") == 0, "double-buffer flip: no geometry change");

    /* transition_quiet_ms: a real layout change on the top also holds
     * the bottom (no reads at all) for the quiet time; off by default */
    capture_set_quiet_ms(1500);
    g_fake.latch[0].d.stride = 512;
    fake_now += 1000;
    capture_slice_scaled(0, 0, 22, 0, outbuf);         /* top changes -> settle + quiet */
    int lc1 = g_fake.latch_calls[1];
    fake_now += 400; capture_slice_scaled(1, 0, 22, 0, outbuf);
    CHECK(g_fake.latch_calls[1] == lc1, "bottom held while the top transitions (quiet)");
    CHECK(capture_all_holding() == 1, "both screens holding -> capture thread starts no frames");
    fake_now += 1200; capture_slice_scaled(1, 0, 23, 0, outbuf);
    CHECK(g_fake.latch_calls[1] > lc1, "bottom reads again after the quiet time");
    CHECK(capture_all_holding() == 0, "hold over -> frames start again");
    capture_set_quiet_ms(0);

    capture_set_clock(NULL);
    capture_set_gpu_guard(0);
    capture_configure(CAPTURE_SOURCE_PATTERN, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    capture_set_logger(NULL);
}


/* ---- round 7: launch hold-off at the capture layer ---- */
static void test_launch_quiet_capture(void) {
    capture_set_logger(tlog);
    memset(&g_fake, 0, sizeof(g_fake));
    g_fake.init_ret = FBM_BIT31;
    fill565(fbA, 400, 0xF800);
    fill565(fbBot, 320, 0xFFFF);
    g_fake.latch[0] = latch_for(fbA, 400, 0x20000000);
    g_fake.latch[1] = latch_for(fbBot, 320, 0x20119400);
    fake_now = 5000;
    capture_set_clock(fake_clock);
    nlogs = 0;
    capture_configure(CAPTURE_SOURCE_FB, FBM_BIT31, 0, FBSEL_OWN);
    capture_init();
    capture_slice_scaled(0, 0, 0, 0, outbuf);
    capture_slice_scaled(1, 0, 0, 0, outbuf);
    CHECK(all_px(outbuf, 320, 32, 255, 255, 255), "bottom live before the launch");
    int l0 = g_fake.latch_calls[0], l1 = g_fake.latch_calls[1];
    capture_launch_quiet(8000);
    CHECK(capture_all_holding() == 1, "launch hold: both screens holding, capture thread starts no frames");
    for (int i = 0; i < 20; i++) {
        fake_now += 300;
        capture_slice_scaled(0, 0, 1, 0, outbuf);
        capture_slice_scaled(1, 0, 1, 0, outbuf);
    }
    CHECK(g_fake.latch_calls[0] == l0 && g_fake.latch_calls[1] == l1,
          "no register or pixel access for the whole launch window (%d/%d extra latches)",
          g_fake.latch_calls[0] - l0, g_fake.latch_calls[1] - l1);
    /* the game's layout is different (new stride) -- it must be learned silently */
    g_fake.latch[0].d.stride = 512;
    g_fake.latch[1].d.stride = 512;
    fake_now += 3000;                   /* 9000 ms since the launch: window over */
    CHECK(capture_all_holding() == 0, "hold over after launch_quiet_ms");
    nlogs = 0;
    capture_slice_scaled(0, 0, 2, 0, outbuf);
    capture_slice_scaled(1, 0, 2, 0, outbuf);
    CHECK(g_fake.latch_calls[0] == l0 + 1 && g_fake.latch_calls[1] == l1 + 1, "reads resume after the window");
    CHECK(log_count("kind=geometry") == 0, "new layout after a launch is learned, not a transition");
    CHECK(capture_all_holding() == 0, "no second settle/quiet after the window");
    capture_set_clock(NULL);
    capture_configure(CAPTURE_SOURCE_PATTERN, FBM_AUTO, 0, FBSEL_OWN);
    capture_init();
    capture_set_logger(NULL);
}

void test_fb(int *checks, int *fails) {
    pchecks = checks; pfails = fails;
    test_fbconv();
    test_capture_dispatch();
    test_capture_pass3();
    test_fb_jpeg_chain();
    test_validate();
    test_burst_identity();
    fbconv_set_motion(1);
    fbconv_set_burst(1);
    for (int fmt = 0; fmt < 5; fmt++) {
        for (int rows = 320; rows <= 800; rows = rows == 320 ? 400 : rows * 2) {
            struct FbDesc d = make_fb(fmt, rows, 240 * bpp_spec(fmt) + 4);
            int w = rows == 320 ? 160 : 200;
            int ok = 1;
            for (int y = 0; y < 120; y += 32) {
                int lines = y == 96 ? 24 : 32;
                ok &= fbconv_slice(&d, w, 1, y, lines, outbuf) == 0;
                for (int j = 0; j < lines; j++)
                    for (int x = 0; x < w; x++)
                        for (int c = 0; c < 3; c++) {
                            int sx = x * (rows / w), sy = 2 * (y + j);
                            ok &= outbuf[3 * (j * w + x) + c] ==
                                  (img[sx][sy][c] + img[sx][sy + 1][c]) / 2;
                        }
            }
            CHECK(ok, "motion sampling fmt=%d rows=%d", fmt, rows);
        }
    }
    fbconv_set_burst(0);
    fbconv_set_motion(0);
    test_round1_guards();
    test_launch_quiet_capture();
}
