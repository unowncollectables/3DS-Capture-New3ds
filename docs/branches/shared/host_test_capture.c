/* host_test_capture.c -- host proof for capture_real.inc.
 *
 * Fakes the register block and a VRAM framebuffer in ordinary memory,
 * fills the STORED (rotated) framebuffer using the layout formula
 * written independently here (element = x*240 + (239-y), from
 * lanes/s3-encopt565/src/fused565_arm.c), then checks that
 * capture_init + capture_slice return the upright picture that was
 * encoded. Tests RGB565 (fmt 2) and RGB8 (fmt 1), top + bottom.
 *
 * Build (from shared/):
 *   cc -DCAPTURE_HOST_TEST -I../../../module-stream/source \
 *      host_test_capture.c -o /tmp/host_test_capture && /tmp/host_test_capture
 * Expected: HOSTTEST PASS lines + exit 0.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

volatile uint8_t *g_test_reg_base;
volatile uint8_t *g_test_vram;

/* The branch TU under test is compiled separately and #includes the
 * .inc; here we do the same for the bit-31 flavour. The static-window
 * flavour differs only in pix_ptr()'s console branch, which the host
 * test cannot exercise (both flavours share the host pix_ptr). */
#define WINDOW_BIT31 1
#include "capture_real.inc"

/* register offsets within the fake block (PA - 0x10400468) */
#define OFF_TOP_A0  0x000
#define OFF_TOP_A1  0x004
#define OFF_TOP_FMT 0x008
#define OFF_TOP_SEL 0x010
#define OFF_TOP_STR 0x028
#define OFF_BOT_A0  0x100
#define OFF_BOT_A1  0x104
#define OFF_BOT_FMT 0x108
#define OFF_BOT_SEL 0x110
#define OFF_BOT_STR 0x128

static void set_reg(uint32_t off, uint32_t v) {
    memcpy((void *)(g_test_reg_base + off), &v, 4);
}

/* Encode display pixel (x,y) of a W x 240 screen into the stored
 * framebuffer at `fb` with the given format/stride. Independent
 * re-implementation of the stored layout for cross-checking. */
static void store_pixel(uint8_t *fb, int W, uint32_t fmt, uint32_t stride,
                        int x, int y, uint8_t r, uint8_t g, uint8_t b) {
    (void)W;
    uint32_t bpp = (fmt == 0) ? 4 : (fmt == 1) ? 3 : 2;
    size_t off = (size_t)x * stride + (size_t)(239 - y) * bpp;
    if (fmt == 1) { fb[off] = r; fb[off + 1] = g; fb[off + 2] = b; }
    else {
        uint32_t v = ((uint32_t)(r >> 3) << 11) | ((uint32_t)(g >> 2) << 5) | (uint32_t)(b >> 3);
        fb[off] = (uint8_t)(v & 0xFF); fb[off + 1] = (uint8_t)((v >> 8) & 0xFF);
    }
}

static int check_screen(int screen, uint32_t fmt) {
    int W = screen ? 320 : 400;
    uint32_t bpp = (fmt == 1) ? 3 : 2;
    uint32_t stride = 240 * bpp;
    uint32_t pa = 0x18000000u + (screen ? 0x200000u : 0);
    uint8_t *fb = (uint8_t *)g_test_vram + (pa - 0x18000000u);
    memset(fb, 0, (size_t)W * stride);
    /* test picture: pixel (x,y) = (x&0xFF, y&0xFF, (x^y)&0xFF) */
    for (int y = 0; y < 240; y++)
        for (int x = 0; x < W; x++)
            store_pixel(fb, W, fmt, stride, x, y,
                        (uint8_t)x, (uint8_t)y, (uint8_t)(x ^ y));
    /* capture_init() sanity-checks BOTH screens, so the other
     * screen always gets a valid (blank) register set too. */
    {
        uint32_t opa = 0x18000000u + (screen ? 0 : 0x200000u);
        if (screen == 0) {
            set_reg(OFF_BOT_A0, opa); set_reg(OFF_BOT_A1, opa);
            set_reg(OFF_BOT_FMT, fmt); set_reg(OFF_BOT_SEL, 0);
            set_reg(OFF_BOT_STR, stride);
        } else {
            set_reg(OFF_TOP_A0, opa); set_reg(OFF_TOP_A1, opa);
            set_reg(OFF_TOP_FMT, fmt); set_reg(OFF_TOP_SEL, 0);
            set_reg(OFF_TOP_STR, stride);
        }
    }
    if (screen == 0) {
        set_reg(OFF_TOP_A0, pa); set_reg(OFF_TOP_A1, pa);
        set_reg(OFF_TOP_FMT, fmt); set_reg(OFF_TOP_SEL, 0);
        set_reg(OFF_TOP_STR, stride);
    } else {
        set_reg(OFF_BOT_A0, pa); set_reg(OFF_BOT_A1, pa);
        set_reg(OFF_BOT_FMT, fmt); set_reg(OFF_BOT_SEL, 0);
        set_reg(OFF_BOT_STR, stride);
    }
    if (capture_init() != 0) { printf("FAIL init screen=%d fmt=%u\n", screen, fmt); return 1; }
    static uint8_t out[400 * 32 * 3];
    int bad = 0;
    for (int slice = 0; slice < 8 && !bad; slice++) {
        capture_slice(screen, slice, 0, out);
        int lines = (slice == 7) ? 16 : 32;
        for (int y = 0; y < lines && !bad; y++) {
            int gy = slice * 32 + y;
            for (int x = 0; x < W; x++) {
                uint8_t *p = out + ((size_t)y * W + x) * 3;
                /* 565 quantisation: compare against expanded values */
                uint8_t er = (uint8_t)x, eg = (uint8_t)gy, eb = (uint8_t)(x ^ gy);
                if (fmt == 2) {
                    uint32_t r5 = er >> 3, g6 = eg >> 2, b5 = eb >> 3;
                    er = (uint8_t)((r5 << 3) | (r5 >> 2));
                    eg = (uint8_t)((g6 << 2) | (g6 >> 4));
                    eb = (uint8_t)((b5 << 3) | (b5 >> 2));
                }
                if (p[0] != er || p[1] != eg || p[2] != eb) {
                    printf("FAIL screen=%d fmt=%u at (%d,%d): got %u,%u,%u want %u,%u,%u\n",
                           screen, fmt, x, gy, p[0], p[1], p[2], er, eg, eb);
                    bad = 1; break;
                }
            }
        }
    }
    if (!bad) printf("HOSTTEST PASS screen=%d fmt=%u\n", screen, fmt);
    return bad;
}

int main(void) {
    static uint8_t regs[0x200];
    static uint8_t vram[0x600000];
    g_test_reg_base = regs;
    g_test_vram = vram;
    int rc = 0;
    rc |= check_screen(0, 2);
    rc |= check_screen(1, 2);
    rc |= check_screen(0, 1);
    printf(rc ? "HOSTTEST FAIL\n" : "HOSTTEST ALL PASS\n");
    return rc;
}
