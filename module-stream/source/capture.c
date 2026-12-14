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
    /* round 1 hardening */
    int holding;                       /* backoff/settle in progress */
    uint32_t hold_until;
    uint32_t fail_streak;
    int have_geom;
    uint32_t geom_fmt, geom_stride, geom_pa;
    int change_logged;                 /* at least one change line */
    uint32_t change_next_ms;           /* rate limit */
    uint32_t change_suppressed;
    uint32_t change_lines;
};
static struct ScreenState s_scr[2];
static uint32_t s_fb_frames, s_pattern_frames, s_transitions;
static uint32_t s_flips_mid;
static int s_opt_flush, s_opt_snapshot;
static uint8_t *s_snap;                /* fb_snapshot frame, lazily */
static int s_snap_valid;               /* s_snap holds this frame */
static int s_snap_full_logged;
static capture_clock_fn s_clock;
static int s_gpu_guard;
static uint32_t s_fb_skipped, s_mid_aborts;
static uint32_t s_quiet_ms;
#define CHANGE_LINES_NOCLOCK 200

void capture_set_clock(capture_clock_fn fn) { s_clock = fn; }
void capture_set_quiet_ms(uint32_t ms) { s_quiet_ms = ms; }

int capture_all_holding(void) {
    if (s_source != CAPTURE_SOURCE_FB || !s_fb_ready || !s_clock) return 0;
    uint32_t now = s_clock();
    for (int i = 0; i < 2; i++)
        if (!s_scr[i].holding || (int32_t)(now - s_scr[i].hold_until) >= 0) return 0;
    return 1;
}

uint32_t capture_layout_key(int screen, uint32_t fmt_reg) {
    return (fmt_reg & 7u) | ((uint32_t)fbconv_rows(screen, fmt_reg) << 4);
}

/* A layout change on one screen: with transition_quiet_ms BOTH
 * screens hold for that long (an app start/exit changes both). */
static void quiet_other(int screen) {
    (void)screen;
    if (!s_clock || !s_quiet_ms) return;
    uint32_t until = s_clock() + s_quiet_ms;
    for (int i = 0; i < 2; i++) {
        struct ScreenState *o = &s_scr[i];
        if (!o->holding || (int32_t)(until - o->hold_until) > 0) {
            o->holding = 1;
            o->hold_until = until;
        }
    }
}
void capture_launch_quiet(uint32_t ms) {
    if (!s_clock) return;
    uint32_t until = s_clock() + ms;
    for (int i = 0; i < 2; i++) {
        struct ScreenState *o = &s_scr[i];
        if (!o->holding || (int32_t)(until - o->hold_until) > 0) {
            o->holding = 1;
            o->hold_until = until;
        }
        o->have_geom = 0;
        o->fail_streak = 0;
        o->frame_fb = 0;
    }
}
void capture_set_gpu_guard(int on) { s_gpu_guard = on ? 1 : 0; }
void capture_guard_counters(uint32_t *skipped, uint32_t *mid_aborts) {
    *skipped = s_fb_skipped;
    *mid_aborts = s_mid_aborts;
}

static void start_hold(int screen, uint32_t ms) {
    if (!s_clock) return;
    s_scr[screen].holding = 1;
    s_scr[screen].hold_until = s_clock() + ms;
}

static uint32_t backoff_ms(uint32_t streak) {
    uint32_t ms = CAPTURE_BACKOFF_MIN_MS;
    for (uint32_t i = 1; i < streak && ms < CAPTURE_BACKOFF_MAX_MS; i++) ms *= 2;
    return ms > CAPTURE_BACKOFF_MAX_MS ? CAPTURE_BACKOFF_MAX_MS : ms;
}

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
    s_fb_skipped = s_mid_aborts = 0;
    s_flips_mid = 0;
    s_snap_valid = 0;
    s_snap_full_logged = 0;
    s_fb_ready = 0;
    s_fb_method = -1;
    s_init_info[0] = 0;
    if (s_source != CAPTURE_SOURCE_FB) return 0;
    fbsrc_set_gpu_guard(s_gpu_guard);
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

