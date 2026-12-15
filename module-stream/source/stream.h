/* stream.h -- shared state for the streaming module.
 *
 * Memory accounting (see STREAM-IMPL.md): this build follows the
 * PROTOCOL.md SS3.3 arena table, NOT the ARCHITECTURE.md SS3 map.
 * All buffers below are static, allocated once, never resized; there
 * is no per-frame heap allocation (libjpeg's internal pools are the
 * one exception, bounded by the SS3.3 "encoder workspace" line).
 */
#ifndef STREAM_H
#define STREAM_H

#include <3ds.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "launch.h"

/* ---- PROTOCOL SS3.3 arena sizes ---- */
#define SLICE_BUF_BYTES     38400u    /* 400 x 32 x RGB888 */
#ifdef CAPTURE_COMPACT
#define STAGING_BYTES       65536u   /* bounded JPEG destination */
#define SEND_RING_BYTES     131072u
#else
#define STAGING_BYTES       163840u
#define SEND_RING_BYTES     262144u
#endif
/* Discovery worked at 64 KiB but TCP accept failed with ENOMEM. */
#define SOC_CTX_BYTES       262144u
#define LOG_RING_BYTES      16384u
#define MAX_PAYLOAD         STAGING_BYTES
_Static_assert(SEND_RING_BYTES >= STAGING_BYTES + 32, "packet must fit");

/* ---- config (ARCHITECTURE SS5 keys/defaults) ---- */
struct Config {
    int port;            /* default 39733 */
    int fps_cap;         /* default 30 */
    int jpeg_quality;    /* default 75 (ARCHITECTURE SS5) */
    int screens;         /* 0=top, 1=bottom, 2=both; default 0 (top) */
    int log_on;          /* default on */
    int discovery_on;    /* default on */
    int ladder_variant;  /* enum LadderVariant; default pinned (S5) */
    /* Performance toggles (review pass). Both default OFF so the
     * default build behaves exactly as before; turn on in config.txt
     * only for a hardware A/B run. */
    int encoder_reuse;   /* encoder_reuse=on: keep one libjpeg object per
                          * screen instead of create/destroy per frame */
    int tcp_sndbuf_kb;   /* tcp_sndbuf_kb=N (16..256): SO_SNDBUF on the
                          * viewer socket; 0 = leave the soc default */
    /* Review pass 2 -- all default OFF / unchanged behaviour: */
    int capture_source;  /* capture_source=pattern (default) | fb */
    int fb_method;       /* fb_method=auto (default) | bit31 | vram | gsp */
    int capture_eye;     /* capture_eye=left (default) | right (top, 3D) */
    int fb_select;       /* fb_select=own (default) | bottom */
    int sleep_pause;     /* sleep_pause=on: pause while the lid is shut
                          * (needs ptm:u, i.e. the -ext CXI) */
    int encode_core;     /* encode_core=default (-2) | 0..3 */
    int fb_cache;        /* fb_cache=off (0) | flush (1)  review pass 3 */
    int fb_snapshot;     /* fb_snapshot=off (0) | on (1)  review pass 3 */
    /* Hardware round 1 -- new behaviour defaults OFF / unchanged: */
    int fb_gpu_guard;    /* fb_gpu_guard=on: skip GPU register reads while
                          * PDN says the GPU is in reset (freeze guard) */
    int encode_prio_low; /* encode_prio=low: encoder below the app's
                          * priority (0x3E) so it can never starve it */
    int jpeg_fast;       /* jpeg_fast=on: JDCT_IFAST forward DCT */
    int fb_burst;        /* fb_burst=on: LDM-burst framebuffer reads */
    int cpu_budget_pct;  /* cpu_budget_pct=10..80, default 25 (PROTOCOL) */
    /* Hardware round 2 (freeze on leaving the HB Launcher, still open): */
    int heartbeat;       /* heartbeat=on (default): HB line every 250 ms */
    int poll_relax;      /* poll_relax=on: capture/net threads below the
                          * app (0x3D) and polling 5-50 ms, not 2-10 ms */
    int worker_core;     /* worker_core=default (-2) | 1: capture, encode
                          * and net threads on core 1 (-ext CXI only) */
    int bottom_floor_fps;/* bottom_floor_fps=0..10, default 0 (PROTOCOL:
                          * no bottom frames at R4/R5); with screens=both
                          * the bottom never drops below this rate */
    /* Hardware round 3 (freeze fix in sysinit.c is the default; these
     * put one old start-up behaviour back each, diagnostics only): */
    int legacy_appinit;  /* legacy_appinit=on: aptInit+hidInit like the
                          * old libctru __appInit (APT as an "app") */
    int heap_greedy;     /* heap_greedy=on: grab all free commit like the
                          * old libctru __system_allocateHeaps */
    /* Hardware round 4 (Black 2 would not load; Witness bottom stall): */
    int soc_buffer_kb;   /* soc_buffer_kb=64..256, default 256 (was 512) */
    int send_timeout_ms; /* send_timeout_ms=100..3000, default 250 (PROTOCOL 5.4) */
    int transition_quiet_ms; /* transition_quiet_ms=0..5000, default 0 (off):
                          * a screen change on either screen holds BOTH
                          * screens (no register or pixel reads) this long */
    /* Round 5 (Black 2 boots slowly / hangs with the module running): */
    int module_core;     /* module_core=1 (default: system core) | 0 (old: the app core) */
    int heartbeat_ms;    /* heartbeat_ms=250..5000, default 1000 (was 250) */
    /* Round 7 (Black 2 start-up clash, frame rate): */
    int launch_quiet_ms; /* launch_quiet_ms=0..30000, default 8000 (0 = off):
                          * go fully idle this long after an app starts */
    int cpu_governor;    /* cpu_governor=on (default) | off: off = CPU load
                          * never moves the ladder (drops/latency still do) */
    int ladder_start;    /* ladder_start=0..5, default 2 (PROTOCOL R2) */
    int source_sd;       /* 1 if config.txt was read */
};

