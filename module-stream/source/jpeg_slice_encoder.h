/* jpeg_slice_encoder.h -- sliced baseline-JPEG encoder wrapper.
 *
 * Our own thin wrapper around libjpeg-turbo's libjpeg API (see
 * BUILD-NOTES.md for the pick, licence, and console build recipe).
 * It exists to give the 3DS capture sysmodule exactly the shape
 * DESIGN.md SS3.3/SS4.1 requires:
 *
 *   - input is fed in horizontal strips (design slice = 32 lines), so
 *     no full-frame encode buffer is ever needed;
 *   - output goes into ONE caller-owned, fixed-size staging buffer
 *     via a custom destination manager -- if a frame would overflow
 *     it, encoding aborts cleanly (frame dropped) instead of growing
 *     memory. No malloc growth, ever, on the output side;
 *   - all libjpeg errors are caught with setjmp and reported as a
 *     return code. This code never exit()s and never longjmps past
 *     the caller.
 *
 * Input format: RGB888, width*3 bytes per row, top row first.
 * (De-rotation / BGR8-or-RGB565 conversion of the 3DS framebuffer is
 * the capture lane's job and happens before a strip reaches here.)
 *
 * Memory: see BUILD-NOTES.md "Memory footprint". In short: libjpeg's
 * own working set for 400x240 is a few tens of KB of pooled malloc,
 * plus the caller's strip buffer (400*32*3 = 38,400 B for RGB888;
 * 25,600 B if a future variant accepts RGB565 slices directly) and
 * the caller's output staging buffer.
 */
#ifndef JPEG_SLICE_ENCODER_H
#define JPEG_SLICE_ENCODER_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define JSLICE_LINES 32          /* DESIGN.md SS3.3 design slice height */
#define JSLICE_OK        0
#define JSLICE_ERR_ARG  -1
#define JSLICE_ERR_LIB  -2       /* libjpeg raised an error */
#define JSLICE_ERR_FULL -3       /* output staging buffer overflowed: drop frame */

typedef struct JsliceEnc JsliceEnc;

/* Create an encoder for a width x height RGB888 frame at the given
 * JPEG quality (1..100, libjpeg scale). out_buf/out_cap is the fixed
 * staging buffer the JPEG bytes are written into; choose out_cap for
 * the worst case you are willing to stage (host test measures real
 * sizes; 128 KiB covers every 400x240 q<=90 frame measured there
 * with >3x headroom). Returns NULL on bad args / OOM. */
JsliceEnc *jslice_open(int width, int height, int quality,
                       uint8_t *out_buf, size_t out_cap);

/* Extended open: subsample444 != 0 selects 4:4:4 (no chroma
 * subsampling) instead of libjpeg's default 4:2:0. Screen content
 * (sharp saturated edges, text) suffers visibly under 4:2:0; the
 * host test quantifies the size/quality trade so Phase 2 can pick
 * from measurements, not vibes. */
JsliceEnc *jslice_open_ex(int width, int height, int quality,
                          uint8_t *out_buf, size_t out_cap,
                          int subsample444);

/* Options open (hardware round 1): fast != 0 selects libjpeg's
 * JDCT_IFAST forward DCT (config jpeg_fast=on, default off): cheaper
 * on a CPU without SIMD, slightly less accurate at high quality. The
 * setting survives jslice_reset(). */
JsliceEnc *jslice_open_opts(int width, int height, int quality,
                            uint8_t *out_buf, size_t out_cap,
                            int subsample444, int fast);

/* Feed the next strip: rows points to n_lines * width * 3 bytes of
 * RGB888 (n_lines == JSLICE_LINES except for the final strip).
 * Returns JSLICE_OK / JSLICE_ERR_*. */
int jslice_feed(JsliceEnc *enc, const uint8_t *rows, int n_lines);

/* Finish the frame. On JSLICE_OK, *out_len is the JPEG size in bytes
 * in the staging buffer passed to jslice_open(). */
int jslice_finish(JsliceEnc *enc, size_t *out_len);

/* Reuse an open encoder for the next frame of the SAME dimensions
 * (optional fast path, config encoder_reuse=on): aborts whatever state
 * the previous frame left, points the destination at out_buf, and sets
 * the quality. The next jslice_feed starts a new image. Output bytes
 * are identical to a fresh jslice_open (hosttest proves it). On a
 * non-OK return, close the encoder and open a new one. */
int jslice_reset(JsliceEnc *enc, int quality,
                 uint8_t *out_buf, size_t out_cap);

/* Free the encoder (does not free the caller's staging buffer). */
void jslice_close(JsliceEnc *enc);

#ifdef __cplusplus
}
#endif
#endif /* JPEG_SLICE_ENCODER_H */
