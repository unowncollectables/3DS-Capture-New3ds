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

    /* 5. geometry change re-logs LIVE */
    g_fake.latch[0].fmt_reg = FB_REG_FMT_3D | FB_FMT_RGB565;
    capture_slice_scaled(0, 0, 12, 0, outbuf);
    CHECK(log_count("screen=top state=LIVE") == 3, "format change re-logged");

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

void test_fb(int *checks, int *fails) {
    pchecks = checks; pfails = fails;
    test_fbconv();
    test_capture_dispatch();
    test_capture_pass3();
    test_fb_jpeg_chain();
}
