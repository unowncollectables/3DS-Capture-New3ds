/* capture.c -- capture-source dispatch (capture.h).
 *
 * Two sources behind the one interface:
 *   pattern  the synthetic test pattern (capture_synth.c). DEFAULT.
 *   fb       the real displayed framebuffers (fbsrc_*.c + fbconv.c),
 *            enabled only by config capture_source=fb.
 *
 * Safety model for fb: every frame re-latches the screen's live
 * buffer on slice 0 and keeps that latch for the frame's remaining
 * slices (one consistent buffer per frame). If the latch fails --
 * no path at boot, a register value that is out of range, a format
 * or stride we cannot convert -- THAT FRAME is the test pattern
 * instead, and the next frame tries again. So a viewer always gets
 * pictures, and a run where fb never worked is obvious (it shows the
 * pattern) and is explained by the CAPTURE lines in capture.log.
 * State changes are logged; flapping is capped so it cannot flood
 * the log.
 *
 * Portable: the console build links fbsrc_3ds.c, the host test links
 * hosttest/fake_fbsrc.c.
 */
#include "capture.h"
#include "fbconv.h"
#include "fbsrc.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_TRANSITION_LOGS 40
#define SUPPRESSED_SUMMARY_EVERY 1000
#define SNAP_BYTES (200 * 120 * 3)   /* half-res top; see capture.h */

static void nolog(const char *fmt, ...) { (void)fmt; }
static capture_log_fn s_log = nolog;

static int s_source = CAPTURE_SOURCE_PATTERN;   /* configured */
static int s_method = FBM_AUTO;
static int s_eye_right = 0;
static int s_select = FBSEL_OWN;

static int s_fb_ready;                 /* fbsrc_init chose a method */
static int s_fb_method = -1;
static char s_init_info[200];

struct ScreenState {
    int frame_fb;                      /* current frame comes from fb */
    struct FbLatch latch;
    int live;                          /* last logged state: 1 live */
    int logged_once;
    uint32_t last_fmt_reg, last_stride;
    int last_eye_right;
    const char *last_reason;
};
static struct ScreenState s_scr[2];
static uint32_t s_fb_frames, s_pattern_frames, s_transitions;
static uint32_t s_flips_mid;
static int s_opt_flush, s_opt_snapshot;
static uint8_t *s_snap;                /* fb_snapshot frame, lazily */
static int s_snap_valid;               /* s_snap holds this frame */
static int s_snap_full_logged;

static const char *screen_name(int s) { return s ? "bottom" : "top"; }

void capture_set_logger(capture_log_fn fn) { s_log = fn ? fn : nolog; }

void capture_set_options(int cache_flush, int snapshot) {
    s_opt_flush = cache_flush ? 1 : 0;
    s_opt_snapshot = snapshot ? 1 : 0;
}

uint32_t capture_flips_mid(void) { return s_flips_mid; }

void capture_configure(int source, int method, int eye_right, int select) {
    s_source = source == CAPTURE_SOURCE_FB ? CAPTURE_SOURCE_FB : CAPTURE_SOURCE_PATTERN;
    s_method = method;
    s_eye_right = eye_right ? 1 : 0;
    s_select = select;
}

int capture_init(void) {
    memset(s_scr, 0, sizeof(s_scr));
    s_fb_frames = s_pattern_frames = s_transitions = 0;
    s_flips_mid = 0;
    s_snap_valid = 0;
    s_snap_full_logged = 0;
    s_fb_ready = 0;
    s_fb_method = -1;
    s_init_info[0] = 0;
    if (s_source != CAPTURE_SOURCE_FB) return 0;
    s_fb_method = fbsrc_init(s_method, s_select, s_init_info, sizeof(s_init_info));
    s_fb_ready = s_fb_method > 0;
    s_log("3DSCAP CAPTURE init source=fb %s eye=%s cache=%s snapshot=%s",
          s_init_info, s_eye_right ? "right" : "left",
          s_opt_flush ? "flush" : "off", s_opt_snapshot ? "on" : "off");
    if (!s_fb_ready)
        s_log("3DSCAP CAPTURE source=pattern reason=fb-unavailable");
    return 0;   /* falling back to the pattern is not a failure */
}

