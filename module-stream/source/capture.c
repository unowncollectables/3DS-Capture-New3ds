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
#include <string.h>

#define MAX_TRANSITION_LOGS 40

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

static const char *screen_name(int s) { return s ? "bottom" : "top"; }

void capture_set_logger(capture_log_fn fn) { s_log = fn ? fn : nolog; }

void capture_configure(int source, int method, int eye_right, int select) {
    s_source = source == CAPTURE_SOURCE_FB ? CAPTURE_SOURCE_FB : CAPTURE_SOURCE_PATTERN;
    s_method = method;
    s_eye_right = eye_right ? 1 : 0;
    s_select = select;
}

int capture_init(void) {
    memset(s_scr, 0, sizeof(s_scr));
    s_fb_frames = s_pattern_frames = s_transitions = 0;
    s_fb_ready = 0;
    s_fb_method = -1;
    s_init_info[0] = 0;
    if (s_source != CAPTURE_SOURCE_FB) return 0;
    s_fb_method = fbsrc_init(s_method, s_select, s_init_info, sizeof(s_init_info));
    s_fb_ready = s_fb_method > 0;
    s_log("3DSCAP CAPTURE init source=fb %s eye=%s",
          s_init_info, s_eye_right ? "right" : "left");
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
        if (s_transitions == MAX_TRANSITION_LOGS + 1)
            s_log("3DSCAP CAPTURE transitions=%d further=suppressed", MAX_TRANSITION_LOGS);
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

void capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                          uint8_t *out) {
    if (screen != CAPTURE_SCREEN_BOTTOM) screen = CAPTURE_SCREEN_TOP;
    if (slice == 0) begin_frame(screen);
    struct ScreenState *st = &s_scr[screen];
    if (st->frame_fb) {
        int w = capture_frame_width(screen, half);
        if (fbconv_slice(&st->latch.d, w, half, first_line(slice, half),
                         capture_slice_lines_h(slice, half), out) == 0)
            return;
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
    if (s_source == CAPTURE_SOURCE_FB) fbsrc_shutdown();
    s_fb_ready = 0;
}

uint64_t capture_checksum(int screen) {
    static uint8_t buf[400 * 32 * 3];
    capture_slice(screen, 0, 0, buf);
    size_t n = (size_t)capture_width(screen) * 32 * 3;
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 1099511628211ULL; }
    return h;
}
