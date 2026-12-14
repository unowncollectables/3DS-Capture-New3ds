/* capture_synth.c -- SYNTHETIC capture implementation (the stub).
 *
 * Generates, in-module, the test patterns of the spike trees:
 *  - top:    spike/source/main.c + spike2-bottom draw_top() --
 *            8 vertical colour bars (rows 0..159), a sweeping vertical
 *            white bar, a bouncing orange box, and a 16-bit binary
 *            frame counter along the bottom in green.
 *  - bottom: spike2-bottom draw_bottom() -- 6 horizontal stripes, a
 *            sweeping horizontal white bar, a bouncing cyan box, a
 *            yellow border, and its own 16-bit counter in magenta.
 * The spikes drew into rotated BGR8 framebuffers; here the same
 * picture is produced directly as upright RGB888 slices, which is
 * what PROTOCOL.md SS3.1 requires of the capture layer. Draw order
 * (later elements overwrite earlier ones) matches the spikes.
 *
 * Performance (review pass): the original evaluated every element
 * per pixel, including a float division for the box position, so on
 * a 268 MHz Old-3DS core the synthetic source cost a large share of
 * what the governor measures as "encode" time. This version computes
 * the per-frame geometry once and paints each row as clipped spans in
 * the same draw order. Output is byte-identical to the per-pixel
 * original for every (screen, slice, seq, half); module-stream/
 * hosttest compares the two (the original is kept there as the
 * reference).
 */
#include "capture.h"
#include <string.h>

int capture_width(int screen)  { return screen == CAPTURE_SCREEN_BOTTOM ? 320 : 400; }
int capture_height(int screen) { (void)screen; return 240; }
int capture_slice_lines(int slice) { return slice == 7 ? 16 : 32; }
int capture_init(void) { return 0; }

int capture_frame_width(int screen, int half) {
    return half ? capture_width(screen) / 2 : capture_width(screen);
}
int capture_frame_height(int screen, int half) {
    return half ? capture_height(screen) / 2 : capture_height(screen);
}
int capture_slice_count(int half) { return half ? CAPTURE_SLICES_HALF : CAPTURE_SLICES; }
int capture_slice_lines_h(int slice, int half) {
    if (!half) return capture_slice_lines(slice);
    return slice == 3 ? 24 : 32;   /* 120 lines: 32, 32, 32, 24 */
}

/* Per-frame geometry, computed once per slice call. */
struct top_geom { int sx, bx, by; uint32_t seq; };
struct bot_geom { int sy, bx, by; uint32_t seq; };

static struct top_geom top_geom_for(uint32_t seq) {
    struct top_geom gm;
    gm.seq = seq;
    gm.sx = (int)(seq % 400);
    gm.bx = (int)((seq * 3) % 340);
    /* Same expression (and float evaluation) as the per-pixel original. */
    int by = (int)(100 + 60 * ((seq / 60) % 2 ? 1 : -1) * ((seq % 60) / 60.0f));
    if (by < 165) by = 165;
    if (by > 195) by = 195;
    gm.by = by;
    return gm;
}
static struct bot_geom bot_geom_for(uint32_t seq) {
    struct bot_geom gm;
    gm.seq = seq;
    gm.sy = (int)(seq % 240);
    gm.bx = (int)((seq * 5) % 260);
    gm.by = (int)((seq * 2) % 160);
    return gm;
}

/* Paint [x0, x1) of an RGB888 row of width w, clipped. */
static void span(uint8_t *row, int w, int x0, int x1,
                 uint8_t r, uint8_t g, uint8_t b) {
    if (x0 < 0) x0 = 0;
    if (x1 > w) x1 = w;
    for (int x = x0; x < x1; x++) {
        row[x * 3 + 0] = r; row[x * 3 + 1] = g; row[x * 3 + 2] = b;
    }
}

static void top_row(uint8_t *row, int y, const struct top_geom *gm) {
    static const uint8_t bars[8][3] = {
        {255,255,255},{255,255,0},{0,255,255},{0,255,0},
        {255,0,255},{255,0,0},{0,0,255},{0,0,0}};
    const int w = 400;
    if (y < 160) {
        for (int i = 0; i < 8; i++)
            span(row, w, i * 50, i * 50 + 50, bars[i][0], bars[i][1], bars[i][2]);
    } else {
        memset(row, 0, (size_t)w * 3);
    }
    span(row, w, gm->sx, gm->sx + 6, 255, 255, 255);
    if (y >= gm->by && y < gm->by + 40)
        span(row, w, gm->bx, gm->bx + 40, 255, 128, 0);
    if (y >= 215 && y < 231) {
        for (int i = 0; i < 16; i++) {
            int bit = (int)((gm->seq >> i) & 1);
            int cx = 10 + i * 22;
            span(row, w, cx, cx + 16, bit ? 0 : 60, bit ? 255 : 60, bit ? 0 : 60);
        }
    }
}