int capture_source_configured(void) { return s_source; }
int capture_fb_ready(void) { return s_fb_ready; }
const char *capture_fb_method(void) { return fbsrc_method_name(s_fb_method); }

void capture_counters(uint32_t *fb_frames, uint32_t *pattern_frames) {
    *fb_frames = s_fb_frames;
    *pattern_frames = s_pattern_frames;
}

int capture_latch_info(int screen, uint32_t *pa, uint32_t *fmt_reg, uint32_t *stride) {
    if (screen < 0 || screen > 1 || !s_scr[screen].frame_fb) return -1;
    *pa = s_scr[screen].latch.pa;
    *fmt_reg = s_scr[screen].latch.fmt_reg;
    *stride = s_scr[screen].latch.d.stride;
    return 0;
}

static void note_transition(int screen, int live, const char *reason) {
    struct ScreenState *st = &s_scr[screen];
    if (st->logged_once && st->live == live) return;
    st->logged_once = 1;
    st->live = live;
    s_transitions++;
    if (s_transitions > MAX_TRANSITION_LOGS) {
        /* Capped so a flapping source cannot flood the log, but never
         * silent for the rest of a long session: a summary every
         * SUPPRESSED_SUMMARY_EVERY further transitions says it is
         * still happening and what the latest state is. */
        uint32_t sup = s_transitions - MAX_TRANSITION_LOGS;
        if (sup == 1)
            s_log("3DSCAP CAPTURE transitions=%d further=suppressed", MAX_TRANSITION_LOGS);
        else if (sup % SUPPRESSED_SUMMARY_EVERY == 0)
            s_log("3DSCAP CAPTURE suppressed=%lu screen=%s state=%s reason=%s fb_frames=%lu pattern_frames=%lu",
                  (unsigned long)sup, screen_name(screen),
                  live ? "LIVE" : "FALLBACK", live ? "-" : reason,
                  (unsigned long)s_fb_frames, (unsigned long)s_pattern_frames);
        return;
    }
    if (live) {
        const struct FbLatch *l = &st->latch;
        s_log("3DSCAP CAPTURE screen=%s state=LIVE pa=0x%08lX fmt=0x%03lX stride=%lu rows=%d eye=%s",
              screen_name(screen), (unsigned long)l->pa,
              (unsigned long)l->fmt_reg, (unsigned long)l->d.stride,
              l->d.rows, l->eye_right ? "right" : "left");
    } else {
        s_log("3DSCAP CAPTURE screen=%s state=FALLBACK reason=%s fb_frames=%lu",
              screen_name(screen), reason, (unsigned long)s_fb_frames);
    }
}

/* Frame start (slice 0): latch, or fall back for this frame. */
static void begin_frame(int screen) {
    struct ScreenState *st = &s_scr[screen];
    st->frame_fb = 0;
    if (s_source != CAPTURE_SOURCE_FB) { s_pattern_frames++; return; }
    if (!s_fb_ready) { s_pattern_frames++; return; }
    struct FbLatch l;
    const char *why = fbsrc_latch(screen, screen == 0 && s_eye_right, &l);
    if (why) {
        st->last_reason = why;
        note_transition(screen, 0, why);
        s_pattern_frames++;
        return;
    }
    if (s_opt_flush) {
        const char *fw = fbsrc_cache_flush(&l);
        if (fw) {
            /* Reading without the flush is the default behaviour, so
             * this is not a fallback: just say so once and stop. */
            s_opt_flush = 0;
            s_log("3DSCAP CAPTURE cache=off reason=%s", fw);
        }
    }
    st->latch = l;
    st->frame_fb = 1;
    s_fb_frames++;
    int geom_changed = st->live && st->logged_once &&
        (l.fmt_reg != st->last_fmt_reg || l.d.stride != st->last_stride ||
         l.eye_right != st->last_eye_right);
    st->last_fmt_reg = l.fmt_reg;
    st->last_stride = l.d.stride;
    st->last_eye_right = l.eye_right;
    if (geom_changed) st->logged_once = 0;   /* re-log LIVE with new geometry */
    note_transition(screen, 1, NULL);
}

