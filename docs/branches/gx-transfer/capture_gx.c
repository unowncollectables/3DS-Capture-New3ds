/* capture_gx.c -- SCAFFOLD ONLY, not linked into any build.
 *
 * GX DisplayTransfer capture behind module-stream's capture.h:
 * per frame, TryAcquireRight (raw IPC 0x00150002, non-blocking) ->
 * relay-queue registration -> GX cmd 3 transfer from the working
 * window VA into our own linear buffer -> ReleaseRight immediately
 * -> de-rotate/convert from our own buffer via the shared
 * conversion in lanes/s7-branches/shared/capture_real.inc's terms
 * (this scaffold keeps its own copy of the pixel conversion; the
 * integration step in BRIEF.md replaces it with the shared .inc).
 *
 * Machinery is probe2's V6, adapted (AUDIT-4 §5 verified the probe
 * original: TryAcquireRight is the only right call, ReleaseRight is
 * unconditional in straight-line code after the transfer attempt).
 *
 * Why scaffold-only: the streaming module's exheader has NO
 * gsp::Gpu grant; adding one is Nate's grant decision (see
 * gsp-info/BRIEF.md -- the two branches share that decision). Also
 * the transfer holds the GPU right per frame, a coexistence
 * question (DESIGN §5.5) the probe cannot answer. BRIEF.md has the
 * cold-executable steps.
 *
 * §0: opens no archive, writes no file. The GX destination is this
 * module's own linearAlloc'd buffer -- never a window address.
 * The transfer SOURCE is a window VA the GPU reads; our CPU never
 * writes through any window pointer (there is none in this file).
 */
#include "capture.h"
#include <3ds.h>
#include <3ds/ipc.h>
#include <3ds/allocator/mappable.h>
#include <string.h>

#define FB_BYTES 192000u
#define VRAM_LO 0x18000000u
#define VRAM_HI 0x18600000u
#define STATIC_VRAM_VA 0x1F000000u

static Handle g_gsp;
static int g_gsp_ok;
static uint8_t *g_frame_buf;      /* own linear buffer (GX dest) */
static uint32_t g_src_va;         /* static-window VA of top fb */
static uint32_t g_fmt = 2, g_stride = 480;

static Result raw_try_acquire_right(void) {
    uint32_t *cmdbuf = getThreadCommandBuffer();
    cmdbuf[0] = IPC_MakeHeader(0x15, 1, 2);
    cmdbuf[1] = 0;
    cmdbuf[2] = IPC_Desc_SharedHandles(1);
    cmdbuf[3] = CUR_PROCESS_HANDLE;
    Result ret = svcSendSyncRequest(g_gsp);
    if (R_FAILED(ret)) return ret;
    return (Result)cmdbuf[1];
}
static Result raw_release_right(void) {
    uint32_t *cmdbuf = getThreadCommandBuffer();
    cmdbuf[0] = IPC_MakeHeader(0x17, 0, 0);
    Result ret = svcSendSyncRequest(g_gsp);
    if (R_FAILED(ret)) return ret;
    return (Result)cmdbuf[1];
}
static Result raw_register_relay(Handle evt, Handle *out_mem, uint8_t *out_tid) {
    uint32_t *cmdbuf = getThreadCommandBuffer();
    cmdbuf[0] = IPC_MakeHeader(0x13, 1, 2);
    cmdbuf[1] = 1;
    cmdbuf[2] = IPC_Desc_SharedHandles(1);
    cmdbuf[3] = evt;
    Result ret = svcSendSyncRequest(g_gsp);
    if (R_FAILED(ret)) return ret;
    ret = (Result)cmdbuf[1];
    if (R_SUCCEEDED(ret)) {
        if (out_tid) *out_tid = (uint8_t)(cmdbuf[2] & 0xFF);
        if (out_mem) *out_mem = cmdbuf[4];
    }
    return ret;
}
static Result raw_unregister_relay(void) {
    uint32_t *cmdbuf = getThreadCommandBuffer();
    cmdbuf[0] = IPC_MakeHeader(0x14, 0, 0);
    Result ret = svcSendSyncRequest(g_gsp);
    if (R_FAILED(ret)) return ret;
    return (Result)cmdbuf[1];
}
static Result raw_trigger_queue(void) {
    uint32_t *cmdbuf = getThreadCommandBuffer();
    cmdbuf[0] = IPC_MakeHeader(0xC, 0, 0);
    Result ret = svcSendSyncRequest(g_gsp);
    if (R_FAILED(ret)) return ret;
    return (Result)cmdbuf[1];
}
static Result gx_submit(uint8_t *shared, uint8_t tid, const uint32_t gxcmd[8]) {
    uint32_t *queue = (uint32_t *)(shared + 0x800 + tid * 0x200);
    uint32_t header = (uint32_t)__ldrex((int32_t *)queue);
    uint8_t index = (uint8_t)(header & 0xFF);
    uint8_t total = (uint8_t)((header >> 8) & 0xFF);
    if (total >= 15) return (Result)0xDEAD0002;
    uint8_t next = (uint8_t)((index + total) % 15);
    memcpy(&queue[8 * (1 + next)], gxcmd, 0x20);
    __dsb();
    total++;
    header = (header & 0xFFFF00FF) | ((uint32_t)total << 8);
    while (1) {
        if (!__strex((int32_t *)queue, (int32_t)header)) break;
        header = (uint32_t)__ldrex((int32_t *)queue);
        total = (uint8_t)(((header & 0xFF00) >> 8) + 1);
        header = (header & 0xFFFF00FF) | (((uint32_t)total << 8) & 0xFF00);
    }
    if (total == 1) return raw_trigger_queue();
    return 0;
}

