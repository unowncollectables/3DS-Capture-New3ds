/* encode.c -- Capture + Encode threads.
 *
 * ARCHITECTURE SS2.1 thread roles on PROTOCOL SS3 slicing: Capture
 * paces frame starts to the current rung and consumes the per-screen
 * frame_counter at capture-begin (PROTOCOL SS2.5); Encode builds one
 * complete baseline JPEG per frame (PROTOCOL SS2.1) slice by slice
 * through the encoder lane's wrapper, yields between slices (SS3.5),
 * accounts its busy time into the governor's cpu_frac (SS5.3), aborts
 * mid-encode per SS3.4, and enqueues header+payload atomically to
 * the send ring -- or drops the frame (SS3.3/SS5.4). A dropped or
 * aborted frame sets DROP_BEFORE on the next sent frame (SS2.4).
 */
#include "stream.h"
#include "capture.h"
#include "wire.h"
#include "jpeg_slice_encoder.h"

#include <string.h>

static void account_busy(uint64_t t0) {
    uint64_t dt = now_tick() - t0;
    LightLock_Lock(&g.stats_lock);
    /* Always accumulate into the CURRENT 500 ms subwindow [1]; the
     * supervisor sums [0]+[1] for the trailing-1 s cpu_frac and
     * rotates [1] -> [0] each tick (main.c). Shift 1 wrote [0] while
     * the supervisor alternately cleared both buckets, which halved
     * the reported cpu_frac -- fixed Shift 2. */
    g.busy_ticks_sub[1] += dt;
    LightLock_Unlock(&g.stats_lock);
}

static void note_drop(int screen) {
    g.drop_pending[screen] = 1;
    LightLock_Lock(&g.stats_lock);
    g.frames_dropped++;
    LightLock_Unlock(&g.stats_lock);
}

/* A job that was started but is not going to be sent (the launch
 * hold-off opened under it): give back the frame counter and the
 * DROP_BEFORE flag it consumed, so the viewer sees no gap and the
 * governor sees no abort. Only the capture thread dispatches, and it
 * does so only while the encoder is idle, so nothing else touched
 * these since the dispatch. */
static void discard_job(const struct Job *job) {
    g.counter[job->screen] = job->counter;
    if (job->drop_before) g.drop_pending[job->screen] = 1;
}

/* ---------------- Capture thread: pacing + job dispatch -------- */
void capture_thread(void *arg) {
    (void)arg;
    uint32_t next_top = 0, next_bottom = 0, last_bottom_begin = 0;
    for (;;) {
        if (g.shutdown_req || g.inert) { HB(HB_CAP, HBS_CAP_IDLE); svcSleepThread(100000000ULL); continue; }
        /* Launch hold-off: the watcher runs even with no viewer; while
         * its window is open this thread does nothing but sleep. */
        launch_poll();
        if (launch_quiet_now()) {
            HB(HB_CAP, HBS_CAP_QUIET);
            svcSleepThread(100000000ULL);
            next_top = 0;
            continue;
        }
        if (!g.client_connected) { HB(HB_CAP, HBS_CAP_NOCLIENT); svcSleepThread(50000000ULL); next_top = 0; continue; }
        /* sleep_pause: lid shut -> start no new frames; pacing restarts
         * from scratch on resume (no burst of catch-up frames). */
        if (g.paused) { HB(HB_CAP, HBS_CAP_PAUSED); svcSleepThread(50000000ULL); next_top = 0; continue; }
        HB(HB_CAP, HBS_CAP_PACE);
        if (capture_all_holding()) {   /* app starting/exiting: stay idle */
            svcSleepThread(20000000ULL);
            continue;
        }
        uint32_t t = now_ms();
        int top_fps = gov_top_fps();
        int bot_fps = gov_bottom_fps();
        int top_interval = top_fps > 0 ? 1000 / top_fps : 1000;
        if (next_top == 0) { next_top = t; next_bottom = t + (uint32_t)top_interval; }

        int screen = -1;
        if (!g.encode_busy && !g.job_pending) {
            if (g.cfg.screens != 1 && (int32_t)(t - next_top) >= 0) {
                screen = 0;
            } else if (bot_fps > 0 && g.cfg.screens != 0 &&
                       (int32_t)(t - next_bottom) >= 0 &&
                       (t - last_bottom_begin) >= (uint32_t)top_interval) {
                screen = 1;   /* bottom only in gaps (SS5.4) */
            }
        }
        if (screen >= 0) {
            struct Job job;
            HB(HB_CAP, HBS_CAP_DISPATCH);
            job.screen = screen;
            job.counter = g.counter[screen]++;       /* SS2.5 consume */
            job.tick_ms = t;
            job.drop_before = g.drop_pending[screen];
            g.drop_pending[screen] = 0;
            job.quality = gov_quality();
            job.half = gov_half_res();
            job.top_interval_ms = top_interval;
            /* Signal INSIDE the lock: the encode thread clears the
             * event under the same lock, so a job can never be
             * published after its wakeup was swallowed (lost-wakeup
             * would leave job_pending stuck at 1 and stall the
             * stream for the rest of the session). */
            LightLock_Lock(&g.job_lock);
            g.job = job;
            g.job_pending = 1;
            LightEvent_Signal(&g.job_event);
            LightLock_Unlock(&g.job_lock);
            if (screen == 0) {
                next_top = t + (uint32_t)top_interval;
                if ((int32_t)(next_top - t) < 0) next_top = t;
            } else {
                last_bottom_begin = t;
                next_bottom = t + (uint32_t)(1000 / bot_fps);
            }
        }
        /* 2 ms pacing poll; poll_relax=on: 5 ms */
        svcSleepThread(g.cfg.poll_relax ? 5000000ULL : 2000000ULL);
    }
}

