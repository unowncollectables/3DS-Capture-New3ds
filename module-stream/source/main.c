/* main.c -- Supervisor thread + boot/init + config + log ring + governor.
 *
 * ARCHITECTURE.md: the Supervisor (main thread) owns boot order (SS6.1),
 * config parsing (SS5), the 1 Hz budget tick, ladder decisions, and is
 * the ONLY thread that touches the SD card after init (SS2.1). Logging
 * has no thread: producers format into the RAM ring; the Supervisor
 * flushes it (SS2.1).
 *
 * PROTOCOL.md: the governor is SS5.3 exactly -- evaluation every
 * 500 ms, encode-phase CPU accounting (SS5.3 cpu_frac definition),
 * ladder SS5.2, sessions start at R2 (SS5.5).
 *
 * Safety (DESIGN.md SS0 / ARCHITECTURE SS7): any fatal init failure
 * logs SELFTEST result=INERT and parks forever. This file never calls
 * exit/abort paths; main() ends in the park/supervise loop.
 */
#include "stream.h"
#include "prio.h"
#include "fbsrc.h"
#include "capture.h"
#include "fbconv.h"
#include "sysinit.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>

struct Shared g;
/* RUNGS[] lives in governor.c (pure logic, host-testable). */

#define TICKS_PER_MS 268112ULL
uint64_t now_tick(void) { return svcGetSystemTick(); }
uint32_t now_ms(void) {
    return (uint32_t)((svcGetSystemTick() - g.boot_tick) / TICKS_PER_MS);
}

/* ---------------- heartbeat names (stream.h) ---------------- */
const char *hb_stage_name(int s) {
    static const char *const n[HBS_COUNT] = {
        "-", "idle", "noclient", "paused", "pace", "dispatch", "quiet",
        "wait", "open", "read", "jpeg", "finish", "queue", "exit",
        "socinit", "probe", "accept", "recv", "send", "idle", "shutdown", "exit",
        "wait", "got",
        "sleep", "gov", "flush",
    };
    return (s >= 0 && s < HBS_COUNT) ? n[s] : "?";
}

/* ---------------- log ring ---------------- */
static FILE *log_file = NULL;

void slogf(const char *fmt, ...) {
    char line[512];   /* was 256: the CONFIG line outgrew it (cut at "fb_snapshot=of") */
    va_list ap; va_start(ap, fmt);
    int n = vsnprintf(line, sizeof(line) - 2, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof(line) - 2) n = (int)sizeof(line) - 2;
    line[n++] = '\n'; line[n] = 0;
    LightLock_Lock(&g.log_lock);
    if ((uint32_t)n > LOG_RING_BYTES - g.log_used) {
        /* Rejected at enqueue: the record and its bytes are lost
         * here, and are counted here (S6-LOG, F-LOG-1 L1). */
        g.log_dropped++;
        g.log_lost_bytes += (uint32_t)n;
    } else {
        for (int i = 0; i < n; i++) {
            g.log_ring[g.log_head] = (uint8_t)line[i];
            g.log_head = (g.log_head + 1) % LOG_RING_BYTES;
        }
        g.log_used += (uint32_t)n;
    }
    LightLock_Unlock(&g.log_lock);
}

/* S6-LOG (F-LOG-1 closure): records lost in a byte range of ring
 * payload. A record counts as lost exactly when its terminating
 * '\n' is among the lost bytes: that is the moment the record can
 * never be reassembled in the file. A trailing fragment whose '\n'
 * survives in the ring is byte loss only (counted by the caller in
 * log_lost_bytes), not record loss -- counting it would double-count
 * the record, whose remainder is still ring-resident. A range that
 * starts mid-record counts that record once, via its '\n'. */
static uint32_t log_records_in(const uint8_t *p, uint32_t len) {
    uint32_t rec = 0;
    for (uint32_t i = 0; i < len; i++) if (p[i] == '\n') rec++;
    return rec;
}

void log_flush(void) {
    if (!log_file) return;
    static uint8_t drain[4096];
    int write_failed = 0;
    uint32_t flush_records_lost = 0, flush_bytes_lost = 0;
    for (;;) {
        /* Peek: copy the next chunk WITHOUT advancing the ring.
         * The ring is only ever advanced by bytes whose fate is
         * known (written, or counted lost below) -- never before
         * the write, which was the F-LOG-1 defect. */
        LightLock_Lock(&g.log_lock);
        uint32_t chunk = g.log_used;
        if (chunk > sizeof(drain)) chunk = sizeof(drain);
        for (uint32_t i = 0; i < chunk; i++)
            drain[i] = g.log_ring[(g.log_tail + i) % LOG_RING_BYTES];
        LightLock_Unlock(&g.log_lock);
        if (!chunk) break;
        size_t w = fwrite(drain, 1, chunk, log_file);
        if (w > chunk) w = chunk;   /* never trust a sink past chunk */
        LightLock_Lock(&g.log_lock);
        /* Commit exactly the written prefix. */
        g.log_tail = (g.log_tail + (uint32_t)w) % LOG_RING_BYTES;
        g.log_used -= (uint32_t)w;
        g.log_written_bytes += (uint64_t)w;
        if (w < chunk) {
            /* Short/failed write: count the remainder (records +
             * bytes) BEFORE discarding it, so no byte leaves the
             * ring unaccounted (F-LOG-1 L2/L3). */
            uint32_t rem = chunk - (uint32_t)w;
            uint32_t rec = log_records_in(drain + w, rem);
            g.log_tail = (g.log_tail + rem) % LOG_RING_BYTES;
            g.log_used -= rem;
            g.log_dropped += rec;
            g.log_lost_bytes += rem;
            flush_records_lost += rec;
            flush_bytes_lost += rem;
        }
        LightLock_Unlock(&g.log_lock);
        if (w < chunk) { write_failed = 1; break; }
    }
    /* The log file is unbuffered (setvbuf _IONBF at open), so a
     * successful fwrite has already handed every counted byte to
     * the FS layer: an fflush error here strands zero bytes and
     * accounts zero lost bytes (F-LOG-1 L4, closed by construction). */
    if (!write_failed && fflush(log_file) != 0) write_failed = 1;
    if (write_failed) {
        /* SD pulled / media error: drop the handle and stop trying.
         * Logging continues into the RAM ring only (producers never
         * block on the sink); the module degrades, never dies, on a
         * dead log file. Flag kept in g for the record. */
        fclose(log_file);
        log_file = NULL;
        g.log_write_failed = 1;
        if (flush_bytes_lost) {
            /* Ring-resident record of the loss (the sink is dead;
             * the counters + this line are the evidence, and STATS
             * carries the totals while a sink lives). */
            slogf("3DSCAP LOGLOSS source=flush records=%lu bytes=%lu "
                  "total_dropped=%lu total_lost_bytes=%lu",
                  (unsigned long)flush_records_lost,
                  (unsigned long)flush_bytes_lost,
                  (unsigned long)g.log_dropped,
                  (unsigned long)g.log_lost_bytes);
        }
    }
}

/* ---------------- config (ARCHITECTURE SS5) ---------------- */
/* Hardened Shift 2 (lane B3) against lane B2's findings F1-F8
 * (lanes/s2-config/CONFIG-TESTS.md):
 *  - F1: the whole file is read up to CONFIG_READ_CAP bytes; a longer
 *    file yields one warn (reason=file-truncated) and only complete
 *    lines are parsed -- a value straddling the cap is never silently
 *    altered, and no key past the cap vanishes without a trace.
 *  - F2/F7: numbers parse strictly (parse_int_strict): the whole
 *    value must be the number; trailing garbage -> warn + keep the
 *    previous/default value. Overflow is a defined bad value on
 *    every libc (no atoi, whose overflow is UB).
 *  - F3: the warn store keeps the first CONFIG_WARN_KEEP real
 *    warnings; if more arrive, warn_finish() appends one
 *    suppressed-count summary line -- real warnings are never
 *    dropped silently.
 *  - F4: line numbers are real file lines, blank lines included
 *    (manual line scan, no strtok_r collapsing).
 *  - F5: a leading UTF-8 BOM is skipped.
 *  - F6: a bad value never clobbers an earlier good one, for every
 *    key including screens (last GOOD value wins).
 *  - F8: an embedded NUL yields one warn (reason=embedded-nul); the
 *    bytes before it still parse normally.
 *  - A read error after a successful open (file vanished / media
 *    pulled between open and read) yields one warn
 *    (reason=read-error) and defaults -- degradation, never death. */