/* capture.h geometry (top-screen-only scaffold; bottom is BRIEF §4) */
int capture_width(int screen)  { return screen == CAPTURE_SCREEN_BOTTOM ? 320 : 400; }
int capture_height(int screen) { (void)screen; return 240; }
int capture_slice_lines(int slice) { return slice == 7 ? 16 : 32; }
int capture_frame_width(int screen, int half) { return half ? capture_width(screen) / 2 : capture_width(screen); }
int capture_frame_height(int screen, int half) { return half ? capture_height(screen) / 2 : capture_height(screen); }
int capture_slice_count(int half) { return half ? CAPTURE_SLICES_HALF : CAPTURE_SLICES; }
int capture_slice_lines_h(int slice, int half) { if (!half) return capture_slice_lines(slice); return slice == 3 ? 24 : 32; }

/* gx_set_source: the integration step calls this with the winning
 * address source (bit-31 register read PA in VRAM, per probe2 V6's
 * src_kind preference order: static-window VA first). */
void gx_set_source(uint32_t top_pa, uint32_t fmt, uint32_t stride) {
    if (top_pa >= VRAM_LO && top_pa < VRAM_HI)
        g_src_va = STATIC_VRAM_VA + (top_pa - VRAM_LO);
    g_fmt = fmt; g_stride = stride;
}

int capture_init(void) {
    bool registered = false;
    srvIsServiceRegistered(&registered, "gsp::Gpu");
    if (!registered) return -1;
    if (R_FAILED(srvGetServiceHandle(&g_gsp, "gsp::Gpu"))) return -1;
    g_gsp_ok = 1;
    g_frame_buf = (uint8_t *)linearAlloc(FB_BYTES);
    return g_frame_buf ? 0 : -1;
}

/* Transfer the current top frame into g_frame_buf.
 * Returns 0 on drained-queue + nonzero evidence (probe2 D5 rule). */