/* ---- ladder + governor (PROTOCOL SS5.2; pure logic in governor.*) ---- */
#include "governor.h"

/* ---- heartbeat (hardware round 2) ----
 * Each thread records where it is (a stage code) and bumps its own
 * loop counter; the supervisor writes both as one HB line every
 * 250 ms and flushes at once. After a freeze the last HB line says
 * which threads were still moving and what each was doing. Plain
 * volatile stores: torn reads are impossible for these sizes. */
enum { HB_MAIN = 0, HB_CAP, HB_ENC, HB_NET, HB_SRV, HB_THREADS };
enum {
    HBS_NONE = 0,
    /* capture */ HBS_CAP_IDLE, HBS_CAP_NOCLIENT, HBS_CAP_PAUSED,
                  HBS_CAP_PACE, HBS_CAP_DISPATCH, HBS_CAP_QUIET,
    /* encode */  HBS_ENC_WAIT, HBS_ENC_OPEN, HBS_ENC_READ, HBS_ENC_JPEG,
                  HBS_ENC_FINISH, HBS_ENC_QUEUE, HBS_ENC_EXIT,
    /* net */     HBS_NET_SOCINIT, HBS_NET_PROBE, HBS_NET_ACCEPT,
                  HBS_NET_RECV, HBS_NET_SEND, HBS_NET_IDLE,
                  HBS_NET_SHUTDOWN, HBS_NET_EXIT,
    /* srv */     HBS_SRV_WAIT, HBS_SRV_GOT,
    /* main */    HBS_MAIN_SLEEP, HBS_MAIN_GOV, HBS_MAIN_FLUSH,
    HBS_COUNT
};
#define HB(t, s) do { g.hb_stage[(t)] = (uint8_t)(s); g.hb_count[(t)]++; } while (0)
const char *hb_stage_name(int s);

struct Job {
    int screen;
    uint32_t counter;      /* consumed at capture-begin (SS2.5) */
    uint32_t tick_ms;      /* capture_tick_ms */
    int drop_before;
    int quality;
    int half;              /* 1 = half-res rung (amendment SS3/SS4) */
    int top_interval_ms;   /* for the SS3.4 deadline rule */
};

struct Shared {
    struct Config cfg;
    volatile uint8_t hb_stage[HB_THREADS];
    volatile uint32_t hb_count[HB_THREADS];