static int first_line(int slice, int half) {
    int y0 = 0;
    for (int i = 0; i < slice; i++) y0 += capture_slice_lines_h(i, half);
    return y0;
}

/* Tear detector: after the frame's pixels were read, is the same
 * buffer still the displayed one? A changed address means the game
 * flipped while we read (a likely tear). Counted, never acted on. */
static void check_flip(int screen) {
    struct FbLatch now;
    if (fbsrc_latch(screen, screen == 0 && s_eye_right, &now) == NULL &&
        now.pa != s_scr[screen].latch.pa)
        s_flips_mid++;
}

/* fb_snapshot=on: convert the whole frame now, in one burst. */
static void take_snapshot(int screen, int half) {
    s_snap_valid = 0;
    int w = capture_frame_width(screen, half);
    if ((size_t)w * (size_t)capture_frame_height(screen, half) * 3 > SNAP_BYTES) {
        if (!s_snap_full_logged) {
            s_snap_full_logged = 1;
            s_log("3DSCAP CAPTURE snapshot=half-only reason=full-res-frame bytes=%d",
                  w * capture_frame_height(screen, half) * 3);
        }
        return;
    }
    if (!s_snap) {
        s_snap = (uint8_t *)malloc(SNAP_BYTES);
        if (!s_snap) {
            s_opt_snapshot = 0;
            s_log("3DSCAP CAPTURE snapshot=off reason=no-memory bytes=%d", SNAP_BYTES);
            return;
        }
    }
    struct ScreenState *st = &s_scr[screen];
    int n = capture_slice_count(half);
    for (int s = 0, y0 = 0; s < n; s++) {
        int lines = capture_slice_lines_h(s, half);
        if (fbconv_slice(&st->latch.d, w, half, y0, lines,
                         s_snap + (size_t)y0 * (size_t)w * 3) != 0)
            return;                    /* slices fall back individually */
        y0 += lines;
    }
    s_snap_valid = 1;
}

void capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                          uint8_t *out) {
    if (screen != CAPTURE_SCREEN_BOTTOM) screen = CAPTURE_SCREEN_TOP;
    struct ScreenState *st = &s_scr[screen];
    if (slice == 0) {
        begin_frame(screen);
        s_snap_valid = 0;
        if (st->frame_fb && s_opt_snapshot) {
            take_snapshot(screen, half);
            if (s_snap_valid) check_flip(screen);
        }
    }
    if (st->frame_fb) {
        int w = capture_frame_width(screen, half);
        int y0 = first_line(slice, half);
        int lines = capture_slice_lines_h(slice, half);
        int last = slice == capture_slice_count(half) - 1;
        if (s_snap_valid) {
            memcpy(out, s_snap + (size_t)y0 * (size_t)w * 3,
                   (size_t)lines * (size_t)w * 3);
            if (last) s_snap_valid = 0;
            return;
        }
        if (fbconv_slice(&st->latch.d, w, half, y0, lines, out) == 0) {
            if (last) check_flip(screen);
            return;
        }
        /* Cannot happen with a latch fbsrc accepted; stay safe anyway. */
        st->frame_fb = 0;
        note_transition(screen, 0, "convert");
    }
    synth_slice_scaled(screen, slice, seq, half, out);
}

void capture_slice(int screen, int slice, uint32_t seq, uint8_t *out) {
    capture_slice_scaled(screen, slice, seq, 0, out);
}

void capture_shutdown(void) {
    s_fb_ready = 0;
    if (s_source == CAPTURE_SOURCE_FB) fbsrc_shutdown();
    free(s_snap);
    s_snap = NULL;
    s_snap_valid = 0;
}

uint64_t capture_checksum(int screen) {
    static uint8_t buf[400 * 32 * 3];
    capture_slice(screen, 0, 0, buf);
    size_t n = (size_t)capture_width(screen) * 32 * 3;
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 1099511628211ULL; }
    return h;
}
