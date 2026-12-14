/* capture.h -- the capture-layer interface.
 *
 * EVERYTHING behind this interface is replaceable: the streaming
 * module (config, governor, encoder, network, discovery) only ever
 * talks to capture through these calls. This build's implementation
 * (capture_synth.c) generates the spike trees' synthetic test pattern
 * in-module; the probe-proven real framebuffer path drops in behind
 * the same interface later without touching any other file.
 *
 * Contract:
 *  - Screens: 0 = top (400x240), 1 = bottom (320x240). Height 240.
 *  - Output is upright RGB888, top line first, width*3 bytes per row
 *    (PROTOCOL.md SS3.1: de-rotation/colour conversion is capture's
 *    job, console-side, before the encoder ever sees a slice).
 *  - A frame is read in 8 slices: slices 0..6 are 32 lines, slice 7
 *    is 16 lines (PROTOCOL.md SS3.1).
 *  - `seq` is the per-screen frame_counter value consumed when this
 *    frame's capture began (PROTOCOL.md SS2.5); the synthetic pattern
 *    draws it as its on-screen counter blocks, exactly like the spikes.
 *
 * Half-res extension (Shift 5, amendment SS1/SS2, behind the
 * ladder_variant switch only -- the amendment is NOT adopted):
 *  - A half-res frame is the full frame downsampled 2x per dimension
 *    before encode: top 200x120, bottom 160x120. It is read in 4
 *    slices of 32, 32, 32, 24 lines (amendment SS5).
 *  - The downsample is the fused convert+downsample of amendment
 *    SS2: per output pixel, the box mean over the 2x2 source pixels'
 *    RGB888 values with truncating integer division (acc / 4) --
 *    byte-identical to plain-convert-then-downsample, exactly the
 *    math of lanes/s3-encopt/src/fused_arm.c (BGR8 route) and
 *    lanes/s3-encopt565/src/fused565_arm.c (RGB565 route, mean over
 *    bit-replication-expanded values). The synthetic source is
 *    already RGB888, so its "expanded" values are the pattern
 *    pixels themselves. The host tests prove the identity.
 *  - capture_slice() below is the full-res entry point, unchanged;
 *    capture_slice_scaled() with half=0 is defined to be identical
 *    to it (same slices, same bytes).
 */
#ifndef CAPTURE_H
#define CAPTURE_H

#include <stdint.h>

#define CAPTURE_SCREEN_TOP    0
#define CAPTURE_SCREEN_BOTTOM 1
#define CAPTURE_SLICES        8
#define CAPTURE_SLICES_HALF   4

int capture_width(int screen);          /* 400 / 320 */
int capture_height(int screen);         /* 240 */
int capture_slice_lines(int slice);     /* 32, or 16 for slice 7 */

/* Scale-aware geometry: half != 0 selects the half-res frame. */
int capture_frame_width(int screen, int half);   /* 400/320 or 200/160 */
int capture_frame_height(int screen, int half);  /* 240 or 120 */
int capture_slice_count(int half);               /* 8 or 4 */
int capture_slice_lines_h(int slice, int half);  /* per-slice lines */

/* Initialise the capture layer. 0 = OK. Any failure is reported to
 * the supervisor, which parks the module inert (ARCHITECTURE SS7);
 * the synthetic implementation cannot fail. */
int capture_init(void);

/* Fill rgb888_out with slice `slice` of the frame identified by
 * `seq` for `screen`. Buffer must hold width*32*3 bytes. */
void capture_slice(int screen, int slice, uint32_t seq, uint8_t *rgb888_out);

/* Fill rgb888_out with slice `slice` of the (possibly half-res)
 * frame identified by `seq`. Buffer must hold
 * capture_frame_width(screen,half)*32*3 bytes. With half=0 this is
 * byte-identical to capture_slice(). */
void capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                          uint8_t *rgb888_out);

/* FNV-1a checksum over slice 0 at seq 0, for the boot self-test log
 * (ARCHITECTURE SS6.2 FB read line). */
uint64_t capture_checksum(int screen);

#endif