#define CONFIG_READ_CAP 16384
#define CONFIG_WARN_KEEP 16

static char warn_lines[CONFIG_WARN_KEEP + 1][192];
static int warn_count = 0;      /* stored lines, incl. summary slot */
static int warn_suppressed = 0; /* real warnings beyond the store */
static void warnf(int lineno, const char *key, const char *reason) {
    if (warn_count < CONFIG_WARN_KEEP) {
        snprintf(warn_lines[warn_count++], 192,
                 "3DSCAP CONFIG warn line=%d key=%s reason=%s",
                 lineno, key, reason);
    } else {
        warn_suppressed++;
    }
}
static void warn_finish(void) {
    if (warn_suppressed > 0)
        snprintf(warn_lines[warn_count++], 192,
                 "3DSCAP CONFIG warn line=0 key=* reason=suppressed count=%d",
                 warn_suppressed);
}

/* Strict integer: optional sign, at least one digit, then nothing
 * but blanks. Accumulation is range-checked digit by digit, so an
 * over-range value is a clean failure, never UB. Returns 1 and
 * stores the value on success. */
static int parse_int_strict(const char *s, long *out) {
    int neg = 0, ndigits = 0, tail = 0;
    unsigned long acc = 0;
    if (*s == '+' || *s == '-') { neg = (*s == '-'); s++; }
    for (; *s; s++) {
        char ch = *s;
        if (ch >= '0' && ch <= '9') {
            unsigned dgt = (unsigned)(ch - '0');
            if (tail) return 0;
            if (acc > (2147483647UL - dgt) / 10UL) return 0; /* int range */
            acc = acc * 10UL + dgt;
            ndigits++;
        } else if (ch == ' ' || ch == '\t') {
            tail = 1;
        } else {
            return 0;
        }
    }
    if (!ndigits) return 0;
    *out = neg ? -(long)acc : (long)acc;
    return 1;
}

static void config_defaults(struct Config *c) {
    c->port = 39733; c->fps_cap = 30; c->jpeg_quality = 75;
    c->screens = 0; c->log_on = 1; c->discovery_on = 1; c->source_sd = 0;
    c->ladder_variant = LADDER_PINNED;
    c->encoder_reuse = 0; c->tcp_sndbuf_kb = 0;
    c->capture_source = CAPTURE_SOURCE_PATTERN; c->fb_method = FBM_AUTO;
    c->capture_eye = 0; c->fb_select = FBSEL_OWN;
    c->sleep_pause = 0; c->encode_core = -2;
    c->fb_cache = 0; c->fb_snapshot = 0;
    c->fb_gpu_guard = 0; c->encode_prio_low = 1; c->jpeg_fast = 0;   /* encode_prio low by default since round 5 */
    c->fb_burst = 0; c->cpu_budget_pct = 25;
    c->heartbeat = 1; c->poll_relax = 1; c->worker_core = -2;   /* poll_relax on by default since round 5 */
    c->bottom_floor_fps = 5;   /* was 0 (2 in the examples): the bottom view stalled in Witness */
    c->legacy_appinit = 0; c->heap_greedy = 0;
    c->soc_buffer_kb = SOC_CTX_BYTES / 1024; c->send_timeout_ms = 250; c->transition_quiet_ms = 2000;
    c->module_core = 1; c->heartbeat_ms = 1000;
    c->launch_quiet_ms = 8000;   /* round 7: idle this long after an app starts */
    c->cpu_governor = 1; c->ladder_start = 2;
}

