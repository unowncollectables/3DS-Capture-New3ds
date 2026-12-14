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

int main(int argc, char **argv) {
    int bench = argc > 1 && strcmp(argv[1], "--bench") == 0;
    test_synth_identity();
    test_wire();
    test_probe();
    test_jpeg();
    test_governor();
    test_fb(&checks, &fails);
    if (bench) { bench_synth(); bench_jpeg(); bench_fb(); }
    printf("%s: %d checks, %d failed\n", fails ? "HOSTTEST FAIL" : "HOSTTEST PASS", checks, fails);
    return fails ? 1 : 0;
}
