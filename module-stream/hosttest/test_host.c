/* hosttest/test_host.c -- host (PC) tests for module-stream's pure code.
 *
 * Builds the module's portable sources with the host compiler and
 * checks them without a console:
 *   - capture_synth: the span-based renderer is byte-identical to the
 *     original per-pixel renderer (ref_capture_synth.c, copied from
 *     main) for both screens, every slice, full and half res, over
 *     many frame counters including every wrap point.
 *   - wire: WCF2 header layout (PROTOCOL SS2.3) and CRC-32.
 *   - probe: discovery packet handling (PROTOCOL SS6.1).
 *   - jpeg_slice_encoder: valid baseline JPEG out, overflow -> FULL,
 *     and jslice_reset() reuse gives byte-identical output to a fresh
 *     encoder across quality and frame changes and after an aborted
 *     frame.
 *   - governor: session start rung and a hard step-down.
 * Run:  make -C module-stream/hosttest test     (add BENCH=1 for timings)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "capture.h"
#include "wire.h"
#include "crc32.h"
#include "probe.h"
#include "governor.h"
#include "jpeg_slice_encoder.h"
#include "launch.h"
#include "pacing.h"

/* Reference (original) synthetic renderer, symbols prefixed ref_. */
void ref_capture_slice(int screen, int slice, uint32_t seq, uint8_t *out);
void ref_capture_slice_scaled(int screen, int slice, uint32_t seq, int half,
                              uint8_t *out);

static int fails = 0, checks = 0;
void test_fb(int *checks, int *fails);   /* test_fb.c */
void bench_fb(void);
#define CHECK(cond, ...) do { checks++; if (!(cond)) { fails++; \
    printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); \
    printf("\n"); } } while (0)

static uint8_t a_buf[400 * 32 * 3], b_buf[400 * 32 * 3];

static void test_synth_identity(void) {
    static const uint32_t edges[] = {
        0, 1, 5, 6, 59, 60, 61, 119, 120, 121, 159, 160, 239, 240, 259,
        260, 339, 340, 394, 395, 399, 400, 401, 1199, 1200, 32767, 32768,
        65535, 65536, 0x7fffffffu, 0xfffffffeu, 0xffffffffu};
    int mism = 0, cases = 0;
    uint32_t rnd = 12345;
    for (int k = 0; k < 600; k++) {
        uint32_t seq;
        if (k < (int)(sizeof(edges) / sizeof(edges[0]))) seq = edges[k];
        else if (k < 400) seq = (uint32_t)k;
        else { rnd = rnd * 1103515245u + 12345u; seq = rnd; }
        for (int screen = 0; screen < 2; screen++) {
            for (int half = 0; half < 2; half++) {
                int n = capture_slice_count(half);
                int w = capture_frame_width(screen, half);
                for (int s = 0; s < n; s++) {
                    size_t bytes = (size_t)w * capture_slice_lines_h(s, half) * 3;
                    memset(a_buf, 0xA5, sizeof(a_buf));
                    memset(b_buf, 0x5A, sizeof(b_buf));
                    capture_slice_scaled(screen, s, seq, half, a_buf);
                    ref_capture_slice_scaled(screen, s, seq, half, b_buf);
                    cases++;
                    if (memcmp(a_buf, b_buf, bytes) != 0) {
                        if (mism < 5)
                            printf("  synth mismatch seq=%u screen=%d half=%d slice=%d\n",
                                   seq, screen, half, s);
                        mism++;
                    }
                }
            }
        }
    }
    CHECK(mism == 0, "capture_synth differs from reference in %d of %d slices", mism, cases);
    printf("synth identity: %d slices compared, %d mismatches\n", cases, mism);
}