/* ---------------- Encode thread: sliced JPEG -> send ring ------- */
void encode_thread(void *arg) {
    (void)arg;
    int last_sent_quality[2] = {-1, -1};
    int last_sent_half[2] = {-1, -1};
    /* encoder_reuse=on: one cached libjpeg object per screen, re-armed
     * with jslice_reset() (byte-identical output, hosttest-proven);
     * re-opened when the frame size changes (full <-> half res). */
    JsliceEnc *cached[2] = {NULL, NULL};
    int cached_w[2] = {0, 0}, cached_h[2] = {0, 0};
    for (;;) {
        HB(HB_ENC, HBS_ENC_WAIT);
        LightEvent_Wait(&g.job_event);
        /* Shutdown (main signals job_event, then joins this thread
         * before closing the capture source): exit, never start a
         * frame. */
        if (g.shutdown_req) break;
        /* Take the job, mark busy and clear the wakeup in ONE critical
         * section (see capture_thread): otherwise capture could see
         * "not pending, not busy" between these steps and dispatch a
         * second job, or publish one whose wakeup we then clear. */
        LightLock_Lock(&g.job_lock);
        if (!g.job_pending) {            /* spurious wakeup */
            LightEvent_Clear(&g.job_event);
            LightLock_Unlock(&g.job_lock);
            continue;
        }
        struct Job job = g.job;
        g.job_pending = 0;
        g.encode_busy = 1;
        LightEvent_Clear(&g.job_event);
        LightLock_Unlock(&g.job_lock);
        if (g.shutdown_req) break;
        if (launch_quiet_now()) {        /* dispatched just before the window opened */
            discard_job(&job);
            g.encode_busy = 0;
            continue;
        }

        int screen = job.screen;
        int half = job.half;
        int w = capture_frame_width(screen, half);
        int h = capture_frame_height(screen, half);
        int nslices = capture_slice_count(half);
        uint64_t frame_t0 = now_tick();
        uint64_t deadline_ticks = (uint64_t)job.top_interval_ms * 2 * 268112ULL;

        HB(HB_ENC, HBS_ENC_OPEN);
        const int reuse = g.cfg.encoder_reuse;
        JsliceEnc *enc = NULL;
        if (reuse) {
            JsliceEnc **c = &cached[screen];
            if (*c && (cached_w[screen] != w || cached_h[screen] != h ||
                       jslice_reset(*c, job.quality, g.staging,
                                    STAGING_BYTES) != JSLICE_OK)) {
                jslice_close(*c);
                *c = NULL;
            }
            if (!*c) {
                *c = jslice_open_opts(w, h, job.quality, g.staging,
                                      STAGING_BYTES, 0, g.cfg.jpeg_fast);
                cached_w[screen] = w; cached_h[screen] = h;
            }
            enc = *c;
        } else {
            enc = jslice_open_opts(w, h, job.quality, g.staging,
                                   STAGING_BYTES, 0, g.cfg.jpeg_fast);
        }
        int aborted = 0, discard = 0;
        if (!enc) aborted = 1;
        size_t out_len = 0;
        for (int s = 0; s < nslices && !aborted; s++) {
            if (g.shutdown_req) { aborted = 1; break; }
            if (launch_quiet_now()) { discard = 1; break; }   /* hold-off: stop reading now */
            uint64_t t0 = now_tick();
            HB(HB_ENC, HBS_ENC_READ);
            capture_slice_scaled(screen, s, job.counter, half,
                                 g.slice_buf[s & 1]);
            HB(HB_ENC, HBS_ENC_JPEG);
            int rc = jslice_feed(enc, g.slice_buf[s & 1],
                                 capture_slice_lines_h(s, half));
            account_busy(t0);
            if (rc != JSLICE_OK) { aborted = 1; break; }   /* SS3.4.1 */
            if (now_tick() - frame_t0 > deadline_ticks &&
                s < nslices - 1) { aborted = 1; break; }    /* SS3.4.2 */
            svcSleepThread(0);                              /* SS3.5 yield */
        }
        if (!aborted && !discard && enc) {
            uint64_t t0 = now_tick();
            HB(HB_ENC, HBS_ENC_FINISH);
            if (jslice_finish(enc, &out_len) != JSLICE_OK) aborted = 1;
            account_busy(t0);
        }
        if (enc && !reuse) jslice_close(enc);
        if (discard) {                   /* not an abort, not a drop: just never happened */
            discard_job(&job);
            g.encode_busy = 0;
            continue;
        }

        /* enc_ms telemetry (was hard-coded 0 in the Shift 1 STATS
         * line): whole-frame capture+encode wall time per frame. */
        {
            uint32_t frame_ms = (uint32_t)((now_tick() - frame_t0) / 268112ULL);
            LightLock_Lock(&g.stats_lock);
            g.enc_ms_sum += frame_ms;
            g.enc_frames++;
            LightLock_Unlock(&g.stats_lock);
        }

        if (aborted) {
            LightLock_Lock(&g.stats_lock);
            g.aborts_total++;
            LightLock_Unlock(&g.stats_lock);
            note_drop(screen);
            g.encode_busy = 0;
            continue;
        }

        /* Build the 32-byte WCF2 header (PROTOCOL SS2.3; packing
         * lives in wire.c, host-tested) at enqueue time (SS2.2) and
         * enqueue atomically (SS3.3). A scale change is a dimensions
         * change, so it raises CONFIG_CHANGED exactly as a quality
         * change does (amendment SS4 item 3); RES_HALF (bit 3) is
         * set iff this frame is half-res (amendment SS4 item 2). */
        struct WireFrame wf;
        wf.screen = screen;
        wf.counter = job.counter;
        wf.tick_ms = job.tick_ms;
        wf.drop_before = job.drop_before;
        wf.config_changed = g.cfg_changed_pending[screen] ||
            last_sent_quality[screen] != job.quality ||
            last_sent_half[screen] != half;
        wf.quality = job.quality;
        wf.half = half;
        wf.width = w;
        wf.height = h;
        wf.slice_count = nslices;
        wf.payload = g.staging;
        wf.payload_len = (uint32_t)out_len;
        uint8_t hdr[32];
        HB(HB_ENC, HBS_ENC_QUEUE);
        wire_pack_frame_header(hdr, &wf);
        uint32_t plen = wf.payload_len;

        if (ring_enqueue_packet(hdr, 32, g.staging, plen) == 0) {
            g.cfg_changed_pending[screen] = 0;
            last_sent_quality[screen] = job.quality;
            last_sent_half[screen] = half;
            LightLock_Lock(&g.stats_lock);
            g.frames_ok++;
            g.frames_screen[screen & 1]++;
            LightLock_Unlock(&g.stats_lock);
        } else {
            LightLock_Lock(&g.stats_lock);
            g.queue_drops_total++;
            LightLock_Unlock(&g.stats_lock);
            note_drop(screen);                              /* SS5.4 drop */
        }
        g.encode_busy = 0;
    }
    HB(HB_ENC, HBS_ENC_EXIT);
    for (int i = 0; i < 2; i++)
        if (cached[i]) jslice_close(cached[i]);
    g.encode_busy = 0;
}