static void config_load(struct Config *c) {
    config_defaults(c);
    FILE *f = fopen("sdmc:/3ds-capture/config.txt", "r");
    if (!f) return;                    /* absent -> defaults (SS5) */
    static char buf[CONFIG_READ_CAP];
    size_t len = fread(buf, 1, sizeof(buf) - 1, f);
    int read_err = ferror(f) != 0;
    int truncated = 0;
    if (!read_err && len == sizeof(buf) - 1)
        truncated = fgetc(f) != EOF;   /* file continues past the cap */
    fclose(f);
    c->source_sd = 1;
    if (read_err) {
        warnf(0, "?", "read-error");
        warn_finish();
        return;
    }
    /* F8: an embedded NUL ends C-string parsing; warn, don't hide it.
     * Bytes before the first NUL still parse normally. */
    int nul_line = 1;
    for (size_t i = 0; i < len; i++) {
        if (buf[i] == 0) { warnf(nul_line, "?", "embedded-nul"); len = i; break; }
        if (buf[i] == '\n') nul_line++;
    }
    /* F1: on truncation, parse only up to the last complete line;
     * the straddling line is ignored whole, never half-read. */
    size_t end = len;
    if (truncated) {
        end = 0;
        for (size_t i = 0; i < len; i++)
            if (buf[i] == '\n') end = i + 1;
        warnf(0, "?", "file-truncated");
    }
    buf[end] = 0;
    /* F5: skip a UTF-8 BOM so it cannot glue itself to the first key. */
    size_t pos = 0;
    if (end >= 3 && (unsigned char)buf[0] == 0xEF &&
        (unsigned char)buf[1] == 0xBB && (unsigned char)buf[2] == 0xBF)
        pos = 3;
    /* F4: manual line scan -- every '\n' advances the real line
     * number, blank lines included. */
    int lineno = 0;
    while (pos < end) {
        lineno++;
        size_t ls = pos;
        while (pos < end && buf[pos] != '\n') pos++;
        if (pos < end) buf[pos++] = 0;   /* terminate line at its '\n' */
        char *line = buf + ls;
        char *hash = strchr(line, '#');
        if (hash) *hash = 0;
        /* A '\r' ends the meaningful part of a line (CRLF files; a
         * CR-only file is one line whose first pair wins and the
         * rest is that pair's value tail -- pre-hardening behaviour,
         * pinned by lane B2's cr_only_endings case). */
        char *cr = strchr(line, '\r');
        if (cr) *cr = 0;
        while (*line == ' ' || *line == '\t') line++;
        char *lend = line + strlen(line);
        while (lend > line && (lend[-1] == ' ' || lend[-1] == '\t')) *--lend = 0;
        if (!*line) continue;
        char *eq = strchr(line, '=');
        if (!eq) { warnf(lineno, "?", "malformed"); continue; }
        *eq = 0;
        char *key = line, *val = eq + 1;
        while (*val == ' ' || *val == '\t') val++;
        char *ke = key + strlen(key);
        while (ke > key && (ke[-1] == ' ' || ke[-1] == '\t')) *--ke = 0;
        long v;
        if (!strcasecmp(key, "port")) {
            if (parse_int_strict(val, &v) && v >= 1024 && v <= 65535)
                c->port = (int)v;
            else warnf(lineno, "port", "bad-value");
        } else if (!strcasecmp(key, "fps_cap")) {
            if (!parse_int_strict(val, &v)) warnf(lineno, "fps_cap", "bad-value");
            else if (v >= 1 && v <= 30) c->fps_cap = (int)v;
            else if (v > 30) c->fps_cap = 30;
            else warnf(lineno, "fps_cap", "bad-value");
        } else if (!strcasecmp(key, "jpeg_quality")) {
            if (parse_int_strict(val, &v) && v >= 40 && v <= 95)
                c->jpeg_quality = (int)v;
            else warnf(lineno, "jpeg_quality", "bad-value");
        } else if (!strcasecmp(key, "screens")) {
            if (!strcasecmp(val, "top")) c->screens = 0;
            else if (!strcasecmp(val, "bottom")) c->screens = 1;
            else if (!strcasecmp(val, "both")) c->screens = 2;
            else warnf(lineno, "screens", "bad-value");  /* F6: keep good */
        } else if (!strcasecmp(key, "log")) {
            if (!strcasecmp(val, "on")) c->log_on = 1;
            else if (!strcasecmp(val, "off")) c->log_on = 0;
            else warnf(lineno, "log", "bad-value");
        } else if (!strcasecmp(key, "discovery")) {
            if (!strcasecmp(val, "on")) c->discovery_on = 1;
            else if (!strcasecmp(val, "off")) c->discovery_on = 0;
            else warnf(lineno, "discovery", "bad-value");
        } else if (!strcasecmp(key, "ladder_variant")) {
            /* Shift 5: pinned (default, the adopted ladder) |
             * halfres_a (amendment Q1(a)) | halfres_b (Q1(b)).
             * Bad value -> warn + keep previous/default (F6). */
            int var;
            if (gov_parse_variant(val, &var)) c->ladder_variant = var;
            else warnf(lineno, "ladder_variant", "bad-value");
        } else if (!strcasecmp(key, "encoder_reuse")) {
            if (!strcasecmp(val, "on")) c->encoder_reuse = 1;
            else if (!strcasecmp(val, "off")) c->encoder_reuse = 0;
            else warnf(lineno, "encoder_reuse", "bad-value");
        } else if (!strcasecmp(key, "tcp_sndbuf_kb")) {
            if (parse_int_strict(val, &v) && (v == 0 || (v >= 16 && v <= 256)))
                c->tcp_sndbuf_kb = (int)v;
            else warnf(lineno, "tcp_sndbuf_kb", "bad-value");
        } else if (!strcasecmp(key, "capture_source")) {
            if (!strcasecmp(val, "pattern")) c->capture_source = CAPTURE_SOURCE_PATTERN;
            else if (!strcasecmp(val, "fb")) c->capture_source = CAPTURE_SOURCE_FB;
            else warnf(lineno, "capture_source", "bad-value");
        } else if (!strcasecmp(key, "fb_method")) {
            if (!strcasecmp(val, "auto")) c->fb_method = FBM_AUTO;
            else if (!strcasecmp(val, "bit31")) c->fb_method = FBM_BIT31;
            else if (!strcasecmp(val, "vram")) c->fb_method = FBM_VRAM;
            else if (!strcasecmp(val, "gsp")) c->fb_method = FBM_GSP;
            else warnf(lineno, "fb_method", "bad-value");
        } else if (!strcasecmp(key, "capture_eye")) {
            if (!strcasecmp(val, "left")) c->capture_eye = 0;
            else if (!strcasecmp(val, "right")) c->capture_eye = 1;
            else warnf(lineno, "capture_eye", "bad-value");
        } else if (!strcasecmp(key, "fb_select")) {
            if (!strcasecmp(val, "own")) c->fb_select = FBSEL_OWN;
            else if (!strcasecmp(val, "bottom")) c->fb_select = FBSEL_BOTTOM;
            else warnf(lineno, "fb_select", "bad-value");
        } else if (!strcasecmp(key, "sleep_pause")) {
            if (!strcasecmp(val, "on")) c->sleep_pause = 1;
            else if (!strcasecmp(val, "off")) c->sleep_pause = 0;
            else warnf(lineno, "sleep_pause", "bad-value");
        } else if (!strcasecmp(key, "encode_core")) {
            if (!strcasecmp(val, "default")) c->encode_core = -2;
            else if (parse_int_strict(val, &v) && v >= 0 && v <= 3) c->encode_core = (int)v;
            else warnf(lineno, "encode_core", "bad-value");
        } else if (!strcasecmp(key, "fb_cache")) {
            if (!strcasecmp(val, "off")) c->fb_cache = 0;
            else if (!strcasecmp(val, "flush")) c->fb_cache = 1;
            else warnf(lineno, "fb_cache", "bad-value");
        } else if (!strcasecmp(key, "fb_snapshot")) {
            if (!strcasecmp(val, "off")) c->fb_snapshot = 0;
            else if (!strcasecmp(val, "on")) c->fb_snapshot = 1;
            else warnf(lineno, "fb_snapshot", "bad-value");
        } else if (!strcasecmp(key, "fb_gpu_guard")) {
            if (!strcasecmp(val, "off")) c->fb_gpu_guard = 0;
            else if (!strcasecmp(val, "on")) c->fb_gpu_guard = 1;
            else warnf(lineno, "fb_gpu_guard", "bad-value");
        } else if (!strcasecmp(key, "encode_prio")) {
            if (!strcasecmp(val, "normal")) c->encode_prio_low = 0;
            else if (!strcasecmp(val, "low")) c->encode_prio_low = 1;
            else warnf(lineno, "encode_prio", "bad-value");
        } else if (!strcasecmp(key, "jpeg_fast")) {
            if (!strcasecmp(val, "off")) c->jpeg_fast = 0;
            else if (!strcasecmp(val, "on")) c->jpeg_fast = 1;
            else warnf(lineno, "jpeg_fast", "bad-value");
        } else if (!strcasecmp(key, "fb_burst")) {
            if (!strcasecmp(val, "off")) c->fb_burst = 0;
            else if (!strcasecmp(val, "on")) c->fb_burst = 1;
            else warnf(lineno, "fb_burst", "bad-value");
        } else if (!strcasecmp(key, "cpu_budget_pct")) {
            if (parse_int_strict(val, &v) && v >= 10 && v <= 80)
                c->cpu_budget_pct = (int)v;
            else warnf(lineno, "cpu_budget_pct", "bad-value");
        } else if (!strcasecmp(key, "heartbeat")) {
            if (!strcasecmp(val, "on")) c->heartbeat = 1;
            else if (!strcasecmp(val, "off")) c->heartbeat = 0;
            else warnf(lineno, "heartbeat", "bad-value");
        } else if (!strcasecmp(key, "poll_relax")) {
            if (!strcasecmp(val, "off")) c->poll_relax = 0;
            else if (!strcasecmp(val, "on")) c->poll_relax = 1;
            else warnf(lineno, "poll_relax", "bad-value");
        } else if (!strcasecmp(key, "worker_core")) {
            if (!strcasecmp(val, "default")) c->worker_core = -2;
            else if (parse_int_strict(val, &v) && v == 1) c->worker_core = 1;
            else warnf(lineno, "worker_core", "bad-value");
        } else if (!strcasecmp(key, "bottom_floor_fps")) {
            if (parse_int_strict(val, &v) && v >= 0 && v <= 10)
                c->bottom_floor_fps = (int)v;
            else warnf(lineno, "bottom_floor_fps", "bad-value");
        } else if (!strcasecmp(key, "module_core")) {
            if (parse_int_strict(val, &v) && (v == 0 || v == 1))
                c->module_core = (int)v;
            else warnf(lineno, "module_core", "bad-value");
        } else if (!strcasecmp(key, "heartbeat_ms")) {
            if (parse_int_strict(val, &v) && v >= 250 && v <= 5000)
                c->heartbeat_ms = (int)v;
            else warnf(lineno, "heartbeat_ms", "bad-value");
        } else if (!strcasecmp(key, "launch_quiet_ms")) {
            if (parse_int_strict(val, &v) && v >= 0 && v <= (long)LAUNCH_QUIET_MAX_MS)
                c->launch_quiet_ms = (int)v;
            else warnf(lineno, "launch_quiet_ms", "bad-value");
        } else if (!strcasecmp(key, "cpu_governor")) {
            if (!strcasecmp(val, "on")) c->cpu_governor = 1;
            else if (!strcasecmp(val, "off")) c->cpu_governor = 0;
            else warnf(lineno, "cpu_governor", "bad-value");
        } else if (!strcasecmp(key, "ladder_start")) {
            if (parse_int_strict(val, &v) && v >= 0 && v <= 5)
                c->ladder_start = (int)v;
            else warnf(lineno, "ladder_start", "bad-value");
        } else if (!strcasecmp(key, "soc_buffer_kb")) {
            if (parse_int_strict(val, &v) && v >= 64 && v <= (long)(SOC_CTX_BYTES / 1024) && (v % 4) == 0)
                c->soc_buffer_kb = (int)v;
            else warnf(lineno, "soc_buffer_kb", "bad-value");
        } else if (!strcasecmp(key, "send_timeout_ms")) {
            if (parse_int_strict(val, &v) && v >= 100 && v <= 3000)
                c->send_timeout_ms = (int)v;
            else warnf(lineno, "send_timeout_ms", "bad-value");
        } else if (!strcasecmp(key, "transition_quiet_ms")) {
            if (parse_int_strict(val, &v) && v >= 0 && v <= 5000)
                c->transition_quiet_ms = (int)v;
            else warnf(lineno, "transition_quiet_ms", "bad-value");
        } else if (!strcasecmp(key, "legacy_appinit")) {
            if (!strcasecmp(val, "off")) c->legacy_appinit = 0;
            else if (!strcasecmp(val, "on")) c->legacy_appinit = 1;
            else warnf(lineno, "legacy_appinit", "bad-value");
        } else if (!strcasecmp(key, "heap_greedy")) {
            if (!strcasecmp(val, "off")) c->heap_greedy = 0;
            else if (!strcasecmp(val, "on")) c->heap_greedy = 1;
            else warnf(lineno, "heap_greedy", "bad-value");
        } else {
            warnf(lineno, key, "unknown-key");
        }
    }
    warn_finish();
}

