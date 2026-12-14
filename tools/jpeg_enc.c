/* jpeg_enc.c -- persistent JPEG-encode helper for console_simulator2.py.
 *
 * Build tooling only (the simulator itself is Python stdlib). This
 * helper is the fidelity core of simulator v2: it encodes through the
 * EXACT code path the console sysmodule will use --
 * jpeg_slice_encoder.c (our sliced wrapper, copied verbatim from
 * lanes/encoder-hosttest/encoder/) on top of libjpeg-turbo 3.1.3
 * built scalar (WITH_SIMD=OFF), the same pinned version devkitPro
 * portlibs ships for 3DS. Frames are fed to the wrapper in 32-line
 * slices, exactly as PROTOCOL.md SS3.1/SS4 prescribe, into a fixed
 * 163,840-byte staging buffer (PROTOCOL.md SS3.3 MAX_PAYLOAD);
 * overflow is reported as a dropped frame, never a grown buffer.
 *
 * Wire protocol with the parent simulator (pipes, little-endian):
 *   request : u32 width, u32 height, u32 quality, then width*height*3
 *             bytes of RGB888 (top row first)
 *   response: u32 jpeg_len, then jpeg_len bytes of baseline JPEG.
 *             jpeg_len == 0 means encode failed / staging overflow
 *             (the frame is dropped by the caller, per SS3.4).
 * The loop runs until stdin reaches EOF.
 */
#include "jpeg_slice_encoder.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_PAYLOAD 163840u
#define MAX_PIXELS (400u * 240u)

static int read_exact(FILE *f, uint8_t *buf, size_t n) {
    return fread(buf, 1, n, f) == n;
}
static int write_exact(FILE *f, const uint8_t *buf, size_t n) {
    return fwrite(buf, 1, n, f) == n;
}
static uint32_t le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static void put_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}

int main(void) {
    static uint8_t rgb[MAX_PIXELS * 3];
    static uint8_t out[MAX_PAYLOAD];
    uint8_t hdr[12];
    for (;;) {
        if (!read_exact(stdin, hdr, sizeof(hdr))) return 0; /* EOF: done */
        uint32_t w = le32(hdr), h = le32(hdr + 4), q = le32(hdr + 8);
        uint32_t npix = w * h;
        if (w == 0 || h == 0 || npix > MAX_PIXELS || q < 1 || q > 100) {
            fprintf(stderr, "jpeg_enc: bad request w=%u h=%u q=%u\n", w, h, q);
            return 2;
        }
        if (!read_exact(stdin, rgb, (size_t)npix * 3)) return 2;

        uint32_t out_len = 0;
        JsliceEnc *enc = jslice_open((int)w, (int)h, (int)q, out, MAX_PAYLOAD);
        if (enc) {
            int rc = JSLICE_OK;
            for (uint32_t y = 0; y < h && rc == JSLICE_OK; y += JSLICE_LINES) {
                uint32_t n = h - y < JSLICE_LINES ? h - y : JSLICE_LINES;
                rc = jslice_feed(enc, rgb + (size_t)y * w * 3, (int)n);
            }
            size_t len = 0;
            if (rc == JSLICE_OK && jslice_finish(enc, &len) == JSLICE_OK)
                out_len = (uint32_t)len;
            jslice_close(enc);
        }
        uint8_t rhdr[4];
        put_le32(rhdr, out_len);
        if (!write_exact(stdout, rhdr, 4)) return 2;
        if (out_len && !write_exact(stdout, out, out_len)) return 2;
        fflush(stdout);
    }
}
