/* governor.c -- see governor.h. Implements PROTOCOL.md SS5.2 ladder,
 * SS5.3 triggers, SS5.4 hysteresis exactly:
 *  - step-down: one rung per tick on any trigger; asymmetric
 *    thresholds (down > 25 % CPU, up needs <= 15 % CPU);
 *  - step-up: 10 consecutive clean seconds (20 clean ticks) AND the
 *    10 s post-step-down dwell expired; good time accumulates during
 *    the dwell, so a fully clean recovery steps up exactly 10 s
 *    after a step-down, never sooner;
 *  - send latency (Shift 2 addition): > 200 ms mean is a hard
 *    trigger (the SS1.4 send deadline is 250 ms), > 100 ms soft;
 *    a tick only counts as clean at <= 50 ms mean latency.
 *
 * Shift 5: the table is variant-driven (governor.h). With variant
 * LADDER_PINNED every table entry, threshold and transition is
 * exactly the pre-variant code's -- the scan-for-nearest-eligible
 * step logic is a no-op generalisation on the monotonic pinned
 * table. The half-res variants are behind the config switch only;
 * the amendment proposing them is NOT adopted.
 */
#include "governor.h"
#include <stddef.h>
#include <string.h>
#include <strings.h>

/* Pinned ladder, PROTOCOL SS5.2: {top_fps, quality, bottom_fps, half} */
const struct Rung RUNGS[RUNG_COUNT] = {
    {30, 80, 10, 0}, {30, 70, 5, 0}, {20, 70, 5, 0},
    {20, 55, 2, 0},  {15, 55, 0, 0}, {10, 40, 0, 0},
};
static const char *const LABELS_PINNED[RUNG_COUNT] = {
    "R0", "R1", "R2", "R3", "R4", "R5"
};

/* Amendment SS3, Q1(a): R5-full replaced by R5'/R6'/R7'. */
static const struct Rung RUNGS_HALFRES_A[8] = {
    {30, 80, 10, 0}, {30, 70, 5, 0}, {20, 70, 5, 0},
    {20, 55, 2, 0},  {15, 55, 0, 0},
    {20, 70, 5, 1},  /* R5' */
    {20, 55, 0, 1},  /* R6' */
    {10, 40, 0, 1},  /* R7' (new floor) */
};
static const char *const LABELS_HALFRES_A[8] = {
    "R0", "R1", "R2", "R3", "R4", "R5'", "R6'", "R7'"
};

/* Amendment SS3, Q1(b): R5-full retained between R4 and R5'. */
static const struct Rung RUNGS_HALFRES_B[9] = {
    {30, 80, 10, 0}, {30, 70, 5, 0}, {20, 70, 5, 0},
    {20, 55, 2, 0},  {15, 55, 0, 0},
    {10, 40, 0, 0},  /* R5-full, retained */
    {20, 70, 5, 1},  /* R5' */
    {20, 55, 0, 1},  /* R6' */
    {10, 40, 0, 1},  /* R7' (new floor) */
};
static const char *const LABELS_HALFRES_B[9] = {
    "R0", "R1", "R2", "R3", "R4", "R5", "R5'", "R6'", "R7'"
};

/* Keep both screens live and avoid reallocating encoders on transitions. */
static const struct Rung RUNGS_MOTION[] = {
    {30, 65, 20, 1}, {25, 62, 15, 1}, {20, 60, 10, 1},
    {16, 57, 8, 1},  {13, 52, 6, 1},  {10, 40, 5, 1},
};
static const char *const LABELS_MOTION[] = {"M0", "M1", "M2", "M3", "M4", "M5"};

const struct Rung *gov_table_for(int variant, int *count_out) {
    switch (variant) {
    case LADDER_MOTION:
        if (count_out) *count_out = sizeof RUNGS_MOTION / sizeof *RUNGS_MOTION;
        return RUNGS_MOTION;
    case LADDER_HALFRES_A:
        if (count_out) *count_out = 8;
        return RUNGS_HALFRES_A;
    case LADDER_HALFRES_B:
        if (count_out) *count_out = 9;
        return RUNGS_HALFRES_B;
    default:
        if (count_out) *count_out = RUNG_COUNT;
        return RUNGS;
    }
}

const char *gov_rung_label(int variant, int idx) {
    int count;
    gov_table_for(variant, &count);
    if (idx < 0 || idx >= count) return "R?";
    switch (variant) {
    case LADDER_MOTION: return LABELS_MOTION[idx];
    case LADDER_HALFRES_A: return LABELS_HALFRES_A[idx];
    case LADDER_HALFRES_B: return LABELS_HALFRES_B[idx];
    default:               return LABELS_PINNED[idx];
    }
}

int gov_parse_variant(const char *s, int *variant_out) {
    if (!s || !variant_out) return 0;
    if (!strcasecmp(s, "pinned"))         *variant_out = LADDER_PINNED;
    else if (!strcasecmp(s, "motion"))    *variant_out = LADDER_MOTION;
    else if (!strcasecmp(s, "halfres_a")) *variant_out = LADDER_HALFRES_A;
    else if (!strcasecmp(s, "halfres_b")) *variant_out = LADDER_HALFRES_B;
    else return 0;
    return 1;
}

static const struct Rung *rung_at(const struct GovState *s, int idx) {
    return &gov_table_for(s->variant, NULL)[idx];
}

const struct Rung *gov_current(const struct GovState *s) {
    return rung_at(s, s->rung);
}