/* ---------------- governor (PROTOCOL SS5.3) ----------------
 * Decision logic is pure and host-tested in governor.c; this section
 * only MEASURES the real signals and feeds them, trailing-1 s:
 *  - cpu_frac: encode thread accumulates busy ticks into
 *    busy_ticks_sub[1] (current 500 ms); each tick the supervisor
 *    sums [0]+[1] (the trailing 1000 ms), then rotates [1] -> [0].
 *    (Shift 1 bug fixed: the encoder wrote only sub[0] while the
 *    supervisor alternately cleared both, halving cpu_frac.)
 *  - queue_drops / aborts: per-tick deltas summed over two ticks.
 *  - send latency: net.c accumulates enqueue->sent time of completed
 *    packets; per-tick sums/counts summed over two ticks.
 *  - backlog: live send-ring occupancy (queue depth).
 */
int gov_top_fps(void)   { return gov_current(&g.gov)->top_fps; }
int gov_quality(void)   { return gov_current(&g.gov)->quality; }
int gov_bottom_fps(void) {
    return gov_bottom_fps_for(gov_current(&g.gov), g.cfg.screens,
                              g.cfg.bottom_floor_fps);
}
int gov_half_res(void)  { return gov_current(&g.gov)->half; }
const char *gov_label(int idx) { return gov_rung_label(g.gov.variant, idx); }
void gov_on_connect(void) {
    /* Built on the side and swapped in under stats_lock: this runs on
     * the network thread while the supervisor may be mid
     * gov_state_tick(), and the old in-place init briefly exposed a
     * half-initialised rung to the capture/encode threads. */
    struct GovState fresh;
    gov_state_init_variant(&fresh, g.cfg.fps_cap, g.cfg.jpeg_quality,
                           g.cfg.ladder_variant);      /* SS5.5 R2 */
    gov_set_cpu_budget(&fresh, g.cfg.cpu_budget_pct);
    fresh.cpu_enabled = g.cfg.cpu_governor;
    gov_set_start_rung(&fresh, g.cfg.ladder_start);
    LightLock_Lock(&g.stats_lock);
    g.gov = fresh;
    LightLock_Unlock(&g.stats_lock);
    g.cfg_changed_pending[0] = 1;
    g.cfg_changed_pending[1] = 1;
}

static uint32_t gov_qd_total_prev = 0, gov_ab_total_prev = 0;
static uint32_t gov_qd_tick_prev = 0, gov_ab_tick_prev = 0;
static uint32_t gov_lat_sum_prev = 0, gov_lat_cnt_prev = 0;

static void governor_tick_500ms(void) {
    LightLock_Lock(&g.stats_lock);
    uint64_t busy = g.busy_ticks_sub[0] + g.busy_ticks_sub[1];
    /* The bucket being retired is exactly the last 500 ms: add it to
     * the STATS window total, so STATS covers its whole window. */
    g.stats_busy_ticks += g.busy_ticks_sub[1];
    {
        uint32_t pm = (uint32_t)(busy / TICKS_PER_MS);   /* ms per 1 s */
        if (pm > g.stats_peak_permille) g.stats_peak_permille = pm;
    }
    g.busy_ticks_sub[0] = g.busy_ticks_sub[1];
    g.busy_ticks_sub[1] = 0;
    uint32_t lat_sum = g.send_lat_sum_ms, lat_cnt = g.send_lat_cnt;
    g.send_lat_sum_ms = 0; g.send_lat_cnt = 0;
    LightLock_Unlock(&g.stats_lock);
    double cpu_frac = (double)busy / (double)TICKS_PER_MS / 1000.0;

    LightLock_Lock(&g.ring_lock);
    uint32_t used = g.ring_used;
    LightLock_Unlock(&g.ring_lock);

    uint32_t qd_tick = g.queue_drops_total - gov_qd_total_prev;
    uint32_t ab_tick = g.aborts_total - gov_ab_total_prev;
    gov_qd_total_prev = g.queue_drops_total;
    gov_ab_total_prev = g.aborts_total;

    struct GovInputs in;
    in.cpu_frac = cpu_frac;
    in.backlog = (double)used / (double)SEND_RING_BYTES;
    in.queue_drops = qd_tick + gov_qd_tick_prev;      /* trailing 1 s */
    in.aborts = ab_tick + gov_ab_tick_prev;           /* trailing 1 s */
    uint32_t lat_tot = lat_sum + gov_lat_sum_prev;
    uint32_t lat_n = lat_cnt + gov_lat_cnt_prev;
    in.send_lat_avg_ms = lat_n ? lat_tot / lat_n : 0;
    gov_qd_tick_prev = qd_tick; gov_ab_tick_prev = ab_tick;
    gov_lat_sum_prev = lat_sum; gov_lat_cnt_prev = lat_cnt;
    g.queue_drops_win = in.queue_drops;
    g.aborts_win = in.aborts;

    struct GovEvent ev;
    LightLock_Lock(&g.stats_lock);       /* vs gov_on_connect() */
    int stepped = gov_state_tick(&g.gov, &in, &ev);
    LightLock_Unlock(&g.stats_lock);
    if (stepped) {
        g.cfg_changed_pending[0] = 1;
        g.cfg_changed_pending[1] = 1;
        /* Labels are "R0".."R5" under the pinned variant, so this
         * line is byte-identical to the pre-variant log there. */
        slogf("3DSCAP LADDER from=%s to=%s reason=%s class=%s",
              gov_label(ev.from), gov_label(ev.to),
              ev.reason, ev.hard ? "hard" : "soft");
    }
}

/* ---------------- park (ARCHITECTURE SS7) ---------------- */
static void park_inert(void) {
    for (;;) svcSleepThread(1000000000ULL);
}

/* ---------------- shutdown watch (S4-MOD2) ----------------
 * PM publishes srv notification 0x100 to a process it is politely
 * terminating (TerminateTitle / TerminateProcess); the process is
 * expected to exit on its own before PM's timeout, after which it is
 * force-killed (lanes/s4-b-mechanism/MECHANISM.md SS7(a)). Nothing in
 * libctru receives that notification by default, so this one
 * dedicated thread blocks on srvReceiveNotification and is the sole
 * producer of g.shutdown_req: on 0x100 it sets the flag and exits.
 * Every consumer of the flag (supervisor, network, encode) already
 * exists; any other notification is ignored and the watch resumes. */
static void shutdown_watch_thread(void *arg) {
    (void)arg;
    for (;;) {
        u32 notId = 0;
        HB(HB_SRV, HBS_SRV_WAIT);
        if (R_FAILED(srvReceiveNotification(&notId))) {
            /* Should not happen after a successful srvInit; sleep
             * briefly rather than spin, and keep watching. */
            svcSleepThread(100000000ULL);   /* 100 ms */
            continue;
        }
        HB(HB_SRV, HBS_SRV_GOT);
        /* Every notification is evidence (round 2): anything the
         * system publishes to us around an app exit shows up here. */
        slogf("3DSCAP SRV notification id=0x%03lX", (unsigned long)notId);
        if (notId == 0x100) {
            g.shutdown_req = 1;
            return;
        }
    }
}

/* ---------------- sleep watch (review pass 2, sleep_pause=on) -----
 * The streamer is RunnableOnSleep, so without this it keeps encoding
 * with the lid shut. A sysmodule cannot cheaply take part in PTM's
 * sleep handshake (subscribing to the 0x101.. sleep notifications
 * obliges the subscriber to reply/ack through ptm:sysm, or sleep is
 * held up), so this polls the read-only ptm:u GetShellState instead:
 * lid shut -> g.paused (capture starts no new frames); lid open ->
 * resume. Needs ptm:u in the exheader (the -ext CXI); on the default
 * CXI ptmuInit fails, which is logged and the watch simply ends. */