static int gx_fetch_frame(void) {
    if (!g_gsp_ok || !g_src_va) return -1;
    Result ra = raw_try_acquire_right();
    if (R_FAILED(ra)) return -2;               /* right unavailable: SKIP, never block */
    Handle evt = 0, memh = 0;
    uint8_t tid = 0;
    uint8_t *shared = NULL;
    Result stage = svcCreateEvent(&evt, RESET_ONESHOT);
    if (R_SUCCEEDED(stage)) stage = raw_register_relay(evt, &memh, &tid);
    if (R_SUCCEEDED(stage)) {
        shared = (uint8_t *)mappableAlloc(0x1000);
        if (shared) stage = svcMapMemoryBlock(memh, (uint32_t)shared,
                                              MEMPERM_READWRITE, MEMPERM_READWRITE);
        else stage = (Result)0xDEAD0003;
    }
    Result gr = stage;
    int done = 0;
    if (R_SUCCEEDED(stage)) {
        uint32_t in_fmt;
        switch (g_fmt & 7) {
            case 0: in_fmt = GX_TRANSFER_FMT_RGBA8; break;
            case 1: in_fmt = GX_TRANSFER_FMT_RGB8; break;
            case 3: in_fmt = GX_TRANSFER_FMT_RGB5A1; break;
            case 4: in_fmt = GX_TRANSFER_FMT_RGBA4; break;
            default: in_fmt = GX_TRANSFER_FMT_RGB565; break;
        }
        uint32_t flags = GX_TRANSFER_FLIP_VERT(0) | GX_TRANSFER_OUT_TILED(0) |
            GX_TRANSFER_RAW_COPY(0) | GX_TRANSFER_IN_FORMAT(in_fmt) |
            GX_TRANSFER_OUT_FORMAT(GX_TRANSFER_FMT_RGB565) |
            GX_TRANSFER_SCALING(GX_TRANSFER_SCALE_NO);
        memset(g_frame_buf, 0, FB_BYTES);
        svcFlushProcessDataCache(CUR_PROCESS_HANDLE, (uint32_t)g_frame_buf, FB_BYTES);
        uint32_t gxcmd[8];
        gxcmd[0] = 0x01000100u | 0x03u;
        gxcmd[1] = g_src_va;
        gxcmd[2] = (uint32_t)g_frame_buf;      /* VA of OUR buffer */
        gxcmd[3] = GX_BUFFER_DIM(240, 400);
        gxcmd[4] = GX_BUFFER_DIM(240, 400);
        gxcmd[5] = flags;
        gxcmd[6] = gxcmd[7] = 0;
        gr = gx_submit(shared, tid, gxcmd);
        if (R_SUCCEEDED(gr)) {
            uint32_t waited = 0;
            while (waited < 2000) {
                uint32_t *q = (uint32_t *)(shared + 0x800 + tid * 0x200);
                if (((*q >> 8) & 0xFF) == 0) { done = 1; break; }
                svcWaitSynchronization(evt, 100000000LL);
                waited += 100;
            }
            if (!done) gr = (Result)0xDEAD0001;   /* queue-timeout */
        }
    }
    if (shared) { svcUnmapMemoryBlock(memh, (uint32_t)shared); mappableFree(shared); }
    if (memh) { raw_unregister_relay(); svcCloseHandle(memh); }
    if (evt) svcCloseHandle(evt);
    raw_release_right();                          /* unconditional, straight-line */
    if (!done || R_FAILED(gr)) return -3;
    svcInvalidateProcessDataCache(CUR_PROCESS_HANDLE, (uint32_t)g_frame_buf, FB_BYTES);
    return 0;
}

/* NOTE: fetch-per-slice is wrong for a live frame (tearing across
 * slices); the integration step (BRIEF.md §3) fetches once per frame
 * into g_frame_buf and serves all 8 slices from it. This scaffold's
 * capture_slice fetches on slice 0 and serves slices from the fetched
 * buffer -- the intended shape, stated here so nobody "fixes" it
 * into per-slice fetches. */
static int g_have_frame;
void capture_slice(int screen, int slice, uint32_t seq, uint8_t *out) {
    (void)seq;
    int w = capture_width(screen);
    int lines = capture_slice_lines(slice);
    int y0 = slice * 32;
    if (screen != CAPTURE_SCREEN_TOP) { memset(out, 0, (size_t)w * lines * 3); return; }
    if (slice == 0) g_have_frame = (gx_fetch_frame() == 0);
    if (!g_have_frame) { memset(out, 0, (size_t)w * lines * 3); return; }
    /* g_frame_buf now holds the stored (rotated) RGB565 frame:
     * element (x,y) at x*g_stride + (239-y)*2 -- same layout and
     * bit-replication expansion as shared/capture_real.inc. */
    for (int y = 0; y < lines; y++) {
        uint8_t *row = out + (size_t)y * (size_t)w * 3;
        for (int x = 0; x < w; x++) {
            size_t off = (size_t)x * g_stride + (size_t)(239 - (y0 + y)) * 2;
            uint32_t v = (uint32_t)g_frame_buf[off] | ((uint32_t)g_frame_buf[off + 1] << 8);
            uint32_t r = (v >> 11) & 0x1F, g = (v >> 5) & 0x3F, b = v & 0x1F;
            row[x * 3 + 0] = (uint8_t)((r << 3) | (r >> 2));
            row[x * 3 + 1] = (uint8_t)((g << 2) | (g >> 4));
            row[x * 3 + 2] = (uint8_t)((b << 3) | (b >> 2));
        }
    }
}
void capture_slice_scaled(int screen, int slice, uint32_t seq, int half, uint8_t *out) {
    /* Scaffold: half-res falls back to full-res slice shape is NOT
     * acceptable to the wire (geometry would lie). Until BRIEF §3's
     * integration adds the box-mean path from capture_real.inc,
     * half-res requests return black at correct half geometry. */
    if (!half) { capture_slice(screen, slice, seq, out); return; }
    int ow = capture_frame_width(screen, 1);
    int lines = capture_slice_lines_h(slice, 1);
    memset(out, 0, (size_t)ow * lines * 3);
}
uint64_t capture_checksum(int screen) {
    static uint8_t buf[400 * 32 * 3];
    capture_slice(screen, 0, 0, buf);
    size_t n = (size_t)capture_width(screen) * 32 * 3;
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 1099511628211ULL; }
    return h;
}