/* "3DSCAP CAPTURE change" -- every pa/fmt/stride change, rate-limited
 * to one line per screen per second with a suppressed count, so the
 * last thing in capture.log before a freeze says what the screen
 * registers were doing. */
static void log_change(int screen, uint32_t pa, uint32_t fmt, uint32_t stride,
                       const char *kind) {
    struct ScreenState *st = &s_scr[screen];
    if (s_clock) {
        uint32_t now = s_clock();
        if (st->change_logged && (int32_t)(now - st->change_next_ms) < 0) {
            st->change_suppressed++;
            return;
        }
        st->change_next_ms = now + 1000;
    } else if (st->change_lines >= CHANGE_LINES_NOCLOCK) {
        st->change_suppressed++;
        return;
    }
    st->change_logged = 1;
    st->change_lines++;
    s_log("3DSCAP CAPTURE change screen=%s kind=%s pa=0x%08lX fmt=0x%03lX stride=%lu suppressed=%lu",
          screen_name(screen), kind, (unsigned long)pa, (unsigned long)fmt,
          (unsigned long)stride, (unsigned long)st->change_suppressed);
    st->change_suppressed = 0;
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
    if (st->holding && s_clock) {
        /* Backoff/settle: no register or pixel access at all. */
        if ((int32_t)(s_clock() - st->hold_until) < 0) {
            s_fb_skipped++;
            s_pattern_frames++;
            return;
        }
        st->holding = 0;
    }
    struct FbLatch l;
    const char *why = fbsrc_latch(screen, screen == 0 && s_eye_right, &l);
    if (why) {
        st->last_reason = why;
        st->fail_streak++;
        start_hold(screen, backoff_ms(st->fail_streak));
        note_transition(screen, 0, why);
        s_pattern_frames++;
        return;
    }
    st->fail_streak = 0;
    if (st->have_geom &&
        (capture_layout_key(screen, l.fmt_reg) != capture_layout_key(screen, st->geom_fmt) ||
         l.d.stride != st->geom_stride)) {
        /* New owner or mode: let it settle before reading pixels.
         * Only a real layout change counts (pixel format, rows,
         * stride); a flipped 3D or display-mode bit does not. */
        st->geom_fmt = l.fmt_reg;
        st->geom_stride = l.d.stride;
        st->geom_pa = l.pa;
        log_change(screen, l.pa, l.fmt_reg, l.d.stride, "geometry");
        if (s_clock) {
            start_hold(screen, CAPTURE_SETTLE_MS);
            quiet_other(screen);
            s_fb_skipped++;
            s_pattern_frames++;
            return;
        }
    } else if (st->have_geom && l.pa != st->geom_pa) {
        st->geom_pa = l.pa;            /* plain flip or new buffer */
        st->geom_fmt = l.fmt_reg;      /* keep the latest raw value */
    }
    if (!st->have_geom) {
        st->have_geom = 1;
        st->geom_fmt = l.fmt_reg;
        st->geom_stride = l.d.stride;
        st->geom_pa = l.pa;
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
        (capture_layout_key(screen, l.fmt_reg) != capture_layout_key(screen, st->last_fmt_reg) ||
         l.d.stride != st->last_stride || l.eye_right != st->last_eye_right);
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
        if (slice > 0) {
            /* Mid-frame: is the latched geometry still what the
             * screen shows? If not, stop reading this buffer now. */
            const char *rv = fbsrc_revalidate(screen, &st->latch);
            if (rv) {
                st->frame_fb = 0;
                s_mid_aborts++;
                log_change(screen, st->latch.pa, st->latch.fmt_reg,
                           st->latch.d.stride, rv);
                st->have_geom = 0;     /* re-learn after the settle */
                start_hold(screen, CAPTURE_SETTLE_MS);
                quiet_other(screen);
                note_transition(screen, 0, rv);
                synth_slice_scaled(screen, slice, seq, half, out);
                return;
            }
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