static void sleep_watch_thread(void *arg) {
    (void)arg;
    Result r = ptmuInit();
    if (R_FAILED(r)) {
        slogf("3DSCAP SLEEP watch=off reason=ptm-unavailable code=0x%08lX", (unsigned long)r);
        return;
    }
    slogf("3DSCAP SLEEP watch=on source=ptm:u-shell poll_ms=250");
    uint32_t since = 0;
    int errors = 0;
    while (!g.shutdown_req) {
        u8 open = 1;
        r = PTMU_GetShellState(&open);
        if (R_FAILED(r)) {
            if (++errors == 1)
                slogf("3DSCAP SLEEP poll-error code=0x%08lX", (unsigned long)r);
            if (errors >= 20) {          /* ~5 s of errors: give up, unpause */
                g.paused = 0;
                slogf("3DSCAP SLEEP watch=off reason=poll-errors");
                break;
            }
        } else {
            errors = 0;
            int shut = open ? 0 : 1;
            if (shut && !g.paused) {
                since = now_ms();
                g.paused = 1;
                slogf("3DSCAP SLEEP state=paused reason=lid-closed");
            } else if (!shut && g.paused) {
                uint32_t d = now_ms() - since;
                g.paused_ms_total += d;
                g.paused = 0;
                slogf("3DSCAP SLEEP state=resumed paused_ms=%lu", (unsigned long)d);
            }
        }
        svcSleepThread(250000000ULL);   /* 250 ms */
    }
    ptmuExit();
}

/* ---------------- launch hold-off (round 7) ----------------
 * Run by the capture thread (it already wakes every 2-50 ms, with or
 * without a viewer). Samples the APPLICATION memory region every
 * LAUNCH_POLL_MS; "no app -> app" starts a quiet window of
 * launch_quiet_ms. While the window is open every thread stands down
 * (see capture_thread, encode_thread, network_thread and the
 * supervisor loop): no framebuffer reads, no encoding, slow network
 * polling, no heartbeat writes. Continue sampling every 100 ms during
 * the hold so a second launch gets a full window of its own. No
 * GSP, no vblank, no GPU register. */
static struct LaunchWatch s_lwatch;
static uint32_t s_lnext_poll;
static int s_lfail_logged, s_llines;
#define LAUNCH_LOG_MAX 40

static int appmem_used(uint32_t *out) {
    s64 v = 0;
    if (R_FAILED(svcGetSystemInfo(&v, 0, MEMREGION_APPLICATION)) || v < 0) return 0;
    *out = (uint32_t)v;
    return 1;
}

int launch_quiet_now(void) {
    return launch_quiet_active(&g.quiet, now_ms());
}

void launch_poll(void) {
    if (g.cfg.launch_quiet_ms <= 0) return;
    uint32_t t = now_ms();
    uint32_t used = 0;
    int ended = launch_quiet_take_end(&g.quiet, t);
    if (!ended && (int32_t)(t - s_lnext_poll) < 0) return;
    s_lnext_poll = t + LAUNCH_POLL_MS;
    if (!appmem_used(&used)) {
        if (!s_lfail_logged) {
            s_lfail_logged = 1;
            slogf("3DSCAP QUIET watch=off reason=appmem-unreadable");
        }
        return;
    }
    /* Used bytes alone cannot distinguish a small game from a small
     * application region. Record the actual limit at both edges. */
    if (ended)
        slogf("3DSCAP QUIET end t=%lu app_used=%lu app_limit=%lu", (unsigned long)t,
              (unsigned long)used, (unsigned long)osGetMemRegionSize(MEMREGION_APPLICATION));
    int primed = s_lwatch.primed;
    int ev = launch_watch_step(&s_lwatch, used);
    if (!primed)
        slogf("3DSCAP QUIET watch=on signal=app-memory app_used=%lu app_up=%d launch_quiet_ms=%d",
              (unsigned long)used, s_lwatch.app_up, g.cfg.launch_quiet_ms);
    if (ev == LAUNCH_EV_APP_UP) {
        if (launch_quiet_begin(&g.quiet, t, (uint32_t)g.cfg.launch_quiet_ms)) {
            capture_launch_quiet((uint32_t)g.cfg.launch_quiet_ms);
            slogf("3DSCAP QUIET begin t=%lu why=app-start app_used=%lu ms=%d app_limit=%lu",
                  (unsigned long)t, (unsigned long)used, g.cfg.launch_quiet_ms,
                  (unsigned long)osGetMemRegionSize(MEMREGION_APPLICATION));
        }
    } else if (ev == LAUNCH_EV_APP_DOWN && s_llines < LAUNCH_LOG_MAX) {
        s_llines++;
        slogf("3DSCAP QUIET app-exit t=%lu app_used=%lu app_limit=%lu", (unsigned long)t,
              (unsigned long)used, (unsigned long)osGetMemRegionSize(MEMREGION_APPLICATION));
    }
}

/* The governor keeps no score while the module is idle: nothing was
 * measured, so nothing may count as a clean (or a busy) second. */
static void governor_hold_500ms(void) {
    LightLock_Lock(&g.stats_lock);
    g.busy_ticks_sub[0] = g.busy_ticks_sub[1] = 0;
    g.send_lat_sum_ms = 0; g.send_lat_cnt = 0;
    LightLock_Unlock(&g.stats_lock);
    gov_qd_total_prev = g.queue_drops_total; gov_ab_total_prev = g.aborts_total;
    gov_qd_tick_prev = gov_ab_tick_prev = 0;
    gov_lat_sum_prev = gov_lat_cnt_prev = 0;
}

/* ---------------- thread helpers (round 6) ---------------- */
static volatile int s_core_probe;
static void core_probe_thread(void *arg) {
    (void)arg;
    s_core_probe = 1;   /* proves a thread created on core 1 gets scheduled */
}
static Thread create_logged(const char *name, ThreadFunc fn, size_t stack,
                            int prio, int core, bool detached) {
    Thread t = threadCreate(fn, NULL, stack, prio, core, detached);
    slogf("3DSCAP THREAD name=%s prio=0x%02X core=%d result=%s",
          name, prio, core, t ? "OK" : "FAILED");
    return t;
}

