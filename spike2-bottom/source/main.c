// witnesscast-spike2-bottom -- SPIKE #2 (SD-card .3dsx ONLY, no NAND writes)
// Proves: draw -> grab TOP *and* BOTTOM framebuffers -> TCP (port 39733)
//         -> PC viewer showing both screens.
// NOT a sysmodule. It streams only its OWN two screens.
// Wire format WCF2 (see SPIKE2-BOTTOM.md): the Spike #1 WCF1 20-byte header
// is unchanged; frames ALTERNATE between screens on the one connection.
//   format=1: TOP    400x240 BGR8-rotated, payload 288000 (byte-identical
//             in shape to Spike #1 WCF1 top frames)
//   format=2: BOTTOM 320x240 BGR8-rotated, payload 230400
// Exit: START. Removal: delete /3ds/witnesscast-spike2-bottom/ from the SD card.
#include <3ds.h>
#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <malloc.h>
#include <unistd.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>

#define PORT 39733
#define TOP_W 400
#define BOT_W 320
#define SCR_H 240
#define TOP_BYTES (TOP_W * SCR_H * 3)   // 288000
#define BOT_BYTES (BOT_W * SCR_H * 3)   // 230400
#define FMT_TOP 1
#define FMT_BOT 2
#define SOC_SIZE 0x100000

static u32 *socBuf = NULL;
static int listenSock = -1, clientSock = -1;

// Self-test health log: plain SD file INSIDE the app's own folder (no NAND).
// Path: sdmc:/3ds/witnesscast-spike2-bottom/spike2.log
#define LOG_PATH "sdmc:/3ds/witnesscast-spike2-bottom/spike2.log"
static FILE *logFile = NULL;
static u64 bootTick = 0;
static u32 curFrame = 0;
static void slog(const char *fmt, ...) {
    if (!logFile) return;
    double secs = bootTick ? (double)(svcGetSystemTick() - bootTick) / 268111856.0 : 0.0;
    fprintf(logFile, "[%8.2fs frame %lu] ", secs, (unsigned long)curFrame);
    va_list ap; va_start(ap, fmt); vfprintf(logFile, fmt, ap); va_end(ap);
    fputc('\n', logFile);
    fflush(logFile); // flush every line: a crash must not lose the evidence
}

// Both 3DS framebuffers (BGR8, via gfxInitDefault) are stored rotated:
// screen (x:0..w-1 left->right, y:0..239 top->bottom) lives at
// byte offset ((x*240) + (239-y)) * 3, bytes [B,G,R]. Same mapping as
// Spike #1 for the top screen; the bottom screen uses it with w=320.
// The PC viewer inverts exactly this mapping (see pc_viewer.py).
static inline void px(u8 *fb, int w, int x, int y, u8 r, u8 g, u8 b) {
    if (x < 0 || x >= w || y < 0 || y >= SCR_H) return;
    u32 i = ((u32)x * SCR_H + (u32)(SCR_H - 1 - y)) * 3;
    fb[i] = b; fb[i + 1] = g; fb[i + 2] = r;
}
static void rect(u8 *fb, int w, int x, int y, int rw, int rh, u8 r, u8 g, u8 b) {
    for (int yy = y; yy < y + rh; yy++) for (int xx = x; xx < x + rw; xx++) px(fb, w, xx, yy, r, g, b);
}

// TOP pattern: identical in spirit to Spike #1 (8 vertical colour bars,
// sweeping vertical white bar, bouncing orange box, 16-bit binary counter
// along the bottom in green). Counter value = top stream sequence number.
static void draw_top(u8 *fb, u32 frame, u32 topSeq) {
    memset(fb, 0, TOP_BYTES);
    static const u8 bars[8][3] = {{255,255,255},{255,255,0},{0,255,255},{0,255,0},
                                  {255,0,255},{255,0,0},{0,0,255},{0,0,0}};
    for (int i = 0; i < 8; i++) rect(fb, TOP_W, i * 50, 0, 50, 160, bars[i][0], bars[i][1], bars[i][2]);
    rect(fb, TOP_W, (int)(frame % TOP_W), 0, 6, 240, 255, 255, 255);
    int bx = (int)((frame * 3) % 340), by = (int)(100 + 60 * ((frame / 60) % 2 ? 1 : -1) * ((frame % 60) / 60.0f));
    if (by < 165) by = 165;
    if (by > 195) by = 195;
    rect(fb, TOP_W, bx, by, 40, 40, 255, 128, 0);
    for (int i = 0; i < 16; i++)
        rect(fb, TOP_W, 10 + i * 22, 215, 16, 16, (topSeq >> i) & 1 ? 0 : 60, (topSeq >> i) & 1 ? 255 : 60, (topSeq >> i) & 1 ? 0 : 60);
}

