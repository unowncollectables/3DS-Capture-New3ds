/* wire.h -- WCF2 frame-header packing (PROTOCOL.md SS2.3/SS2.4).
 *
 * Pure code, no console dependencies: compiles on the console and
 * on the host, where lanes/s5-ladder-module/hosttest/ drives it.
 * Factored out of encode.c in Shift 5 so the wire-format tests
 * exercise the exact bytes the module sends.
 *
 * Half-res (amendment SS4, behind the ladder_variant switch only):
 * width/height carry the scale -- (0,200,120) half top,
 * (1,160,120) half bottom -- slice_count is 4 for a 120-line frame
 * (8 full-res), and flags bit 3 RES_HALF is set iff the frame is
 * half-res. Header stays 32 bytes, version stays 2.
 */
#ifndef WIRE_H
#define WIRE_H

#include <stdint.h>
#include <stddef.h>

#define WCF2_HEADER_LEN   32
#define WCF2_FLAG_DROP_BEFORE     0x01
#define WCF2_FLAG_CONFIG_CHANGED  0x02
#define WCF2_FLAG_STREAM_END      0x04
#define WCF2_FLAG_RES_HALF        0x08   /* amendment SS4: bit 3 */

struct WireFrame {
    int screen;            /* 0 top, 1 bottom */
    uint32_t counter;      /* frame_counter consumed at capture-begin */
    uint32_t tick_ms;      /* capture_tick_ms */
    int drop_before;
    int config_changed;
    int quality;           /* ladder quality actually encoded at */
    int half;              /* 1 = half-res frame (amendment SS4) */
    int width, height;     /* frame dimensions as encoded/sent */
    int slice_count;       /* encode slices the frame was built from */
    const uint8_t *payload;
    uint32_t payload_len;
};

/* Pack the 32-byte header for `f` into hdr_out (32 bytes). The
 * payload CRC (SS2.7) is computed here over f->payload. */
void wire_pack_frame_header(uint8_t hdr_out[WCF2_HEADER_LEN],
                            const struct WireFrame *f);

#endif