/* ---------------- main / supervisor ---------------- */
int main(void) {
    memset(&g, 0, sizeof(g));
    g.boot_tick = svcGetSystemTick();
    g.soc_ready_ms = -1;
    LightLock_Init(&g.ring_lock);
    LightLock_Init(&g.log_lock);
    LightLock_Init(&g.stats_lock);
    LightLock_Init(&g.job_lock);
    LightEvent_Init(&g.job_event, RESET_STICKY);
    gov_state_init(&g.gov, 30, 80);   /* pre-config placeholder; reset
                                       * with real caps after config_load
                                       * and again on every connect */

    Result srv_rc = srvInit();
    Result fs_rc = fsInit();

    /* Round 6: the log is opened FIRST, before config_load or anything
     * else that could fail, so a module that dies early still leaves a
     * BOOT line (and the srv/fs results) on the SD. It is opened
     * unconditionally; log=off in config.txt closes and removes it
     * again right after the config is read. */
    if (R_SUCCEEDED(fs_rc)) {
        mkdir("sdmc:/3ds-capture", 0777);
        /* Keep the last two runs: capture.log -> capture-1.log ->
         * capture-2.log; the oldest is dropped. */
        remove("sdmc:/3ds-capture/capture-2.log");
        rename("sdmc:/3ds-capture/capture-1.log", "sdmc:/3ds-capture/capture-2.log");
        rename("sdmc:/3ds-capture/capture.log", "sdmc:/3ds-capture/capture-1.log");
        log_file = fopen("sdmc:/3ds-capture/capture.log", "w");
        /* Unbuffered: fwrite's return value is then the exact count
         * of bytes handed to the FS layer, which is what log_flush's
         * accounting commits/counts (S6-LOG, F-LOG-1 L4). */
        if (log_file) setvbuf(log_file, NULL, _IONBF, 0);
    }
    slogf("3DSCAP BOOT build=stream-1 proto=WCF2 log=%s", log_file ? "on" : "off");
    slogf("3DSCAP EARLY srv=0x%08lX fs=0x%08lX log_file=%s",
          (unsigned long)srv_rc, (unsigned long)fs_rc, log_file ? "open" : "none");
    log_flush();

    config_load(&g.cfg);
    /* Older motion profiles explicitly requested the failed 64 KiB
     * configuration. Protect upgrades even if config.txt is retained. */
    if (g.cfg.ladder_variant == LADDER_MOTION &&
        g.cfg.soc_buffer_kb < (int)(SOC_CTX_BYTES / 1024)) {
        g.cfg.soc_buffer_kb = SOC_CTX_BYTES / 1024;
        slogf("3DSCAP NET state=CONFIG reason=motion-socket-reserve soc_buffer_kb=%d",
              g.cfg.soc_buffer_kb);
    }
    if (!g.cfg.log_on && log_file) {
        slogf("3DSCAP BOOT log=off requested by config; closing and removing the log");
        log_flush();
        fclose(log_file);
        log_file = NULL;
        remove("sdmc:/3ds-capture/capture.log");
    }
    gov_state_init_variant(&g.gov, g.cfg.fps_cap, g.cfg.jpeg_quality,
                           g.cfg.ladder_variant);
    gov_set_cpu_budget(&g.gov, g.cfg.cpu_budget_pct);
    g.gov.cpu_enabled = g.cfg.cpu_governor;
    gov_set_start_rung(&g.gov, g.cfg.ladder_start);

    /* New fields go at the END of this line: tools/parse_capture_log.py
     * matches the established prefix and ignores what follows. */
    slogf("3DSCAP CONFIG source=%s port=%d fps_cap=%d quality=%d screens=%s discovery=%s ladder=%s encoder_reuse=%s tcp_sndbuf_kb=%d capture_source=%s fb_method=%s capture_eye=%s fb_select=%s sleep_pause=%s encode_core=%d fb_cache=%s fb_snapshot=%s",
          g.cfg.source_sd ? "sd" : "defaults", g.cfg.port, g.cfg.fps_cap,
          g.cfg.jpeg_quality,
          g.cfg.screens == 0 ? "top" : g.cfg.screens == 1 ? "bottom" : "both",
          g.cfg.discovery_on ? "on" : "off",
          g.cfg.ladder_variant == LADDER_MOTION ? "motion" :
          g.cfg.ladder_variant == LADDER_HALFRES_A ? "halfres_a" :
          g.cfg.ladder_variant == LADDER_HALFRES_B ? "halfres_b" : "pinned",
          g.cfg.encoder_reuse ? "on" : "off", g.cfg.tcp_sndbuf_kb,
          g.cfg.capture_source == CAPTURE_SOURCE_FB ? "fb" : "pattern",
          fbsrc_method_name(g.cfg.fb_method),
          g.cfg.capture_eye ? "right" : "left",
          g.cfg.fb_select == FBSEL_BOTTOM ? "bottom" : "own",
          g.cfg.sleep_pause ? "on" : "off", g.cfg.encode_core,
          g.cfg.fb_cache ? "flush" : "off", g.cfg.fb_snapshot ? "on" : "off");
    /* Hardware round 1 keys on their own line (the CONFIG prefix is
     * what parse_capture_log matches). ladder_mode=adaptive says it
     * plainly: ladder=pinned above is the rung TABLE, the governor
     * still moves along it with load (governor.h). */
    slogf("3DSCAP CONFIG2 fb_gpu_guard=%s encode_prio=%s jpeg_fast=%s fb_burst=%s cpu_budget_pct=%d ladder_mode=adaptive heartbeat=%s poll_relax=%s worker_core=%d bottom_floor_fps=%d",
          g.cfg.fb_gpu_guard ? "on" : "off",
          g.cfg.encode_prio_low ? "low" : "normal",
          g.cfg.jpeg_fast ? "on" : "off", g.cfg.fb_burst ? "on" : "off",
          g.cfg.cpu_budget_pct, g.cfg.heartbeat ? "on" : "off",
          g.cfg.poll_relax ? "on" : "off", g.cfg.worker_core,
          g.cfg.bottom_floor_fps);
    for (int i = 0; i < warn_count; i++) slogf("%s", warn_lines[i]);

    /* Start-up the sysmodule way (sysinit.c): no APT, no HID, a fixed
     * heap instead of every free byte of the shared BASE budget. */
    slogf("3DSCAP CONFIG3 soc_buffer_kb=%d send_timeout_ms=%d transition_quiet_ms=%d module_core=%d heartbeat_ms=%d launch_quiet_ms=%d cpu_governor=%s ladder_start=%d",
          g.cfg.soc_buffer_kb, g.cfg.send_timeout_ms, g.cfg.transition_quiet_ms,
          g.cfg.module_core, g.cfg.heartbeat_ms, g.cfg.launch_quiet_ms,
          g.cfg.cpu_governor ? "on" : "off", g.cfg.ladder_start);
    slogf("3DSCAP SYSINIT appinit=srv,fs,sdmc apt=off hid=off heap=%lu linear=%lu commit_free_at_start=%lu commit_free_now=%lu reslimit=%s legacy_appinit=%s heap_greedy=%s",
          (unsigned long)g_sysinit.heap_size, (unsigned long)g_sysinit.linear_size,
          (unsigned long)g_sysinit.commit_free_at_start,
          (unsigned long)sysinit_commit_free(),
          g_sysinit.reslimit_ok ? "ok" : "unknown",
          g.cfg.legacy_appinit ? "on" : "off", g.cfg.heap_greedy ? "on" : "off");
    if (g.cfg.legacy_appinit) {
        /* Diagnostic (default off): the old libctru __appInit's APT and
         * HID sign-up, to confirm on hardware it is what froze HOME. */
        Result apt_rc = 0, hid_rc = 0;
        log_flush();
        sysinit_legacy_appinit(&apt_rc, &hid_rc);
        slogf("3DSCAP SYSINIT legacy_appinit=on apt=0x%08lX hid=0x%08lX",
              (unsigned long)apt_rc, (unsigned long)hid_rc);
    }
    if (g.cfg.heap_greedy) {
        /* Diagnostic (default off): the old libctru heap footprint. */
        u32 grabbed = 0;
        Result hr = sysinit_heap_greedy(&grabbed);
        slogf("3DSCAP SYSINIT heap_greedy=on grabbed=%lu code=0x%08lX commit_free_now=%lu",
              (unsigned long)grabbed, (unsigned long)hr,
              (unsigned long)sysinit_commit_free());
    }

    /* Named buffers + reserved heaps. Thread stacks live in the heap.
     * Excludes executable, kernel overhead and other small globals. */
    unsigned long arena = sizeof g + SOC_CTX_BYTES + 32 + MAX_PAYLOAD
                        + g_sysinit.heap_size + g_sysinit.linear_size;
    slogf("3DSCAP MEM requested=%lu allocated=%lu result=OK failed_row=none", arena, arena);
    slogf("3DSCAP SVC name=srv: result=%s code=0x%08lX",
          R_SUCCEEDED(srv_rc) ? "GRANTED" : "DENIED", (unsigned long)srv_rc);
    slogf("3DSCAP SVC name=fs:USER result=%s code=0x%08lX",
          R_SUCCEEDED(fs_rc) ? "GRANTED" : "DENIED", (unsigned long)fs_rc);
    log_flush();

    if (R_FAILED(srv_rc)) {
        slogf("3DSCAP SELFTEST result=INERT reason=srv-denied");
        log_flush();
        park_inert();
    }

    /* Capture source (review pass 2). Default: the synthetic pattern,
     * exactly as before. capture_source=fb tries the real framebuffers
     * and falls back to the pattern per frame on any failure. */
    capture_set_logger(slogf);
    capture_set_clock(now_ms);           /* enables backoff + settle */
    capture_set_gpu_guard(g.cfg.fb_gpu_guard);
    capture_set_quiet_ms((uint32_t)g.cfg.transition_quiet_ms);
    fbconv_set_burst(g.cfg.fb_burst);
    fbconv_set_motion(g.cfg.ladder_variant == LADDER_MOTION);
    capture_set_options(g.cfg.fb_cache, g.cfg.fb_snapshot);
    capture_configure(g.cfg.capture_source, g.cfg.fb_method,
                      g.cfg.capture_eye, g.cfg.fb_select);
    capture_init();
    if (capture_fb_ready()) {
        /* The first register/pixel read follows. Put everything so far
         * on the SD first: if that read faults (e.g. a Luma without the
         * physical-memory window), the log ends on this line and says
         * exactly which step it was (probe discipline). */
        slogf("3DSCAP CAPTURE try=first-read method=%s", capture_fb_method());
        log_flush();
    }
    uint64_t cs_top = capture_checksum_into(0, g.slice_buf);
    uint64_t cs_bot = capture_checksum_into(1, g.slice_buf);
    int fb_live = 0;
    if (g.cfg.capture_source == CAPTURE_SOURCE_FB) {
        uint32_t pa[2] = {0, 0}, fr, st;
        int ok0 = capture_latch_info(0, &pa[0], &fr, &st) == 0;
        int ok1 = capture_latch_info(1, &pa[1], &fr, &st) == 0;
        fb_live = ok0 && ok1;
        if (fb_live)
            slogf("3DSCAP FB top phys=0x%08lX bottom phys=0x%08lX result=ADDR_OK code=0x00000000",
                  (unsigned long)pa[0], (unsigned long)pa[1]);
        else
            slogf("3DSCAP FB top phys=0x%08lX bottom phys=0x%08lX result=FAIL reason=%s code=0x00000000",
                  (unsigned long)pa[0], (unsigned long)pa[1],
                  capture_fb_ready() ? "latch-failed" : "no-method");
        const char *m = capture_fb_ready() ? capture_fb_method() : "synthetic";
        slogf("3DSCAP FB read method=%s result=%s checksum=0x%016llX nonzero_bytes=%d",
              ok0 ? m : "synthetic", ok0 ? "OK" : "FALLBACK",
              (unsigned long long)cs_top, cs_top ? 1 : 0);
        slogf("3DSCAP FB read method=%s screen=bottom result=%s checksum=0x%016llX nonzero_bytes=%d",
              ok1 ? m : "synthetic", ok1 ? "OK" : "FALLBACK",
              (unsigned long long)cs_bot, cs_bot ? 1 : 0);
    } else {
        slogf("3DSCAP FB top phys=0x00000000 bottom phys=0x00000000 result=SYNTHETIC code=0x00000000");
        slogf("3DSCAP FB read method=synthetic result=OK checksum=0x%016llX nonzero_bytes=%d",
              (unsigned long long)cs_top, cs_top ? 1 : 0);
        slogf("3DSCAP FB read method=synthetic screen=bottom result=OK checksum=0x%016llX nonzero_bytes=%d",
              (unsigned long long)cs_bot, cs_bot ? 1 : 0);
    }
    log_flush();

    /* Worker threads (ARCHITECTURE SS2.1): Capture highest of ours,
     * then Encode, then Network lowest. Priorities are relative to
     * the supervisor's own. */
    /* Round 6: every priority comes from prio.h (checked against the
     * exheader's Priority by check_thread_prios.py), every
     * threadCreate result is logged, and a failure falls back to the
     * default core exactly once -- no retry loops. */
    int cap_prio = g.cfg.poll_relax ? PRIO_RELAX : PRIO_CAP_NORMAL;
    int net_prio = g.cfg.poll_relax ? PRIO_RELAX : PRIO_NET_NORMAL;
    int enc_prio = g.cfg.encode_prio_low ? PRIO_ENC_LOW : PRIO_ENC_NORMAL;

    /* Core placement. Core 1 (the system core) is only usable with the
     * -ext CXI (AffinityMask 3). It is never assumed: a tiny probe
     * thread is created on core 1 first and must actually RUN; only
     * then do the workers go there. Otherwise (create failed, or the
     * thread never got scheduled) everything stays on the default
     * core 0 and the log says why. */
    int wcore = -2;
    int want_core1 = g.cfg.worker_core == 1 || g.cfg.module_core == 1;
    if (want_core1) {
        s_core_probe = 0;
        uint32_t t0 = now_ms();
        Thread tp = create_logged("probe", core_probe_thread, 4096, PRIO_PROBE, 1, true);
        while (tp && !s_core_probe && (now_ms() - t0) < 1000)
            svcSleepThread(20000000ULL);   /* 20 ms, bounded by 1 s */
        slogf("3DSCAP CORE probe core=1 created=%s ran=%s waited_ms=%lu -> workers on %s",
              tp ? "yes" : "no", s_core_probe ? "yes" : "no",
              (unsigned long)(now_ms() - t0), s_core_probe ? "core 1" : "default core (core 1 unusable)");
        if (s_core_probe) wcore = 1;
    } else {
        slogf("3DSCAP CORE module_core=0 workers on default core");
    }
    log_flush();

    Thread t_cap = create_logged("capture", capture_thread, 8192, cap_prio, wcore, false);
    if (!t_cap && wcore != -2)
        t_cap = create_logged("capture", capture_thread, 8192, cap_prio, -2, false);
    Thread t_enc = NULL;
    if (g.cfg.encode_core != -2) {
        /* encode_core=N (default off): an explicit core. Core 1 runs
         * at the lowest priority so system services always win. A
         * core the exheader does not allow makes threadCreate fail
         * and we fall back below. */
        int prio = g.cfg.encode_core == 1 ? PRIO_ENC_CORE1 : enc_prio;
        t_enc = create_logged("encode", encode_thread, 16384, prio, g.cfg.encode_core, false);
    }
    if (!t_enc)
        t_enc = create_logged("encode", encode_thread, 16384, enc_prio, wcore, false);
    if (!t_enc && wcore != -2)
        t_enc = create_logged("encode", encode_thread, 16384, enc_prio, -2, false);
    Thread t_net = create_logged("network", network_thread, 8192, net_prio, wcore, false);
    int workers_on_core1 = t_net != NULL && wcore == 1;
    if (!t_net && wcore != -2)
        t_net = create_logged("network", network_thread, 8192, net_prio, -2, false);
    slogf("3DSCAP CORE module_core=%d placed_on_core1=%s", g.cfg.module_core,
          workers_on_core1 ? "yes" : "no");
    if (g.cfg.worker_core == 1 || g.cfg.poll_relax)
        slogf("3DSCAP CORE workers requested_core=%d net_on_core1=%s cap_prio=0x%02X net_prio=0x%02X",
              g.cfg.worker_core, workers_on_core1 ? "yes" : "no fallback=default",
              cap_prio, net_prio);
    Thread t_watch = create_logged("shutdown_watch", shutdown_watch_thread, 8192, PRIO_WATCH, wcore, false);
    if (!t_watch && wcore != -2)
        t_watch = create_logged("shutdown_watch", shutdown_watch_thread, 8192, PRIO_WATCH, -2, false);
    log_flush();
    if (!t_cap || !t_enc || !t_net || !t_watch) {
        slogf("3DSCAP SELFTEST result=INERT reason=thread-create");
        log_flush();
        g.inert = 1;
        park_inert();
    }

    /* Wait briefly for the network thread to reach LISTENING so the
     * boot block can testify (ARCH SS6.2); WAIT_SOC is a state, not
     * a failure, so a slow network degrades the verdict, never parks. */
    int waited = 0;
    while (!g.net_listening && waited < 5000 && !g.shutdown_req) {
        svcSleepThread(50000000ULL);   /* 50 ms */
        waited += 50;
    }
    if (g.soc_ready_ms >= 0)
        slogf("3DSCAP NET state=WAIT_SOC t_soc_ready=%d", g.soc_ready_ms);
    else
        slogf("3DSCAP NET state=WAIT_SOC t_soc_ready=pending");
    if (g.net_listening)
        slogf("3DSCAP NET state=LISTENING port=%d discovery_port=39734 discovery=%s",
              g.cfg.port, g.cfg.discovery_on ? "on" : "off");
    slogf("3DSCAP SYSINIT heap_used=%lu heap=%lu commit_free_now=%lu",
          (unsigned long)sysinit_heap_used(), (unsigned long)g_sysinit.heap_size,
          (unsigned long)sysinit_commit_free());
    if (g.cfg.sleep_pause &&
        !create_logged("sleep_watch", sleep_watch_thread, 4096, PRIO_WATCH, wcore, true) &&
        !(wcore != -2 && create_logged("sleep_watch", sleep_watch_thread, 4096, PRIO_WATCH, -2, true)))
        slogf("3DSCAP SLEEP watch=off reason=thread-create");
    if (fb_live)
        slogf("3DSCAP SELFTEST result=PASS reason=fb-capture");
    else if (g.cfg.capture_source == CAPTURE_SOURCE_FB)
        slogf("3DSCAP SELFTEST result=DEGRADED reason=fb-fallback-pattern");
    else
        slogf("3DSCAP SELFTEST result=DEGRADED reason=synthetic-capture");
    log_flush();

    /* Supervise: 500 ms governor tick, log flush, 5 s STATS while a
     * client is connected. The srv termination notification (0x100)
     * is watched by shutdown_watch_thread, which sets g.shutdown_req;
     * the check at the bottom of this loop is its consumer. */
    uint32_t stats_accum_ms = 0;
    int sub_tick = 0;
    int hb_accum_ms = 0;
    for (;;) {
        /* 125 ms steps: the log is flushed as soon as anything is in
         * it (a hard freeze loses at most ~125 ms of lines); a HB line
         * every 250 ms (heartbeat=on, default); governor and STATS
         * every 500 ms as before. */
        HB(HB_MAIN, HBS_MAIN_SLEEP);
        svcSleepThread(125000000ULL);  /* 125 ms */
        HB(HB_MAIN, HBS_MAIN_FLUSH);
        sub_tick++;
        hb_accum_ms += 125;
        const int quiet = launch_quiet_now();
        if (quiet) hb_accum_ms = 0;          /* no heartbeat SD writes while idle */
        if (g.cfg.heartbeat && hb_accum_ms >= g.cfg.heartbeat_ms) {
            hb_accum_ms = 0;
            uint32_t fbf = 0, patf = 0;
            capture_counters(&fbf, &patf);
            slogf("3DSCAP HB t=%lu main=%lu cap=%s/%lu enc=%s/%lu net=%s/%lu srv=%s/%lu client=%d fb=%lu pat=%lu rung=%s",
                  (unsigned long)now_ms(), (unsigned long)g.hb_count[HB_MAIN],
                  hb_stage_name(g.hb_stage[HB_CAP]), (unsigned long)g.hb_count[HB_CAP],
                  hb_stage_name(g.hb_stage[HB_ENC]), (unsigned long)g.hb_count[HB_ENC],
                  hb_stage_name(g.hb_stage[HB_NET]), (unsigned long)g.hb_count[HB_NET],
                  hb_stage_name(g.hb_stage[HB_SRV]), (unsigned long)g.hb_count[HB_SRV],
                  g.client_connected ? 1 : 0, (unsigned long)fbf,
                  (unsigned long)patf, gov_label(g.gov.rung));
        }
        if (!quiet && g.log_used) log_flush();
        if (sub_tick < 4 && !g.shutdown_req) continue;
        sub_tick = 0;
        HB(HB_MAIN, HBS_MAIN_GOV);
        if (!g.inert) { if (quiet) governor_hold_500ms(); else governor_tick_500ms(); }
        /* Keep diagnostic writes buffered while a game initializes.
         * Resume with a fresh measurement window after the hold. */
        if (quiet && !g.shutdown_req) {
            stats_accum_ms = 0;
            LightLock_Lock(&g.stats_lock);
            g.stats_busy_ticks = g.stats_peak_permille = 0;
            g.read_ticks_sum = g.enc_ms_sum = g.enc_frames = 0;
            LightLock_Unlock(&g.stats_lock);
            continue;
        }
        log_flush();
        /* STATS windows start at connect: while no viewer is
         * connected the window and its accumulators are held at zero,
         * so the first STATS line after a connect covers a real 5 s. */
        if (!g.client_connected) {
            stats_accum_ms = 0;
            LightLock_Lock(&g.stats_lock);
            g.stats_busy_ticks = 0;
            g.stats_peak_permille = 0;
            g.read_ticks_sum = 0;
            g.enc_ms_sum = 0; g.enc_frames = 0;
            LightLock_Unlock(&g.stats_lock);
        } else {
            stats_accum_ms += 500;
        }
        if (g.client_connected && stats_accum_ms >= 5000) {
            stats_accum_ms = 0;
            LightLock_Lock(&g.stats_lock);
            /* busy over the whole 5 s window. Before the review pass
             * this used busy_ticks_sub[0]+[1] -- only the trailing 1 s
             * -- but divided by 5 s, so busy_ms/util_pct (and every
             * cpu_frac parse_capture_log derives from them) read ~5x
             * too low against the 25% budget. */
            uint64_t busy = g.stats_busy_ticks;
            uint32_t peak_pm = g.stats_peak_permille;
            g.stats_busy_ticks = 0;
            g.stats_peak_permille = 0;
            uint32_t read_us_avg = g.enc_frames
                ? g.read_ticks_sum * 1000 / TICKS_PER_MS / g.enc_frames : 0;
            uint32_t enc_ms_avg = g.enc_frames
                ? g.enc_ms_sum / g.enc_frames : 0;
            g.read_ticks_sum = 0;
            g.enc_ms_sum = 0; g.enc_frames = 0;
            LightLock_Unlock(&g.stats_lock);
            /* New fields go at the END (parse_capture_log matches the
             * established prefix): peak1s_pct is the highest trailing-
             * 1 s utilisation the governor saw in this window -- the
             * DESIGN 10.3(8) budget is per 1 s, not per 5 s. */
            uint32_t fbf = 0, patf = 0, skipped = 0, mid = 0;
            capture_counters(&fbf, &patf);
            capture_guard_counters(&skipped, &mid);
            slogf("3DSCAP STATS window_s=5 busy_ms=%llu util_pct=%llu enc_ms_avg=%lu frames_ok=%lu frames_dropped=%lu rung=%d/%d/%s log_dropped=%lu log_lost_bytes=%lu log_write_failed=%d peak1s_pct=%lu fb_frames=%lu pattern_frames=%lu paused=%d fb_flips_mid=%lu fb_skipped=%lu fb_mid_aborts=%lu rung_label=%s heap_used=%lu top_ok=%lu bot_ok=%lu commit_free=%lu read_us_avg=%lu",
                  (unsigned long long)(busy / TICKS_PER_MS),
                  (unsigned long long)((busy / TICKS_PER_MS) * 100 / 5000),
                  (unsigned long)enc_ms_avg,
                  (unsigned long)g.frames_ok, (unsigned long)g.frames_dropped,
                  gov_top_fps(), gov_quality(),
                  g.cfg.screens == 0 ? "top" : g.cfg.screens == 1 ? "bottom" : "both",
                  (unsigned long)g.log_dropped,
                  (unsigned long)g.log_lost_bytes,
                  g.log_write_failed ? 1 : 0,
                  (unsigned long)(peak_pm / 10),
                  (unsigned long)fbf, (unsigned long)patf, g.paused ? 1 : 0,
                  (unsigned long)capture_flips_mid(),
                  (unsigned long)skipped, (unsigned long)mid,
                  gov_label(g.gov.rung),
                  (unsigned long)sysinit_heap_used(),
                  (unsigned long)g.frames_screen[0], (unsigned long)g.frames_screen[1],
                  (unsigned long)sysinit_commit_free(), (unsigned long)read_us_avg);
            log_flush();
        }
        if (g.shutdown_req) {
            /* The network thread sends STREAM_END to a connected viewer
             * and closes its sockets; give it up to 750 ms (PM's
             * TerminateTitle timeout from the launcher is 2 s, and this
             * loop may have just slept 500 ms). */
            threadJoin(t_net, 750000000ULL);
            /* The encode thread is the only caller of the capture
             * code once frames flow, and it may be mid-read. Wake it
             * (it exits on shutdown_req) and only close the fb session
             * once it has really stopped; otherwise leave the handle
             * to process exit rather than close it under a reader. */
            LightEvent_Signal(&g.job_event);
            if (R_SUCCEEDED(threadJoin(t_enc, 300000000ULL)))
                capture_shutdown();
            else
                slogf("3DSCAP CAPTURE shutdown=deferred reason=encoder-busy");
            log_flush();
            break;
        }
    }
    if (log_file) fclose(log_file);
    return 0;
}