// BOTTOM pattern: deliberately UNMISTAKABLE vs the top screen --
// 6 HORIZONTAL stripes in a different palette, a sweeping HORIZONTAL
// white bar, a bouncing CYAN box, a yellow border, and its OWN 16-bit
// binary counter (magenta set / dark navy clear, tighter pitch to fit
// 320 px: blocks 14x14 at x=8+i*19, y=218). Counter = bottom stream seq.
static void draw_bottom(u8 *fb, u32 frame, u32 botSeq) {
    memset(fb, 0, BOT_BYTES);
    static const u8 stripes[6][3] = {{128,0,255},{255,0,128},{0,128,255},
                                     {0,255,128},{128,255,0},{255,64,0}};
    for (int i = 0; i < 6; i++) rect(fb, BOT_W, 0, i * 40, BOT_W, 40, stripes[i][0], stripes[i][1], stripes[i][2]);
    rect(fb, BOT_W, 0, (int)(frame % SCR_H), BOT_W, 6, 255, 255, 255); // horizontal sweep
    int bx = (int)((frame * 5) % 260), by = (int)((frame * 2) % 160);
    rect(fb, BOT_W, bx, by, 40, 40, 0, 200, 255);                        // cyan box
    // yellow border (drawn after stripes/sweep/box so it always reads as "bottom")
    rect(fb, BOT_W, 0, 0, BOT_W, 4, 255, 255, 0);
    rect(fb, BOT_W, 0, SCR_H - 4, BOT_W, 4, 255, 255, 0);
    rect(fb, BOT_W, 0, 0, 4, SCR_H, 255, 255, 0);
    rect(fb, BOT_W, BOT_W - 4, 0, 4, SCR_H, 255, 255, 0);
    for (int i = 0; i < 16; i++)
        rect(fb, BOT_W, 8 + i * 19, 218, 14, 14, (botSeq >> i) & 1 ? 255 : 20, (botSeq >> i) & 1 ? 0 : 20, (botSeq >> i) & 1 ? 200 : 80);
}

static int lastSendErr = 0;
static int send_all(int s, const void *buf, size_t len) {
    const u8 *p = buf;
    while (len) { ssize_t n = send(s, p, len, 0); if (n <= 0) { lastSendErr = errno; return -1; } p += n; len -= (size_t)n; }
    return 0;
}

// WCF2 header, 20 bytes, all integers little-endian (same layout as WCF1):
// char[4] magic "WCF1"; u32 width; u32 height;
// u32 format (1 = TOP BGR8-rotated, 2 = BOTTOM BGR8-rotated);
// u32 payload_len (288000 top / 230400 bottom)
static int send_frame(int s, const u8 *fb, int fmt) {
    u32 hdr[5]; memcpy(hdr, "WCF1", 4);
    hdr[1] = (fmt == FMT_TOP) ? TOP_W : BOT_W;
    hdr[2] = SCR_H; hdr[3] = (u32)fmt;
    hdr[4] = (fmt == FMT_TOP) ? TOP_BYTES : BOT_BYTES;
    if (send_all(s, hdr, sizeof(hdr)) < 0) return -1;
    return send_all(s, fb, hdr[4]);
}