static void bottom_row(uint8_t *row, int y, const struct bot_geom *gm) {
    static const uint8_t stripes[6][3] = {
        {128,0,255},{255,0,128},{0,128,255},
        {0,255,128},{128,255,0},{255,64,0}};
    const int w = 320;
    const uint8_t *s = stripes[y / 40];
    span(row, w, 0, w, s[0], s[1], s[2]);
    if (y >= gm->sy && y < gm->sy + 6) span(row, w, 0, w, 255, 255, 255);
    if (y >= gm->by && y < gm->by + 40)
        span(row, w, gm->bx, gm->bx + 40, 0, 200, 255);
    if (y < 4 || y >= 236) {
        span(row, w, 0, w, 255, 255, 0);
    } else {
        span(row, w, 0, 4, 255, 255, 0);
        span(row, w, 316, w, 255, 255, 0);
    }
    if (y >= 218 && y < 232) {
        for (int i = 0; i < 16; i++) {
            int bit = (int)((gm->seq >> i) & 1);
            int cx = 8 + i * 19;
            span(row, w, cx, cx + 14, bit ? 255 : 20, bit ? 0 : 20, bit ? 200 : 80);
        }
    }
}

static void render_row(int screen, int y, const void *gm, uint8_t *row) {
    if (screen == CAPTURE_SCREEN_BOTTOM)
        bottom_row(row, y, (const struct bot_geom *)gm);
    else
        top_row(row, y, (const struct top_geom *)gm);
}

void capture_slice(int screen, int slice, uint32_t seq, uint8_t *out) {
    struct top_geom tg = top_geom_for(seq);
    struct bot_geom bg = bot_geom_for(seq);
    const void *gm = screen == CAPTURE_SCREEN_BOTTOM ? (const void *)&bg
                                                     : (const void *)&tg;
    int w = capture_width(screen);
    int lines = capture_slice_lines(slice);
    int y0 = slice * 32;
    for (int y = 0; y < lines; y++)
        render_row(screen, y0 + y, gm, out + (size_t)y * (size_t)w * 3);
}

/* Half-res slice (amendment SS2 fused convert+downsample, factor 2):
 * each output pixel is the box mean of its 2x2 source pixels, taken
 * over RGB888 values with truncating division (acc / 4 per channel)
 * -- the exact computation of lanes/s3-encopt/src/fused_arm.c and
 * lanes/s3-encopt565/src/fused565_arm.c, and therefore byte-identical
 * to rendering the full-res frame and downsampling it separately.
 * The two source rows are rendered into a 2.4 KB stack scratch (the
 * encode thread's stack is 16 KB), so the static arena is unchanged. */
void capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                          uint8_t *out) {
    if (!half) { capture_slice(screen, slice, seq, out); return; }
    struct top_geom tg = top_geom_for(seq);
    struct bot_geom bg = bot_geom_for(seq);
    const void *gm = screen == CAPTURE_SCREEN_BOTTOM ? (const void *)&bg
                                                     : (const void *)&tg;
    uint8_t r0[400 * 3], r1[400 * 3];
    int ow = capture_frame_width(screen, 1);
    int lines = capture_slice_lines_h(slice, 1);
    int y0 = 0;
    for (int i = 0; i < slice; i++) y0 += capture_slice_lines_h(i, 1);
    for (int y = 0; y < lines; y++) {
        int sy = 2 * (y0 + y);
        render_row(screen, sy, gm, r0);
        render_row(screen, sy + 1, gm, r1);
        uint8_t *row = out + (size_t)y * (size_t)ow * 3;
        for (int x = 0; x < ow; x++) {
            const uint8_t *a = r0 + x * 6, *b = r1 + x * 6;
            for (int c = 0; c < 3; c++)
                row[x * 3 + c] = (uint8_t)(((unsigned)a[c] + a[c + 3] +
                                            b[c] + b[c + 3]) / 4);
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
