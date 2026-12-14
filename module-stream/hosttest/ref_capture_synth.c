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

struct rgb { uint8_t r, g, b; };

static struct rgb top_pixel(int x, int y, uint32_t seq) {
    static const uint8_t bars[8][3] = {
        {255,255,255},{255,255,0},{0,255,255},{0,255,0},
        {255,0,255},{255,0,0},{0,0,255},{0,0,0}};
    struct rgb c = {0, 0, 0};
    if (y < 160) { const uint8_t *b = bars[x / 50]; c.r = b[0]; c.g = b[1]; c.b = b[2]; }
    int sx = (int)(seq % 400);
    if (x >= sx && x < sx + 6) { c.r = 255; c.g = 255; c.b = 255; }
    int bx = (int)((seq * 3) % 340);
    int by = (int)(100 + 60 * ((seq / 60) % 2 ? 1 : -1) * ((seq % 60) / 60.0f));
    if (by < 165) by = 165;
    if (by > 195) by = 195;
    if (x >= bx && x < bx + 40 && y >= by && y < by + 40) { c.r = 255; c.g = 128; c.b = 0; }
    if (y >= 215 && y < 231) {
        for (int i = 0; i < 16; i++) {
            int cx = 10 + i * 22;
            if (x >= cx && x < cx + 16) {
                int bit = (int)((seq >> i) & 1);
                c.r = bit ? 0 : 60; c.g = bit ? 255 : 60; c.b = bit ? 0 : 60;
            }
        }
    }
    return c;
}

static struct rgb bottom_pixel(int x, int y, uint32_t seq) {
    static const uint8_t stripes[6][3] = {
        {128,0,255},{255,0,128},{0,128,255},
        {0,255,128},{128,255,0},{255,64,0}};
    const uint8_t *s = stripes[y / 40];
    struct rgb c = {s[0], s[1], s[2]};
    int sy = (int)(seq % 240);
    if (y >= sy && y < sy + 6) { c.r = 255; c.g = 255; c.b = 255; }
    int bx = (int)((seq * 5) % 260), by = (int)((seq * 2) % 160);
    if (x >= bx && x < bx + 40 && y >= by && y < by + 40) { c.r = 0; c.g = 200; c.b = 255; }
    if (x < 4 || x >= 316 || y < 4 || y >= 236) { c.r = 255; c.g = 255; c.b = 0; }
    if (y >= 218 && y < 232) {
        for (int i = 0; i < 16; i++) {
            int cx = 8 + i * 19;
            if (x >= cx && x < cx + 14) {
                int bit = (int)((seq >> i) & 1);
                c.r = bit ? 255 : 20; c.g = bit ? 0 : 20; c.b = bit ? 200 : 80;
            }
        }
    }
    return c;
}

void capture_slice(int screen, int slice, uint32_t seq, uint8_t *out) {
    int w = capture_width(screen);
    int lines = capture_slice_lines(slice);
    int y0 = slice * 32;
    for (int y = 0; y < lines; y++) {
        uint8_t *row = out + (size_t)y * (size_t)w * 3;
        for (int x = 0; x < w; x++) {
            struct rgb c = (screen == CAPTURE_SCREEN_BOTTOM)
                               ? bottom_pixel(x, y0 + y, seq)
                               : top_pixel(x, y0 + y, seq);
            row[x * 3 + 0] = c.r; row[x * 3 + 1] = c.g; row[x * 3 + 2] = c.b;
        }
    }
}

/* Half-res slice (amendment SS2 fused convert+downsample, factor 2):
 * each output pixel is the box mean of its 2x2 source pixels, taken
 * over RGB888 values with truncating division (acc / 4 per channel)
 * -- the exact computation of lanes/s3-encopt/src/fused_arm.c and
 * lanes/s3-encopt565/src/fused565_arm.c, and therefore byte-identical
 * to rendering the full-res frame and downsampling it separately
 * (the host tests prove this on this very code). No scratch buffer:
 * source pixels are evaluated directly, so the amendment's SS5
 * "no allocation changes" rule holds trivially. */
void capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                          uint8_t *out) {
    if (!half) { capture_slice(screen, slice, seq, out); return; }
    int ow = capture_frame_width(screen, 1);
    int lines = capture_slice_lines_h(slice, 1);
    int y0 = 0;
    for (int i = 0; i < slice; i++) y0 += capture_slice_lines_h(i, 1);
    for (int y = 0; y < lines; y++) {
        int sy = 2 * (y0 + y);
        uint8_t *row = out + (size_t)y * (size_t)ow * 3;
        for (int x = 0; x < ow; x++) {
            int sx = 2 * x;
            unsigned acc[3] = {0, 0, 0};
            for (int dy = 0; dy < 2; dy++) {
                for (int dx = 0; dx < 2; dx++) {
                    struct rgb c = (screen == CAPTURE_SCREEN_BOTTOM)
                        ? bottom_pixel(sx + dx, sy + dy, seq)
                        : top_pixel(sx + dx, sy + dy, seq);
                    acc[0] += c.r; acc[1] += c.g; acc[2] += c.b;
                }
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