int main(void) {
    bootTick = svcGetSystemTick();
    gfxInitDefault();   // default format = BGR8 for BOTH screens.
    // NOTE: no consoleInit on the bottom screen any more -- the bottom
    // framebuffer is a streamed picture now, not a text console. The
    // console IP is in spike2.log and the PC viewer finds the console
    // with --probe, so no on-screen text is needed.

    logFile = fopen(LOG_PATH, "w");
    slog("BOOT witnesscast-spike2-bottom SPIKE#2 protocol WCF2 port %d top %dx%d fmt=%d payload=%d bottom %dx%d fmt=%d payload=%d alternating",
         PORT, TOP_W, SCR_H, FMT_TOP, TOP_BYTES, BOT_W, SCR_H, FMT_BOT, BOT_BYTES);

    socBuf = (u32 *)memalign(0x1000, SOC_SIZE);
    Result rc = socBuf ? socInit(socBuf, SOC_SIZE) : -1;
    slog("socInit result=0x%08lX buffer=%s", (unsigned long)rc, socBuf ? "ok" : "NULL");
    if (rc == 0) {
        const char *ip = inet_ntoa((struct in_addr){gethostid()});
        slog("IP %s", ip);
        listenSock = socket(AF_INET, SOCK_STREAM, 0);
        struct sockaddr_in a = {0};
        a.sin_family = AF_INET; a.sin_port = htons(PORT); a.sin_addr.s_addr = INADDR_ANY;
        int brc = bind(listenSock, (struct sockaddr *)&a, sizeof(a));
        int lrc = listen(listenSock, 1);
        fcntl(listenSock, F_SETFL, O_NONBLOCK);
        slog("TCP server listening on %d (socket=%d bind=%d listen=%d errno=%d)", PORT, listenSock, brc, lrc, errno);
    }

    u32 frame = 0;
    u64 lastTick = svcGetSystemTick(), fpsFrames = 0;
    u64 topSent = 0, botSent = 0, topSecond = 0, botSecond = 0;
    u32 topSeq = 0, botSeq = 0;
    int nextFmt = FMT_TOP; // stream alternates TOP, BOTTOM, TOP, ...
    while (aptMainLoop()) {
        hidScanInput();
        if (hidKeysDown() & KEY_START) break;
        u8 *fbTop = gfxGetFramebuffer(GFX_TOP, GFX_LEFT, NULL, NULL);
        u8 *fbBot = gfxGetFramebuffer(GFX_BOTTOM, GFX_LEFT, NULL, NULL);
        // Each screen's counter shows the sequence number its NEXT streamed
        // frame will carry, so a viewer decoding counters sees +1 per
        // received frame of that screen despite the alternation.
        draw_top(fbTop, frame, topSeq);
        draw_bottom(fbBot, frame, botSeq);
        gfxFlushBuffers(); gfxSwapBuffers();

        curFrame = frame;
        if (listenSock >= 0) {
            if (clientSock < 0) {
                struct sockaddr_in ca; socklen_t cl = sizeof(ca);
                clientSock = accept(listenSock, (struct sockaddr *)&ca, &cl); // non-blocking listen sock
                if (clientSock >= 0) slog("CLIENT CONNECT from %s", inet_ntoa(ca.sin_addr));
            } else {
                int fmt = nextFmt;
                const u8 *fb = (fmt == FMT_TOP) ? fbTop : fbBot;
                if (send_frame(clientSock, fb, fmt) < 0) {
                    slog("CLIENT DISCONNECT / SEND ERROR screen=%s errno=%d -- back to accept()",
                         fmt == FMT_TOP ? "top" : "bottom", lastSendErr);
                    close(clientSock); clientSock = -1;
                } else {
                    if (fmt == FMT_TOP) { topSent++; topSecond++; topSeq++; }
                    else                { botSent++; botSecond++; botSeq++; }
                    nextFmt = (fmt == FMT_TOP) ? FMT_BOT : FMT_TOP;
                }
            }
        }
        frame++; fpsFrames++;
        u64 now = svcGetSystemTick();
        if (now - lastTick >= 268111856ULL) { // ~1 s (268.111856 MHz)
            slog("TICK frames_total=%lu top_sent_total=%lu bottom_sent_total=%lu fps_loop=%lu fps_sent_top=%lu fps_sent_bottom=%lu client=%s",
                 (unsigned long)frame, (unsigned long)topSent, (unsigned long)botSent,
                 (unsigned long)fpsFrames, (unsigned long)topSecond, (unsigned long)botSecond,
                 clientSock >= 0 ? "connected" : "none");
            lastTick = now; fpsFrames = 0; topSecond = 0; botSecond = 0;
        }
        gspWaitForVBlank();
    }
    slog("CLEAN EXIT via START frames_total=%lu top_sent_total=%lu bottom_sent_total=%lu",
         (unsigned long)frame, (unsigned long)topSent, (unsigned long)botSent);
    if (logFile) fclose(logFile);
    if (clientSock >= 0) close(clientSock);
    if (listenSock >= 0) close(listenSock);
    socExit(); gfxExit();
    return 0;
}
