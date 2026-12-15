/* governor.h -- pure WCF2 ladder governor (PROTOCOL.md SS5.2/SS5.3/SS5.4).
 *
 * This file has NO console dependencies on purpose: it compiles
 * unchanged on the console (devkitARM) and on the host, where the
 * host tests drive it with scripted queue-metric sequences. All
 * inputs are REAL measured metrics supplied by the caller each
 * 500 ms evaluation tick:
 *   cpu_frac        trailing-1 s encode-phase CPU fraction (SS5.3)
 *   backlog         send-ring occupancy 0..1 (queue depth, SS5.3)
 *   queue_drops     frames dropped at the send ring, trailing 1 s
 *   aborts          mid-encode aborts, trailing 1 s
 *   send_lat_avg_ms mean send latency (enqueue -> send complete)
 *                   over the trailing 1 s; 0 when nothing was sent.
 *                   Extension beyond the SS5.3 table, added Shift 2:
 *                   a stream whose packets routinely approach the
 *                   250 ms per-send deadline (SS1.4) is congested by
 *                   definition, so latency is a first-class signal.
 * There are no synthetic or timer-only triggers: timers (good-time,
 * dwell) only gate step-UP; every step-DOWN is metric-driven.
 *
 * Ladder variants (Shift 5, lane S5-LADDER-MODULE): the rung table
 * is selected by config key `ladder_variant`:
 *   LADDER_PINNED    -- PROTOCOL SS5.2 exactly: R0..R5, full-res
 *                       only. This is the DEFAULT and the only
 *                       adopted ladder.
 *   LADDER_HALFRES_A -- amendment Q1(a): R0..R4 + R5'/R6'/R7'
 *                       (half-res rungs REPLACE R5-full).
 *   LADDER_HALFRES_B -- amendment Q1(b): R0..R4 + R5-full retained
 *                       between R4 and R5', then R5'/R6'/R7'.
 * The half-res variants implement lanes/s4-polish/
 * PROTOCOL-AMENDMENT-HALFRES.md SS3 BEHIND THE SWITCH ONLY: the
 * amendment is a PROPOSAL, NOT ADOPTED; PROTOCOL.md is unchanged
 * and the default remains pinned. `half` in struct Rung is the
 * amendment's Scale column (1 = half-res 200x120 / 160x120).
 *
 * Eligibility (config caps, SS5.2 + amendment SS3): a rung is
 * ineligible iff its top fps exceeds the fps cap or its quality
 * exceeds the quality cap. Scale is NOT a config axis. Note the
 * half-res tables are NOT fps/quality-monotonic (R5' is 20 fps/q70
 * sitting below R4's 15 fps/q55), so step-up and step-down both
 * SCAN for the nearest eligible rung instead of assuming rung-1 /
 * rung+1. On the pinned table the scan reduces to exactly the
 * pre-variant behaviour (the pinned table is monotonic), which the
 * unchanged Shift-2 host tests prove.
 */
#ifndef GOVERNOR_H
#define GOVERNOR_H

#include <stdint.h>
#include <stddef.h>

struct Rung { int top_fps; int quality; int bottom_fps; int half; };

/* Pinned ladder (PROTOCOL SS5.2), kept as the canonical symbol the
 * pre-variant code and tests referenced. */
extern const struct Rung RUNGS[6];
#define RUNG_COUNT 6

enum LadderVariant {
    LADDER_PINNED = 0,
    LADDER_HALFRES_A = 1,
    LADDER_HALFRES_B = 2,
    LADDER_MOTION = 3
};

#define GOV_MAX_RUNGS 9   /* halfres_b: R0..R4 + R5 + R5'/R6'/R7' */

/* Variant tables and labels. Labels are the log/UI names: pinned
 * "R0".."R5"; half-res rungs carry the amendment's prime mark. */