static double now_s(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

static void bench_synth(void) {
    const int frames = 200;
    double t0 = now_s();
    for (int f = 0; f < frames; f++)
        for (int s = 0; s < 8; s++) ref_capture_slice(0, s, (uint32_t)f, b_buf);
    double t1 = now_s();
    for (int f = 0; f < frames; f++)
        for (int s = 0; s < 8; s++) capture_slice(0, s, (uint32_t)f, a_buf);
    double t2 = now_s();
    printf("bench synth top full-res: reference %.3f ms/frame, current %.3f ms/frame (%.1fx)\n",
           (t1 - t0) * 1000 / frames, (t2 - t1) * 1000 / frames,
           (t1 - t0) / ((t2 - t1) > 0 ? (t2 - t1) : 1e-9));
}

static void test_wire(void) {
    CHECK(wcf_crc32((const uint8_t *)"123456789", 9) == 0xCBF43926u, "crc32 check value");
    uint8_t payload[3] = {1, 2, 3};
    struct WireFrame wf;
    memset(&wf, 0, sizeof(wf));
    wf.screen = 1; wf.counter = 0x01020304u; wf.tick_ms = 0xAABBCCDDu;
    wf.drop_before = 1; wf.config_changed = 1; wf.half = 1;
    wf.quality = 70; wf.width = 160; wf.height = 120; wf.slice_count = 4;
    wf.payload = payload; wf.payload_len = 3;
    uint8_t h[32];
    wire_pack_frame_header(h, &wf);
    CHECK(memcmp(h, "WCF2", 4) == 0 && h[4] == 2 && h[5] == 32, "magic/version/len");
    CHECK(h[6] == 1, "screen");
    CHECK(h[7] == (WCF2_FLAG_DROP_BEFORE | WCF2_FLAG_CONFIG_CHANGED | WCF2_FLAG_RES_HALF), "flags 0x%02x", h[7]);
    CHECK(h[8] == 4 && h[11] == 1, "counter LE");
    CHECK(h[12] == 0 && h[13] == 4 && h[14] == 70 && h[15] == 0, "slice/quality/colour");
    CHECK(h[16] == 160 && h[17] == 0 && h[18] == 120 && h[19] == 0, "dims LE");
    CHECK(h[20] == 3 && h[21] == 0, "payload_len");
    CHECK(h[24] == 0xDD && h[27] == 0xAA, "tick LE");
    uint32_t crc; memcpy(&crc, h + 28, 4);
    CHECK(crc == wcf_crc32(payload, 3), "crc field");
}

static void test_probe(void) {
    uint8_t q[9] = {'W','C','F','P','?', 1, 2, 3, 4}, out[16];
    size_t n = probe_handle_packet(q, 9, 39733, 2, out, sizeof(out));
    CHECK(n == 12, "probe response length %zu", n);
    CHECK(memcmp(out, "WCFP!", 5) == 0 && memcmp(out + 5, q + 5, 4) == 0, "magic+nonce echo");
    CHECK(out[9] == (39733 & 0xFF) && out[10] == (39733 >> 8) && out[11] == 2, "port LE + version");
    CHECK(probe_handle_packet(q, 8, 39733, 2, out, sizeof(out)) == 0, "short packet ignored");
    CHECK(probe_handle_packet(q, 10, 39733, 2, out, sizeof(out)) == 0, "long packet ignored");
    q[4] = '!';
    CHECK(probe_handle_packet(q, 9, 39733, 2, out, sizeof(out)) == 0, "wrong magic ignored");
    q[4] = '?';
    CHECK(probe_handle_packet(q, 9, 39733, 2, out, 11) == 0, "small out buffer refused");
}

static uint8_t staging[163840], staging2[163840];

static int encode_frame(JsliceEnc *enc, int screen, int half, uint32_t seq,
                        size_t *len) {
    int n = capture_slice_count(half);
    for (int s = 0; s < n; s++) {
        capture_slice_scaled(screen, s, seq, half, a_buf);
        int rc = jslice_feed(enc, a_buf, capture_slice_lines_h(s, half));
        if (rc != JSLICE_OK) return rc;
    }
    return jslice_finish(enc, len);
}

static void test_jpeg(void) {
    /* Fresh encoder: valid JPEG markers. */
    JsliceEnc *e = jslice_open(400, 240, 75, staging, sizeof(staging));
    size_t len = 0;
    CHECK(e && encode_frame(e, 0, 0, 7, &len) == JSLICE_OK, "encode top");
    CHECK(len > 1000 && staging[0] == 0xFF && staging[1] == 0xD8 &&
          staging[len - 2] == 0xFF && staging[len - 1] == 0xD9, "SOI/EOI (len %zu)", len);
    jslice_close(e);

    /* Overflow: a 1 KB staging buffer must yield JSLICE_ERR_FULL. */
    e = jslice_open(400, 240, 95, staging, 1024);
    int rc = e ? encode_frame(e, 0, 0, 7, &len) : -99;
    CHECK(rc == JSLICE_ERR_FULL, "overflow returns FULL (got %d)", rc);
    jslice_close(e);

    /* Reuse == fresh, across qualities, frames, both screens, half res,
     * and after an aborted (overflowed / half-fed) frame. */
    struct { int screen, half, q; uint32_t seq; int abort_kind; } seqs[] = {
        {0, 0, 80, 1, 0}, {0, 0, 70, 2, 0}, {0, 0, 70, 3, 1}, {0, 0, 55, 4, 0},
        {0, 0, 55, 5, 2}, {0, 0, 40, 6, 0}, {0, 0, 80, 70000, 0},
        {1, 0, 70, 1, 0}, {1, 0, 55, 9, 2}, {1, 0, 70, 10, 0},
        {0, 1, 70, 11, 0}, {0, 1, 55, 12, 1}, {0, 1, 40, 13, 0},
        {1, 1, 55, 14, 0}, {1, 1, 40, 15, 0}};
    JsliceEnc *cache[2][2] = {{NULL, NULL}, {NULL, NULL}};
    int same = 0, total = 0;
    for (size_t i = 0; i < sizeof(seqs) / sizeof(seqs[0]); i++) {
        int sc = seqs[i].screen, hf = seqs[i].half, q = seqs[i].q;
        int w = capture_frame_width(sc, hf), h = capture_frame_height(sc, hf);
        JsliceEnc **c = &cache[sc][hf];
        if (*c) {
            CHECK(jslice_reset(*c, q, staging, sizeof(staging)) == JSLICE_OK, "reset ok");
        } else {
            *c = jslice_open(w, h, q, staging, sizeof(staging));
        }
        if (seqs[i].abort_kind == 1) {
            /* overflow mid-frame on the cached encoder, then reset */
            CHECK(jslice_reset(*c, 95, staging, 1024) == JSLICE_OK, "reset small");
            size_t l2; (void)encode_frame(*c, sc, hf, seqs[i].seq, &l2);
            CHECK(jslice_reset(*c, q, staging, sizeof(staging)) == JSLICE_OK, "reset after overflow");
        } else if (seqs[i].abort_kind == 2) {
            /* half-fed frame abandoned (deadline abort), then reset */
            capture_slice_scaled(sc, 0, seqs[i].seq, hf, a_buf);
            (void)jslice_feed(*c, a_buf, capture_slice_lines_h(0, hf));
            CHECK(jslice_reset(*c, q, staging, sizeof(staging)) == JSLICE_OK, "reset after partial");
        }
        size_t l1 = 0, l2 = 0;
        int r1 = encode_frame(*c, sc, hf, seqs[i].seq, &l1);
        JsliceEnc *f = jslice_open(w, h, q, staging2, sizeof(staging2));
        int r2 = encode_frame(f, sc, hf, seqs[i].seq, &l2);
        jslice_close(f);
        total++;
        if (r1 == JSLICE_OK && r2 == JSLICE_OK && l1 == l2 &&
            memcmp(staging, staging2, l1) == 0) same++;
        else printf("  reuse mismatch case %zu (r1=%d r2=%d l1=%zu l2=%zu)\n", i, r1, r2, l1, l2);
    }
    for (int a = 0; a < 2; a++) for (int b = 0; b < 2; b++) jslice_close(cache[a][b]);
    CHECK(same == total, "reuse output identical in %d of %d frames", same, total);
    printf("jpeg reuse identity: %d/%d frames byte-identical\n", same, total);
}

static void bench_jpeg(void) {
    const int frames = 100;
    size_t len;
    double t0 = now_s();
    for (int f = 0; f < frames; f++) {
        JsliceEnc *e = jslice_open(400, 240, 70, staging, sizeof(staging));
        encode_frame(e, 0, 0, (uint32_t)f, &len);
        jslice_close(e);
    }
    double t1 = now_s();
    JsliceEnc *e = jslice_open(400, 240, 70, staging, sizeof(staging));
    for (int f = 0; f < frames; f++) {
        jslice_reset(e, 70, staging, sizeof(staging));
        encode_frame(e, 0, 0, (uint32_t)f, &len);
    }
    jslice_close(e);
    double t2 = now_s();
    printf("bench jpeg top (synth+encode): fresh %.3f ms/frame, reuse %.3f ms/frame\n",
           (t1 - t0) * 1000 / frames, (t2 - t1) * 1000 / frames);
}

static void test_governor(void) {
    struct GovState s;
    gov_state_init_variant(&s, 30, 80, LADDER_PINNED);
    CHECK(strcmp(gov_rung_label(LADDER_PINNED, s.rung), "R2") == 0, "session starts at R2");
    struct GovInputs in = {0.99, 0.0, 0, 0, 0};
    struct GovEvent ev;
    int stepped = 0;
    for (int i = 0; i < 6 && !stepped; i++) stepped = gov_state_tick(&s, &in, &ev);
    CHECK(stepped && ev.to > ev.from, "sustained cpu pressure steps down");
    int v = -1;
    CHECK(gov_parse_variant("halfres_b", &v) && v == LADDER_HALFRES_B, "parse halfres_b");
    CHECK(!gov_parse_variant("bogus", &v), "reject bogus variant");
}

/* Hardware round 1: the ladder climbs back after sustained low load,
 * and the 25 % budget behaviour seen on hardware is pinned. */
static int run_ticks(struct GovState *s, double cpu, int n, int *steps_up) {
    struct GovInputs in = {cpu, 0.0, 0, 0, 0};
    struct GovEvent ev;
    int first_up = -1;
    *steps_up = 0;
    for (int i = 1; i <= n; i++)
        if (gov_state_tick(s, &in, &ev) && ev.to < ev.from) {
            (*steps_up)++;
            if (first_up < 0) first_up = i;
        }
    return first_up;
}
static void test_governor_recovery(void) {
    struct GovState s;
    struct GovInputs hot = {0.71, 0.0, 0, 0, 0};
    struct GovEvent ev;
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    for (int i = 0; i < 10; i++) gov_state_tick(&s, &hot, &ev);
    CHECK(s.rung == 5, "hot load sinks to R5 (got R%d)", s.rung);
    int ups;
    int first = run_ticks(&s, 0.10, 20, &ups);
    CHECK(first == 20 && s.rung == 4, "climbs R5->R4 after 10 s clean (tick %d, R%d)", first, s.rung);
    run_ticks(&s, 0.10, 40, &ups);
    CHECK(s.rung == 2 && ups == 2, "keeps climbing every 10 s (R%d)", s.rung);
    run_ticks(&s, 0.10, 200, &ups);
    CHECK(s.rung == 1, "stops at the best rung the caps allow (q75 cap -> R1, got R%d)", s.rung);
    /* hysteresis: a single dirty tick resets the good time */
    gov_state_init_variant(&s, 30, 80, LADDER_PINNED);
    s.rung = 5;
    run_ticks(&s, 0.10, 19, &ups);
    run_ticks(&s, 0.20, 1, &ups);
    first = run_ticks(&s, 0.10, 19, &ups);
    CHECK(ups == 0 && s.rung == 5, "a 20%% tick restarts the 10 s clean window");
    /* hardware log (step 00): util 21 % at R5 never climbs on the
     * 25 % budget -- by design, R4 would cost ~32 %. */
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    s.rung = 5;
    run_ticks(&s, 0.21, 200, &ups);
    CHECK(s.rung == 5 && ups == 0, "21 %% at R5 holds on the default budget");
    /* cpu_budget_pct=50: the same load is clean (<= 30 %) and climbs */
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    gov_set_cpu_budget(&s, 50);
    s.rung = 5;
    first = run_ticks(&s, 0.21, 20, &ups);
    CHECK(first == 20 && s.rung == 4, "cpu_budget_pct=50 lets 21 %% climb");
    /* budget 25 keeps the exact PROTOCOL thresholds */
    gov_state_init_variant(&s, 30, 80, LADDER_PINNED);
    gov_set_cpu_budget(&s, 25);
    struct GovInputs at40 = {0.40, 0.0, 0, 0, 0}, at41 = {0.41, 0.0, 0, 0, 0};
    CHECK(gov_state_tick(&s, &at40, &ev) && !ev.hard, "0.40 is soft at 25 %%");
    CHECK(gov_state_tick(&s, &at41, &ev) && ev.hard, "0.41 is hard at 25 %%");
    gov_set_cpu_budget(&s, 5);
    CHECK(s.cpu_budget_pct == 10, "budget clamps low");
    gov_set_cpu_budget(&s, 99);
    CHECK(s.cpu_budget_pct == 80, "budget clamps high");
}

static void test_bottom_fps(void) {
    /* Nate's step 15: screens=both sat at R5, whose bottom rate is 0
     * by PROTOCOL, so Witness never got a bottom frame. */
    const struct Rung *r5 = &RUNGS[5], *r2 = &RUNGS[2];
    CHECK(gov_bottom_fps_for(r5, 2, 0) == 0, "R5 both: no bottom by default (PROTOCOL)");
    CHECK(gov_bottom_fps_for(r5, 2, 2) == 2, "bottom_floor_fps=2 keeps the bottom at R5");
    CHECK(gov_bottom_fps_for(r2, 2, 2) == 5, "floor never lowers a rung's own rate");
    CHECK(gov_bottom_fps_for(r5, 0, 2) == 0, "screens=top: never a bottom frame");
    CHECK(gov_bottom_fps_for(r5, 1, 0) == 10, "screens=bottom takes the top rate");
}

static void test_jpeg_fast(void) {
    JsliceEnc *e = jslice_open_opts(400, 240, 75, staging, sizeof staging, 0, 1);
    size_t n1 = 0, n2 = 0;
    CHECK(e && encode_frame(e, 0, 0, 3, &n1) == JSLICE_OK && n1 > 1000 &&
          staging[0] == 0xFF && staging[1] == 0xD8 &&
          staging[n1 - 2] == 0xFF && staging[n1 - 1] == 0xD9, "jpeg_fast makes a JPEG");
    uint8_t *copy = malloc(n1);
    memcpy(copy, staging, n1);
    CHECK(jslice_reset(e, 75, staging, sizeof staging) == JSLICE_OK &&
          encode_frame(e, 0, 0, 3, &n2) == JSLICE_OK && n2 == n1 &&
          !memcmp(copy, staging, n1), "jpeg_fast survives encoder reuse byte-identically");
    jslice_close(e);
    free(copy);
}

static void bench_jpeg_fast(void) {
    const int frames = 60;
    size_t n = 0;
    double t0 = now_s();
    for (int i = 0; i < frames; i++) {
        JsliceEnc *e = jslice_open_opts(400, 240, 40, staging, sizeof staging, 0, 0);
        encode_frame(e, 0, 0, (uint32_t)i, &n);
        jslice_close(e);
    }
    double t1 = now_s();
    for (int i = 0; i < frames; i++) {
        JsliceEnc *e = jslice_open_opts(400, 240, 40, staging, sizeof staging, 0, 1);
        encode_frame(e, 0, 0, (uint32_t)i, &n);
        jslice_close(e);
    }
    double t2 = now_s();
    printf("bench jpeg top q40: islow %.3f ms/frame, ifast %.3f ms/frame\n",
           (t1 - t0) * 1000 / frames, (t2 - t1) * 1000 / frames);
}


static void test_launch(void) {
    struct LaunchWatch w;
    launch_watch_init(&w);
    CHECK(launch_watch_step(&w, 0) == LAUNCH_EV_NONE, "first sample never fires");
    CHECK(launch_watch_step(&w, 100u << 10) == LAUNCH_EV_NONE, "small allocation: no launch");
    CHECK(launch_watch_step(&w, LAUNCH_APP_UP_BYTES - 1) == LAUNCH_EV_NONE, "just under the up threshold");
    CHECK(launch_watch_step(&w, 40u << 20) == LAUNCH_EV_APP_UP, "app commits memory: launch");
    CHECK(launch_watch_step(&w, 60u << 20) == LAUNCH_EV_NONE, "growth inside a running app is not a launch");
    CHECK(launch_watch_step(&w, 1u << 20) == LAUNCH_EV_NONE, "a dip that stays above the down threshold is not an exit");
    CHECK(launch_watch_step(&w, 60u << 20) == LAUNCH_EV_NONE, "...and the next rise is not a second launch");
    CHECK(launch_watch_step(&w, 0) == LAUNCH_EV_APP_DOWN, "memory released: app exit");
    CHECK(launch_watch_step(&w, 50u << 20) == LAUNCH_EV_APP_UP, "next app: launch again");
    /* module started while an app was already running: no event */
    launch_watch_init(&w);
    CHECK(launch_watch_step(&w, 80u << 20) == LAUNCH_EV_NONE, "app already up at boot: no event");
    CHECK(launch_watch_step(&w, 80u << 20) == LAUNCH_EV_NONE, "...and none after");
    /* rebase adopts the state without an event */
    launch_watch_init(&w);
    launch_watch_step(&w, 0);
    launch_watch_rebase(&w, 90u << 20);
    CHECK(launch_watch_step(&w, 90u << 20) == LAUNCH_EV_NONE, "rebase onto a running app: no event");
    CHECK(launch_watch_step(&w, 0) == LAUNCH_EV_APP_DOWN, "...then its exit is seen");

    struct LaunchQuiet q = {0, 0};
    CHECK(!launch_quiet_active(&q, 100), "closed by default");
    CHECK(launch_quiet_begin(&q, 1000, 8000) == 1, "window opens");
    /* Another title can launch before the first hold expires. */
    struct LaunchQuiet second = {0};
    launch_quiet_begin(&second, 1000, 8000);
    launch_watch_rebase(&w, 64u << 20);
    CHECK(launch_watch_step(&w, 0) == LAUNCH_EV_APP_DOWN &&
          launch_watch_step(&w, 124u << 20) == LAUNCH_EV_APP_UP &&
          launch_quiet_begin(&second, 5000, 8000) &&
          launch_quiet_active(&second, 12999) && launch_quiet_take_end(&second, 13000),
          "rapid relaunch gets its own full quiet window");
    CHECK(launch_quiet_active(&q, 1000) && launch_quiet_active(&q, 8999), "open through 8 s");
    CHECK(!launch_quiet_active(&q, 9000), "closed at exactly launch_quiet_ms");
    CHECK(launch_quiet_begin(&q, 2000, 3000) == 0, "a shorter request does not shrink it");
    CHECK(launch_quiet_begin(&q, 2000, 8000) == 1 && launch_quiet_active(&q, 9999), "a longer one extends it");
    CHECK(launch_quiet_begin(&q, 2000, 0) == 0, "0 ms = off");
    CHECK(launch_quiet_take_end(&q, 5000) == 0, "no end while open");
    CHECK(launch_quiet_take_end(&q, 10000) == 1, "end reported once");
    CHECK(launch_quiet_take_end(&q, 10001) == 0 && !q.set, "...only once");
    CHECK(launch_quiet_begin(&q, 0, 999999) == 1 && launch_quiet_active(&q, LAUNCH_QUIET_MAX_MS - 1) &&
          !launch_quiet_active(&q, LAUNCH_QUIET_MAX_MS), "capped at LAUNCH_QUIET_MAX_MS");
    /* clock wrap */
    struct LaunchQuiet qw = {0, 0};
    CHECK(launch_quiet_begin(&qw, 0xFFFFFF00u, 8000) == 1, "opens near the wrap");
    CHECK(launch_quiet_active(&qw, 0xFFFFFFF0u) && launch_quiet_active(&qw, 100u) &&
          !launch_quiet_active(&qw, 8000u), "wrap-safe");
}

static void test_governor_cpu_off(void) {
    struct GovState s; struct GovEvent ev;
    struct GovInputs hot = { 0.95, 0.0, 0, 0, 10 };
    struct GovInputs busy = { 0.50, 0.0, 0, 0, 10 };   /* busy but healthy otherwise */
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    CHECK(s.cpu_enabled == 1, "cpu governor on by default");
    CHECK(gov_state_tick(&s, &hot, &ev) && ev.to > ev.from, "default: 95%% CPU steps down");
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    s.cpu_enabled = 0;
    int down = 0;
    for (int i = 0; i < 15; i++)
        if (gov_state_tick(&s, &hot, &ev) && ev.to > ev.from) down++;
    CHECK(!down && s.rung == 2, "cpu_governor=off: CPU load never steps down (rung %d)", s.rung);
    /* congestion still sheds load */
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED); s.cpu_enabled = 0;
    struct GovInputs drops = { 0.0, 0.0, 3, 0, 10 };
    struct GovInputs lat = { 0.0, 0.0, 0, 0, 250 };
    struct GovInputs abrt = { 0.0, 0.0, 0, 1, 10 };
    CHECK(gov_state_tick(&s, &drops, &ev) && ev.to == 3, "cpu off: queue drops still step down");
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED); s.cpu_enabled = 0;
    CHECK(gov_state_tick(&s, &lat, &ev) && ev.to == 3, "cpu off: send latency still steps down");
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED); s.cpu_enabled = 0;
    CHECK(gov_state_tick(&s, &abrt, &ev) && ev.to == 3, "cpu off: aborts still step down");
    /* a busy but healthy stream climbs: 20 clean ticks, rung 2 -> 1 */
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED); s.cpu_enabled = 0;
    for (int i = 0; i < 25; i++) gov_state_tick(&s, &busy, &ev);
    CHECK(s.rung == 1, "cpu off: a healthy busy stream climbs the ladder (rung %d)", s.rung);
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    for (int i = 0; i < 60; i++) gov_state_tick(&s, &busy, &ev);
    CHECK(s.rung >= 3, "default: the same 50%% CPU stream is pushed down (rung %d)", s.rung);
    /* start rung */
    gov_state_init_variant(&s, 30, 75, LADDER_PINNED);
    gov_set_start_rung(&s, 1);
    CHECK(s.rung == 1 && gov_current(&s)->top_fps == 30, "ladder_start=1 -> R1 (30 fps, q70)");
    gov_set_start_rung(&s, 0);
    CHECK(s.rung == 1, "ladder_start=0 with jpeg_quality 75: R0 (q80) is over the cap, so R1");
    gov_state_init_variant(&s, 20, 75, LADDER_PINNED);
    gov_set_start_rung(&s, 0);
    CHECK(gov_current(&s)->top_fps <= 20, "fps_cap 20 clamps ladder_start (rung %d)", s.rung);
    int variant = -1;
    CHECK(gov_parse_variant("motion", &variant) && variant == LADDER_MOTION, "motion parsed");
    gov_state_init_variant(&s, 30, 75, variant);
    gov_set_start_rung(&s, 0);
    CHECK(gov_current(&s)->top_fps == 30 && gov_current(&s)->bottom_fps == 20, "motion targets");
    for (int i = 0; i < 6; i++) {
        CHECK(s.rung == i && gov_current(&s)->half && gov_current(&s)->bottom_fps >= 5,
              "motion load shedding %d", i);
        gov_state_tick(&s, &abrt, &ev);
    }
    gov_state_init_variant(&s, 20, 75, LADDER_PINNED);
    gov_set_start_rung(&s, 99);
    CHECK(s.rung == 5, "ladder_start beyond the table clamps to the floor");
}

