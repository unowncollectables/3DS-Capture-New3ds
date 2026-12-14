/* wire.c -- see wire.h. Byte layout is PROTOCOL.md SS2.3 exactly;
 * SS2.8's worked example is reproduced by the host tests. */
#include "wire.h"
#include "crc32.h"
#include <string.h>

void wire_pack_frame_header(uint8_t hdr_out[WCF2_HEADER_LEN],
                            const struct WireFrame *f) {
    memset(hdr_out, 0, WCF2_HEADER_LEN);
    memcpy(hdr_out, "WCF2", 4);
    hdr_out[4] = 2;                       /* version */
    hdr_out[5] = WCF2_HEADER_LEN;         /* header_len */
    hdr_out[6] = (uint8_t)f->screen;
    uint8_t flags = 0;
    if (f->drop_before)    flags |= WCF2_FLAG_DROP_BEFORE;
    if (f->config_changed) flags |= WCF2_FLAG_CONFIG_CHANGED;
    if (f->half)           flags |= WCF2_FLAG_RES_HALF;   /* amend. SS4 */
    hdr_out[7] = flags;
    memcpy(hdr_out + 8, &f->counter, 4);
    hdr_out[12] = 0;                                   /* slice_index */
    hdr_out[13] = (uint8_t)f->slice_count;
    hdr_out[14] = (uint8_t)f->quality;
    hdr_out[15] = 0;                                   /* colour_format */
    uint16_t uw = (uint16_t)f->width, uh = (uint16_t)f->height;
    memcpy(hdr_out + 16, &uw, 2);
    memcpy(hdr_out + 18, &uh, 2);
    memcpy(hdr_out + 20, &f->payload_len, 4);
    memcpy(hdr_out + 24, &f->tick_ms, 4);
    uint32_t crc = f->payload_len ? wcf_crc32(f->payload, f->payload_len) : 0;
    memcpy(hdr_out + 28, &crc, 4);
}
