/* capture_gspinfo.c -- SCAFFOLD ONLY, not linked into any build.
 *
 * Address-discovery half of a gsp-info streamer variant: raw IPC
 * ImportDisplayCaptureInfo (gsp::Gpu cmd 0x00180000) on our own
 * srv session -- no gspInit, no GPU right -- exactly probe2's V5
 * (lanes/s3-probe2/module-probe2/source/main.c, AUDIT-4 §5).
 *
 * Why this is a scaffold and not a pre-built CXI: the streaming
 * module's exheader grants {srv:, fs:USER, soc:U} -- it has NO
 * gsp::Gpu. Adding a service is a grant change, which under this
 * project's discipline is Nate's decision (same class as the audio
 * B2 SVC check, lanes/s7-branches/dsp-audio/B2-CHECK.md). This file
 * exists so the post-decision build is a drop-in, not a design round.
 * See BRIEF.md in this folder for the cold-executable build steps.
 *
 * §0: this file opens no archive and writes no file. Its only
 * external effect is one IPC request on a session it opens and
 * closes itself.
 */
#include <3ds.h>
#include <3ds/ipc.h>
#include <string.h>

struct GspFbGeom {
    uint32_t top_pa, bottom_pa;   /* translated from returned VAs */
    uint32_t top_fmt, top_stride, bot_fmt, bot_stride;
};

/* Translate a GSP-returned framebuffer VA back to a PA, exactly as
 * probe2's gsp-info-xcheck does: VRAM static window
 * (0x1F000000-0x1F5FFFFF -> PA 0x18000000+) or BASE linear window
 * (0x30000000-0x3FFFFFFF -> PA = VA - 0x10000000). 0 = untranslatable. */
static uint32_t va_to_pa(uint32_t va) {
    if (va >= 0x1F000000u && va < 0x1F600000u) return va - 0x1F000000u + 0x18000000u;
    if (va >= 0x30000000u && va < 0x40000000u) return va - 0x10000000u;
    return 0;
}

/* One-shot discovery. Returns 0 and fills *out on success.
 * The caller pairs the returned PAs with a pixel path (static-window
 * reads, per BRIEF.md §2) -- this function reads no pixels itself. */
int gspinfo_discover(struct GspFbGeom *out) {
    bool registered = false;
    srvIsServiceRegistered(&registered, "gsp::Gpu");
    if (!registered) return -1;
    Handle gsp = 0;
    Result r = srvGetServiceHandle(&gsp, "gsp::Gpu");
    if (R_FAILED(r)) return -2;

    uint32_t *cmdbuf = getThreadCommandBuffer();
    cmdbuf[0] = IPC_MakeHeader(0x18, 0, 0);   /* ImportDisplayCaptureInfo */
    r = svcSendSyncRequest(gsp);
    if (R_SUCCEEDED(r)) r = (Result)cmdbuf[1];
    if (R_SUCCEEDED(r)) {
        GSPGPU_CaptureInfo info;
        memcpy(&info, &cmdbuf[2], 0x20);
        memset(out, 0, sizeof(*out));
        out->top_pa = va_to_pa((uint32_t)info.screencapture[0].framebuf0_vaddr);
        out->bottom_pa = va_to_pa((uint32_t)info.screencapture[1].framebuf0_vaddr);
        out->top_fmt = info.screencapture[0].format;
        out->top_stride = info.screencapture[0].framebuf_widthbytesize;
        out->bot_fmt = info.screencapture[1].format;
        out->bot_stride = info.screencapture[1].framebuf_widthbytesize;
        if (!out->top_pa) r = -3;
    }
    svcCloseHandle(gsp);
    return R_SUCCEEDED(r) ? 0 : -4;
}