const struct Rung *gov_table_for(int variant, int *count_out);
const char *gov_rung_label(int variant, int idx);
/* Parse a config value: "pinned" | "halfres_a" | "halfres_b"
 * (case-insensitive). Returns 1 and stores the variant on success. */
int gov_parse_variant(const char *s, int *variant_out);

struct GovInputs {
    double   cpu_frac;
    double   backlog;
    uint32_t queue_drops;
    uint32_t aborts;
    uint32_t send_lat_avg_ms;
};

struct GovState {
    int rung;           /* index into the variant's table */
    int good_ticks;     /* consecutive clean 500 ms ticks */
    int dwell_ticks;    /* post-step-down dwell, 500 ms ticks */
    int backlog_hot;    /* consecutive ticks with backlog > 0.75 */
    int fps_cap;        /* config ceiling filter (SS5.2) */
    int quality_cap;
    int variant;        /* enum LadderVariant */
    int rung_count;     /* entries in the variant's table */
    /* CPU thresholds (hardware round 1). Default = PROTOCOL SS5.3's
     * 25 % budget: down hard > 0.40, down soft > 0.25, clean <= 0.15.
     * gov_set_cpu_budget() scales all three (x1.6, x1, x0.6). */
    double cpu_hard, cpu_soft, cpu_clean;
    int cpu_budget_pct;
    /* cpu_governor=off (round 7): CPU load never steps the ladder down
     * and never blocks a step up. Queue drops, aborts, send latency and
     * backlog still do, so a congested link or a starved encoder still
     * sheds load; only the self-imposed CPU budget goes away. Default 1. */
    int cpu_enabled;
};

struct GovEvent {
    int from, to;
    const char *reason; /* static string, e.g. "cpu-hard" */
    int hard;           /* trigger class (SS5.3): 1 hard, 0 soft */
};

/* Session start (SS5.5): R2, clamped down to the first eligible rung
 * if config caps make R2 ineligible. gov_state_init is the pinned
 * variant, exactly as before Shift 5. */
void gov_state_init(struct GovState *s, int fps_cap, int quality_cap);
void gov_state_init_variant(struct GovState *s, int fps_cap,
                            int quality_cap, int variant);
int  gov_rung_eligible(const struct GovState *s, int idx);
/* The rung the governor currently sits at (variant-aware). */
const struct Rung *gov_current(const struct GovState *s);

/* config cpu_budget_pct (10..80; 25 = PROTOCOL default, unchanged
 * behaviour). Note "ladder_variant=pinned" only picks the rung TABLE
 * (PROTOCOL SS5.2 R0..R5); the governor always moves along it. With
 * the 25 % budget a rung is only left upward after 10 s with
 * cpu_frac <= 15 %, so an encoder that costs more than that even at
 * the floor rung (R5) stays there -- by design: the next rung up
 * would cost ~1.5x more and trip the 25 % limit straight away.
 * Out-of-range values are clamped. */
void gov_set_cpu_budget(struct GovState *s, int pct);

/* ladder_start (round 7): the rung a session starts at (default 2, as
 * PROTOCOL SS5.5). Clamped to the table, then moved down to the first
 * rung the fps/quality caps allow. */
void gov_set_start_rung(struct GovState *s, int idx);

/* Bottom-screen frame rate for a rung. screens: 0 top, 1 bottom,
 * 2 both. Bottom-only takes the rung's top rate (no top stream to
 * share with). Both: the rung's secondary bottom rate, which PROTOCOL
 * sets to 0 at R4/R5 -- floor_fps (config bottom_floor_fps, default
 * 0) keeps the bottom alive there. */
int gov_bottom_fps_for(const struct Rung *r, int screens, int floor_fps);

/* One 500 ms evaluation tick. Returns 1 and fills *ev when the rung
 * changed, else 0. At most one rung per tick (SS5.3). */
int  gov_state_tick(struct GovState *s, const struct GovInputs *in,
                    struct GovEvent *ev);

#endif
