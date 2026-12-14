/* launch.c -- see launch.h. Portable C, no console dependencies. */
#include "launch.h"

void launch_watch_init(struct LaunchWatch *w) {
    w->primed = 0;
    w->app_up = 0;
}

int launch_watch_step(struct LaunchWatch *w, uint32_t used) {
    if (!w->primed) {
        w->primed = 1;
        w->app_up = used >= LAUNCH_APP_UP_BYTES;
        return LAUNCH_EV_NONE;
    }
    if (!w->app_up && used >= LAUNCH_APP_UP_BYTES) {
        w->app_up = 1;
        return LAUNCH_EV_APP_UP;
    }
    if (w->app_up && used < LAUNCH_APP_DOWN_BYTES) {
        w->app_up = 0;
        return LAUNCH_EV_APP_DOWN;
    }
    return LAUNCH_EV_NONE;
}

void launch_watch_rebase(struct LaunchWatch *w, uint32_t used) {
    w->primed = 1;
    w->app_up = used >= LAUNCH_APP_UP_BYTES ? 1 : (used < LAUNCH_APP_DOWN_BYTES ? 0 : w->app_up);
}

int launch_quiet_begin(struct LaunchQuiet *q, uint32_t now_ms, uint32_t ms) {
    if (!ms) return 0;
    if (ms > LAUNCH_QUIET_MAX_MS) ms = LAUNCH_QUIET_MAX_MS;
    uint32_t until = now_ms + ms;
    if (q->set && (int32_t)(until - q->until_ms) <= 0 &&
        (int32_t)(q->until_ms - now_ms) > 0)
        return 0;                       /* already open for at least that long */
    q->until_ms = until;
    q->set = 1;
    return 1;
}

int launch_quiet_active(const struct LaunchQuiet *q, uint32_t now_ms) {
    return q->set && (int32_t)(q->until_ms - now_ms) > 0;
}

int launch_quiet_take_end(struct LaunchQuiet *q, uint32_t now_ms) {
    if (q->set && (int32_t)(q->until_ms - now_ms) <= 0) {
        q->set = 0;
        return 1;
    }
    return 0;
}