    /* static arena (PROTOCOL SS3.3) */
    uint8_t slice_buf[SLICE_BUF_BYTES]; /* synchronous jpeg_write_scanlines */
    uint8_t staging[STAGING_BYTES];
    uint8_t send_ring[SEND_RING_BYTES];
    uint8_t log_ring[LOG_RING_BYTES];

    /* send ring state (byte ring + packet-length queue, SS3.3/SS5.4) */
    LightLock ring_lock;
    uint32_t ring_head, ring_tail, ring_used;
    uint32_t pkt_len[16];
    uint64_t pkt_enq_tick[16];   /* enqueue tick per slot: send latency */
    int pkt_head, pkt_tail, pkt_count;

    /* log ring state */
    LightLock log_lock;
    uint32_t log_head, log_tail, log_used;
    uint32_t log_dropped;            /* records lost, all paths (S6-LOG) */
    uint32_t log_lost_bytes;         /* bytes lost, all paths (S6-LOG) */
    uint64_t log_written_bytes;      /* bytes the SD sink confirmed */
    volatile int log_write_failed;   /* SD log sink died; ring-only now */

    /* session / streaming state */
    volatile int client_connected;
    volatile int shutdown_req;
    volatile int inert;              /* ARCHITECTURE SS7 parked state */
    volatile int net_listening;
    volatile int soc_ready_ms;       /* -1 until soc up */

    /* per-screen counters, consumed at capture-begin (SS2.5) */
    uint32_t counter[2];
    volatile int drop_pending[2];
    volatile int cfg_changed_pending[2];

    /* governor (PROTOCOL SS5.3), supervisor-owned except busy ticks */
    struct GovState gov;
    LightLock stats_lock;
    uint64_t busy_ticks_sub[2];      /* [0]=prev 500ms, [1]=cur 500ms */
    uint64_t stats_busy_ticks;       /* busy ticks since the last STATS */
    uint32_t stats_peak_permille;    /* max trailing-1s cpu_frac x1000 */
    uint32_t frames_ok, frames_dropped;
    uint32_t frames_screen[2];      /* sent frames per screen (STATS top_ok/bot_ok) */
    uint32_t queue_drops_total, aborts_total;
    uint32_t queue_drops_win, aborts_win;   /* trailing-1s, supervisor-kept */
    uint64_t read_ticks_sum;
    uint32_t enc_ms_sum, enc_frames;        /* encode-time telemetry */
    uint32_t send_lat_sum_ms, send_lat_cnt; /* completed sends, cur tick */

    /* encode job handoff: Capture -> Encode */
    LightEvent job_event;
    LightLock job_lock;
    struct Job job;
    volatile int job_pending;
    volatile int encode_busy;

    uint64_t boot_tick;

    /* launch hold-off (round 7): owned by the capture thread's watcher */
    struct LaunchQuiet quiet;

    /* sleep_pause (review pass 2): set by the sleep watch thread */
    volatile int paused;
    uint32_t paused_ms_total;
};

extern struct Shared g;

/* time helpers (main.c) */
uint32_t now_ms(void);
uint64_t now_tick(void);

/* launch hold-off (main.c). launch_poll() is called by the capture
 * thread every loop; launch_quiet_now() is read by every thread. */
void launch_poll(void);
int  launch_quiet_now(void);

/* log (main.c): RAM ring, flushed by Supervisor only (ARCH SS2.1) */
void slogf(const char *fmt, ...);
void log_flush(void);

/* governor current-rung accessors (main.c) */
int gov_top_fps(void);
int gov_quality(void);
int gov_bottom_fps(void);
int gov_half_res(void);              /* current rung's scale (S5) */
const char *gov_label(int idx);      /* current variant's rung label */
void gov_on_connect(void);           /* PROTOCOL SS5.5: start at R2 */

/* encode.c */
void encode_thread(void *arg);
void capture_thread(void *arg);
/* net.c */
void network_thread(void *arg);
int  ring_enqueue_packet(const uint8_t *hdr, uint32_t hdr_len,
                         const uint8_t *payload, uint32_t payload_len);
void ring_clear(void);

#endif
