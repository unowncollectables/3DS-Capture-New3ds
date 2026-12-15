/* capture.h -- the capture-layer interface.
 *
 * EVERYTHING behind this interface is replaceable: the streaming
 * module (config, governor, encoder, network, discovery) only ever
 * talks to capture through these calls. capture.c dispatches to the
 * synthetic test pattern (capture_synth.c, the default) or, with
 * config capture_source=fb, to the real framebuffers (fbsrc_3ds.c +
 * fbconv.c), falling back to the pattern per frame on any failure.
 * See docs/CAPTURE.md.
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

/* ---- source selection (review pass 2) ----
 * capture_source=pattern (default) | fb. Call capture_configure()
 * before capture_init(). method is an FbMethod (fbsrc.h), select an
 * FbSelect. capture_init() always returns 0: an fb source that is
 * unavailable falls back to the pattern (and says so in the log). */
#define CAPTURE_SOURCE_PATTERN 0
#define CAPTURE_SOURCE_FB      1
typedef void (*capture_log_fn)(const char *fmt, ...);
void capture_set_logger(capture_log_fn fn);
void capture_configure(int source, int method, int eye_right, int select);
int capture_init(void);
int capture_source_configured(void);
int capture_fb_ready(void);              /* fb source has a method */
const char *capture_fb_method(void);     /* "bit31"/"vram"/"gsp"/"none" */
void capture_counters(uint32_t *fb_frames, uint32_t *pattern_frames);
/* Geometry of the screen's current fb frame; -1 if it is a pattern frame. */
int capture_latch_info(int screen, uint32_t *pa, uint32_t *fmt_reg, uint32_t *stride);
/* Review pass 3 options (both default off; call before frames flow):
 *   cache_flush  fb_cache=flush: fbsrc_cache_flush() over each latched
 *                frame before it is read (disables itself on refusal)
 *   snapshot     fb_snapshot=on: for HALF-RES frames, convert the
 *                whole frame at slice 0 in one burst into a buffer
 *                (malloc'd on first use, 72,000 B) and serve the slices
 *                from it, so the game flipping buffers while slices are
 *                encoded cannot tear the picture: the window for a tear
 *                shrinks from the frame's encode time to the burst.
 *                Full-res frames (288,000 B) would not fit the module's
 *                1.5 MB memory ceiling, so they are read as before (logged
 *                once). No memory: logs and stays off. */
void capture_set_options(int cache_flush, int snapshot);
/* Frames whose displayed buffer changed between the latch and the end
 * of the read (a likely tear), for the STATS line. */
uint32_t capture_flips_mid(void);
void capture_shutdown(void);             /* closes any fb session */

/* ---- hardware round 1 hardening (a freeze leaving the HB Launcher) ----
 * capture_set_clock(ms_fn): a millisecond clock. With a clock set
 * (the console always sets one):
 *  - a failed latch starts a BACKOFF for that screen: no register or
 *    pixel access for 250 ms, doubling per consecutive failure up to
 *    2 s; those frames are the pattern (counted as fb_skipped);
 *  - a format/stride change (an app exiting, HOME Menu taking over,
 *    a 2D/3D switch) starts a 300 ms SETTLE: the new geometry must
 *    still be there after it before a pixel is read;
 *  - before every slice after the first, fbsrc_revalidate() re-reads
 *    the format/stride registers; a change abandons the rest of the
 *    frame (pattern slices) and starts a settle (fb_mid_aborts).
 *  - "3DSCAP CAPTURE change ..." lines report every pa/fmt/stride
 *    change, at most one per screen per second (with a suppressed
 *    count).
 * Without a clock (the host tests' default) backoff/settle are off and
 * behaviour is exactly the pre-round-1 code; revalidation still runs. */
typedef uint32_t (*capture_clock_fn)(void);
void capture_set_clock(capture_clock_fn fn);
void capture_set_gpu_guard(int on);      /* fb_gpu_guard=on, default off */
/* transition_quiet_ms (default 0 = off): when either screen changes
 * layout (an app starting or exiting), hold BOTH screens for this long
 * -- no register or pixel reads at all -- instead of only the screen
 * that changed. Needs the clock. */
void capture_set_quiet_ms(uint32_t ms);
/* The part of a framebuffer format register that changes the memory
 * layout: pixel format (bits 0-2) and the row count class. Other bits
 * (3D enable on a left-eye read, display-mode bits 8-9) do not move a
 * pixel, so toggling them is not a geometry change. */
uint32_t capture_layout_key(int screen, uint32_t fmt_reg);
/* 1 while real capture is on and every screen is in a backoff/settle/
 * quiet hold: the capture thread then starts no frames at all (no
 * pattern encoding either), so the module is nearly idle while an app
 * starts or exits. */
int capture_all_holding(void);
void capture_guard_counters(uint32_t *skipped, uint32_t *mid_aborts);
/* Launch hold-off (round 7): hold BOTH screens for ms (no register or
 * pixel access, like a transition_quiet hold) and forget the learned
 * geometry, so the first frame after the window is a fresh start and
 * not a "layout change" that would start another settle + quiet. */
void capture_launch_quiet(uint32_t ms);
#define CAPTURE_SETTLE_MS       300u
#define CAPTURE_BACKOFF_MIN_MS  250u
#define CAPTURE_BACKOFF_MAX_MS  2000u

/* The synthetic pattern itself (capture_synth.c). */
void synth_slice(int screen, int slice, uint32_t seq, uint8_t *rgb888_out);
void synth_slice_scaled(int screen, int slice, uint32_t seq, int half,
                        uint8_t *rgb888_out);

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
/* Caller supplies a full 400 x 32 RGB slice before workers start. */
uint64_t capture_checksum_into(int screen, uint8_t *buf);

#endif