static void test_capture_pacing(void) {
    CHECK(capture_due_screen(200, 0, 5, 210, 100, 0, 50) == -1, "top only");
    CHECK(capture_due_screen(200, 1, 5, 100, 200, 0, 50) == 1, "bottom only");
    CHECK(capture_due_screen(200, 2, 0, 200, 100, 0, 50) == 0, "bottom shed");
    CHECK(capture_due_screen(200, 2, 5, 200, 200, 0, 50) == 0, "tie goes to top");
    CHECK(capture_due_screen(10, 2, 5, 5, UINT32_MAX-10, UINT32_MAX-210, 50) == 1,
          "earlier bottom deadline across clock wrap");
    /* 20/5 target. Compare to the old top-first choice under saturation. */
    for (int legacy = 0; legacy < 2; legacy++) {
        int counts[2] = {0, 0};
        uint32_t top = 0, bottom = 50, last = 0, busy_until = 0, worst = 0;
        for (uint32_t t = 0; t < 20000; t += 5) {
            if (t < busy_until) continue;
            int sid = legacy && t >= top ? 0 :
                capture_due_screen(t, 2, 5, top, bottom, last, 50);
            if (sid < 0) continue;
            counts[sid]++;
            if (sid == 0) {
                top = t + 50;
                busy_until = t + 62;
            } else {
                if (t - last > worst) worst = t - last;
                last = t;
                bottom = t + 200;
                busy_until = t + 35;
            }
        }
        printf("20s pacing %s: top=%d bottom=%d max_bottom_gap_ms=%u\n",
               legacy ? "old" : "fair", counts[0], counts[1], (unsigned)worst);
        CHECK(legacy ? counts[1] == 0 : (counts[0] > 220 && counts[1] >= 80 && worst <= 260),
              "saturated pacing legacy=%d", legacy);
    }
}

int main(int argc, char **argv) {
    test_capture_pacing();
    int bench = argc > 1 && strcmp(argv[1], "--bench") == 0;
    test_synth_identity();
    test_wire();
    test_probe();
    test_jpeg();
    test_governor();
    test_governor_recovery();
    test_jpeg_fast();
    test_bottom_fps();
    test_launch();
    test_governor_cpu_off();
    test_fb(&checks, &fails);
    if (bench) { bench_synth(); bench_jpeg(); bench_jpeg_fast(); bench_fb(); }
    printf("%s: %d checks, %d failed\n", fails ? "HOSTTEST FAIL" : "HOSTTEST PASS", checks, fails);
    return fails ? 1 : 0;
}
