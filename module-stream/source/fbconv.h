/* fbconv.h -- portable framebuffer -> upright RGB888 conversion.
 *
 * Pure functions, no console dependencies: host-tested in
 * module-stream/hosttest with synthetic buffers.
 *
 * The 3DS LCD framebuffers are stored rotated: the panel scans
 * along the short side, so each STORED ROW is one DISPLAY COLUMN.
 * Display pixel (x, y), top-left origin, lives at
 *
 *     base + x * stride + (239 - y) * bpp
 *
 * (stored element 0 is the bottom of the screen). stride is the
 * PDC's "framebuffer stride" register (bytes between stored rows);
 * it is normally 240 * bpp but is honoured as given.
 *
 * Pixel formats (low 3 bits of the PDC format register, same enum
 * as libctru's GSPGPU_FramebufferFormat). Byte order below is the
 * little-endian in-memory layout, cross-checked against the public
 * channel-extraction code in Luma3DS's Rosalina screenshot path
 * (reference only; this file is an independent implementation):
 *   0 RGBA8   u32  R<<24 | G<<16 | B<<8 | A     (memory: A B G R)
 *   1 BGR8    3 B  memory: B G R
 *   2 RGB565  u16  R<<11 | G<<5 | B
 *   3 RGB5A1  u16  R<<11 | G<<6 | B<<1 | A
 *   4 RGBA4   u16  R<<12 | G<<8 | B<<4 | A
 * Sub-8-bit channels expand by bit replication (5->8: v<<3|v>>2).
 *
 * Top-screen modes (PDC format register bits, as Rosalina reads
 * them): bit 5 = stereoscopic 3D (separate left/right buffers, 400
 * stored rows each); bit 6 = normal 2D (400 rows); neither = the
 * 800-px "wide" 2D mode (800 stored rows). A wide frame is box-
 * averaged 2:1 horizontally so the encoder always sees 400 px.
 *
 * Down-sampling (wide and/or half-res) is a box mean over expanded
 * RGB888 values with truncating integer division -- for the plain
 * half-res case exactly capture.h's 2x2 "acc / 4" contract.
 */
#ifndef FBCONV_H
#define FBCONV_H

#include <stdint.h>

enum {
    FB_FMT_RGBA8 = 0, FB_FMT_BGR8 = 1, FB_FMT_RGB565 = 2,
    FB_FMT_RGB5A1 = 3, FB_FMT_RGBA4 = 4
};

#define FB_REG_FMT_3D      (1u << 5)
#define FB_REG_FMT_NORMAL  (1u << 6)

struct FbDesc {
    const uint8_t *base;   /* stored row 0 */
    uint32_t fmt;          /* FB_FMT_* (low 3 bits of the register) */
    uint32_t stride;       /* bytes between stored rows */
    int rows;              /* stored rows: 400, 800 (top wide) or 320 */
};

/* Bytes per pixel for fmt (4,3,2,2,2), 0 if fmt is not a known format. */
int fbconv_bpp(uint32_t fmt);

/* Stored rows for a screen given its format REGISTER value:
 * bottom 320; top 400, or 800 in wide mode (neither bit 5 nor 6). */
int fbconv_rows(int screen, uint32_t fmt_reg);

/* Geometry sanity: NULL if (fmt, stride, rows) is convertible, else a
 * short reason token for the log (bad-format, stride-small, ...). */
const char *fbconv_check(uint32_t fmt, uint32_t stride, int rows);

/* Bytes spanned by the stored frame (what must be readable). */
uint32_t fbconv_frame_bytes(uint32_t fmt, uint32_t stride, int rows);

/* Convert one slice of the upright output frame.
 *   out_w  output width (400/320, or 200/160 half-res); rows must be
 *          out_w, 2*out_w or 4*out_w (horizontal box factor).
 *   half   0 = full res (240 lines), 1 = half res (120 lines, 2x
 *          vertical box).
 *   y0     first OUTPUT line of the slice; lines = slice height.
 * out receives lines rows of out_w * 3 bytes. Returns 0, or -1 if
 * the geometry is inconsistent (nothing written). */
int fbconv_slice(const struct FbDesc *d, int out_w, int half, int y0,
                 int lines, uint8_t *out);

/* Physical regions a framebuffer may live in (hardware round 1).
 * Returns FBCONV_REGION_VRAM / _FCRAM if [pa, pa+bytes) lies wholly
 * inside VRAM (0x18000000..0x18600000) or FCRAM (0x20000000..fcram_hi),
 * else 0. bytes == 0, a wrapping range, or fcram_hi below FCRAM's base
 * are all rejected. Pure, so the host tests pin it. */
#define FBCONV_VRAM_LO   0x18000000u
#define FBCONV_VRAM_HI   0x18600000u
#define FBCONV_FCRAM_LO  0x20000000u
#define FBCONV_REGION_VRAM  1
#define FBCONV_REGION_FCRAM 2
int fbconv_region(uint32_t pa, uint32_t bytes, uint32_t fcram_hi);

/* Full validation of one latched screen before any pixel is read:
 * format/stride/rows sane (fbconv_check), stride*rows fits a region,
 * pa 8-byte aligned. NULL if readable, else a reason token. */
const char *fbconv_validate(int screen, uint32_t pa, uint32_t fmt_reg,
                            uint32_t stride, uint32_t fcram_hi);

/* fb_burst=on (default off): aligned spans are copied 8 words per
 * loop through a plain (non-volatile) pointer so the compiler emits
 * LDM bursts instead of single LDRs. Same bytes, fewer bus
 * transactions on an uncached window. */
void fbconv_set_burst(int on);
/* Motion profile only. Select one column per half-res output column. */
void fbconv_set_motion(int on);

#endif