int gov_rung_eligible(const struct GovState *s, int idx) {
    const struct Rung *r = rung_at(s, idx);
    return r->top_fps <= s->fps_cap && r->quality <= s->quality_cap;
}

void gov_state_init_variant(struct GovState *s, int fps_cap,
                            int quality_cap, int variant) {
    if (variant != LADDER_MOTION && variant != LADDER_HALFRES_A && variant != LADDER_HALFRES_B)
        variant = LADDER_PINNED;
    s->variant = variant;
    gov_table_for(variant, &s->rung_count);
    s->fps_cap = fps_cap;
    s->quality_cap = quality_cap;
    s->good_ticks = 0;
    s->dwell_ticks = 0;
    s->backlog_hot = 0;
    s->cpu_hard = 0.40; s->cpu_soft = 0.25; s->cpu_clean = 0.15;
    s->cpu_budget_pct = 25;
    s->cpu_enabled = 1;
    gov_set_start_rung(s, 2);                      /* SS5.5 start R2 */
}

void gov_set_start_rung(struct GovState *s, int idx) {
    if (idx < 0) idx = 0;
    if (idx > s->rung_count - 1) idx = s->rung_count - 1;
    s->rung = idx;
    while (s->rung < s->rung_count - 1 && !gov_rung_eligible(s, s->rung))
        s->rung++;
}

void gov_set_cpu_budget(struct GovState *s, int pct) {
    if (pct < 10) pct = 10;
    if (pct > 80) pct = 80;
    s->cpu_budget_pct = pct;
    if (pct == 25) {                  /* exact PROTOCOL constants */
        s->cpu_hard = 0.40; s->cpu_soft = 0.25; s->cpu_clean = 0.15;
        return;
    }
    s->cpu_soft = pct / 100.0;
    s->cpu_hard = s->cpu_soft * 1.6;
    s->cpu_clean = s->cpu_soft * 0.6;
}

int gov_bottom_fps_for(const struct Rung *r, int screens, int floor_fps) {
    if (screens == 0) return 0;
    if (screens == 1) return r->top_fps;
    return r->bottom_fps < floor_fps ? floor_fps : r->bottom_fps;
}

void gov_state_init(struct GovState *s, int fps_cap, int quality_cap) {
    gov_state_init_variant(s, fps_cap, quality_cap, LADDER_PINNED);
}

/* Nearest eligible rung strictly below idx (step-down target), or
 * -1. On the monotonic pinned table this is idx+1 whenever any
 * lower rung is eligible -- identical to the pre-variant scan. */
static int next_eligible_down(const struct GovState *s, int idx) {
    for (int i = idx + 1; i < s->rung_count; i++)
        if (gov_rung_eligible(s, i)) return i;
    return -1;
}

/* Nearest eligible rung strictly above idx (step-up target), or -1.
 * On the pinned table this is idx-1 whenever it is eligible --
 * identical to the pre-variant check. */
static int next_eligible_up(const struct GovState *s, int idx) {
    for (int i = idx - 1; i >= 0; i--)
        if (gov_rung_eligible(s, i)) return i;
    return -1;
}

int gov_state_tick(struct GovState *s, const struct GovInputs *in,
                   struct GovEvent *ev) {
    if (s->dwell_ticks > 0) s->dwell_ticks--;
    if (in->backlog > 0.75) s->backlog_hot++;
    else s->backlog_hot = 0;

    const char *cls = NULL;
    int hard = 0;
    const int cpu_on = s->cpu_enabled;
    if (cpu_on && in->cpu_frac > s->cpu_hard) { cls = "cpu-hard";  hard = 1; }
    else if (in->queue_drops >= 3)      { cls = "queue-drops";     hard = 1; }
    else if (in->aborts >= 1)           { cls = "aborts";          hard = 1; }
    else if (in->send_lat_avg_ms > 200) { cls = "send-lat-hard";   hard = 1; }
    else if (s->backlog_hot >= 2)       { cls = "backlog-hard";    hard = 1; }
    else if (cpu_on && in->cpu_frac > s->cpu_soft) { cls = "cpu-soft"; }
    else if (in->send_lat_avg_ms > 100) { cls = "send-lat-soft"; }
    else if (in->backlog > 0.50)        { cls = "backlog-soft"; }

    if (cls) {
        s->good_ticks = 0;
        int to = next_eligible_down(s, s->rung);
        if (to >= 0) {
            if (ev) { ev->from = s->rung; ev->to = to;
                      ev->reason = cls; ev->hard = hard; }
            s->rung = to;
            s->dwell_ticks = 20;        /* 10 s dwell (SS5.4.3) */
            return 1;
        }
        return 0;                       /* floor: shed by drops */
    }

    int clean = (!cpu_on || in->cpu_frac <= s->cpu_clean) && in->backlog <= 0.10 &&
                in->queue_drops == 0 && in->aborts == 0 &&
                in->send_lat_avg_ms <= 50;
    if (!clean) { s->good_ticks = 0; return 0; }

    s->good_ticks++;
    if (s->good_ticks >= 20 && s->dwell_ticks == 0) {
        s->good_ticks = 0;
        int to = next_eligible_up(s, s->rung);
        if (to >= 0) {
            if (ev) { ev->from = s->rung; ev->to = to;
                      ev->reason = "recovery"; ev->hard = 0; }
            s->rung = to;
            return 1;
        }
    }
    return 0;
}
