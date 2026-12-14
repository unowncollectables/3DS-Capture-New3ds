/* launch.h -- launch hold-off (pure logic, host-tested).
 *
 * Black 2 (and any port that runs a start-up speed / core-steal check)
 * can trip on the module's own activity during its first seconds. The
 * module therefore goes fully idle for launch_quiet_ms after it sees an
 * application start: no framebuffer reads, no encoding, workers asleep,
 * slow network polling, no heartbeat SD writes. Nothing here touches
 * the game's own networking, and the module never uses GSP vblank or
 * any other GSP event (see check_no_gsp_events.py).
 *
 * Launch signal: the size of the APPLICATION memory region
 * (svcGetSystemInfo type 0, the same call as osGetMemRegionUsed). With
 * no application running it is ~0; starting an application commits its
 * code/heap there within a few ms, long before the game's first frame.
 * Hysteresis keeps ordinary allocations inside a running game from
 * counting: "up" is crossing LAUNCH_APP_UP_BYTES from below
 * LAUNCH_APP_DOWN_BYTES. The signal needs no framebuffer, no GPU
 * register and no connected viewer, so it works with every capture
 * source.
 */
#ifndef LAUNCH_H
#define LAUNCH_H

#include <stdint.h>

#define LAUNCH_APP_UP_BYTES   (2u << 20)     /* >= 2 MiB in use: an app is up */
#define LAUNCH_APP_DOWN_BYTES (512u << 10)   /* < 512 KiB: no app */
#define LAUNCH_POLL_MS        40u            /* watcher cadence */
#define LAUNCH_QUIET_MAX_MS   30000u

enum { LAUNCH_EV_NONE = 0, LAUNCH_EV_APP_UP = 1, LAUNCH_EV_APP_DOWN = 2 };

struct LaunchWatch {
    int primed;     /* first sample taken (it never fires an event) */
    int app_up;
};

void launch_watch_init(struct LaunchWatch *w);
/* Feed one APPLICATION-region used-bytes sample. Returns an event. */
int  launch_watch_step(struct LaunchWatch *w, uint32_t used_bytes);
/* Adopt the state of this sample without firing (end of a quiet window). */
void launch_watch_rebase(struct LaunchWatch *w, uint32_t used_bytes);

/* The hold-off window. Millisecond clock, wrap-safe. */
struct LaunchQuiet {
    volatile uint32_t until_ms;
    volatile int set;
};
/* Start (or extend) a window; returns 1 if it started or got longer. */
int  launch_quiet_begin(struct LaunchQuiet *q, uint32_t now_ms, uint32_t ms);
/* 1 while the window is open. */
int  launch_quiet_active(const struct LaunchQuiet *q, uint32_t now_ms);
/* 1 once, when a window that was set has just run out (clears it). */
int  launch_quiet_take_end(struct LaunchQuiet *q, uint32_t now_ms);

#endif
