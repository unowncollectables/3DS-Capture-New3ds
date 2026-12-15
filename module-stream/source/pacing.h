/* Choose one job only when the encoder is idle. Screen mask values
 * are 0=top, 1=bottom, 2=both. Signed deltas tolerate clock wrap. */
#ifndef CAPTURE_PACING_H
#define CAPTURE_PACING_H
#include <stdint.h>

static inline int capture_due_screen(uint32_t now, int screens, int bottom_fps,
                                     uint32_t next_top, uint32_t next_bottom,
                                     uint32_t last_bottom, uint32_t top_interval) {
    int top = screens != 1 && (int32_t)(now - next_top) >= 0;
    int bottom = screens != 0 && bottom_fps > 0 &&
                 (int32_t)(now - next_bottom) >= 0 &&
                 now - last_bottom >= top_interval;
    /* Pick the earlier deadline. Top wins exact ties. When each top
     * encode takes a whole interval, the next top deadline moves past
     * the waiting bottom deadline, so bottom cannot starve. */
    if (bottom && (!top || (int32_t)(next_top - next_bottom) > 0)) return 1;
    return top ? 0 : -1;
}
#endif
