// witnesscast-spike -- SPIKE #1 + SPIKE #2 discovery responder (SD-card
// .3dsx ONLY, no NAND writes)
// Proves: draw -> grab TOP framebuffer -> TCP (port 39733) -> PC viewer.
// SPIKE #2 adds the console-side discovery responder (source/probe.c):
// UDP 39734 answers unicast WCFP? probes per DESIGN.md section 4.2 --
// discovery does NOT depend on broadcast. WCF1 TCP data path untouched.
// NOT a sysmodule. It streams only its OWN top screen.
// Exit: START. Removal: delete /3ds/witnesscast-spike/ from the SD card.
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
#include "probe.h"

#define PORT 39733
#define W 400
#define H 240
#define FB_BYTES (W * H * 3)          // BGR8: 288000 bytes
#define SOC_SIZE 0x100000

static u32 *socBuf = NULL;
static int listenSock = -1, clientSock = -1;
static u32 probesAnswered = 0;

// Self-test health log: plain SD file INSIDE the app's own folder, so it is
// deleted with the folder and touches nothing else (no NAND, ever).
// Path: sdmc:/3ds/witnesscast-spike/spike.log
// Purpose: if the picture fails on hardware, this log shows exactly which
// link broke (socInit / IP / listen / connect / send / exit).
#define LOG_PATH "sdmc:/3ds/witnesscast-spike/spike.log"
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

// Discovery responder log hook (probe.c calls this per answered probe):
// one spike.log line per answered probe, with the prober's source IP.
static void probe_log_cb(void *ctx, const char *src_ip) {
    (void)ctx;
    slog("PROBE answered discovery probe from %s (udp=%d tcp=%d version=%d)",
         src_ip, PROBE_UDP_PORT, PORT, PROBE_PROTOCOL_VERSION);
}

// 3DS top fb (BGR8, via gfxInitDefault) is stored rotated:
// screen (x:0..399 left->right, y:0..239 top->bottom) lives at
// byte offset ((x*240) + (239-y)) * 3, bytes [B,G,R].
// The PC viewer inverts exactly this mapping (see pc_viewer.py).
static inline void px(u8 *fb, int x, int y, u8 r, u8 g, u8 b) {
    if (x < 0 || x >= W || y < 0 || y >= H) return;
    u32 i = ((u32)x * H + (u32)(H - 1 - y)) * 3;
    fb[i] = b; fb[i + 1] = g; fb[i + 2] = r;
}
static void rect(u8 *fb, int x, int y, int w, int h, u8 r, u8 g, u8 b) {
    for (int yy = y; yy < y + h; yy++) for (int xx = x; xx < x + w; xx++) px(fb, xx, yy, r, g, b);
}

static void draw_pattern(u8 *fb, u32 frame) {
    memset(fb, 0, FB_BYTES);
    // 8 vertical colour bars
    static const u8 bars[8][3] = {{255,255,255},{255,255,0},{0,255,255},{0,255,0},
                                  {255,0,255},{255,0,0},{0,0,255},{0,0,0}};
    for (int i = 0; i < 8; i++) rect(fb, i * 50, 0, 50, 160, bars[i][0], bars[i][1], bars[i][2]);
    // sweeping vertical white bar (x encodes time)
    rect(fb, (int)(frame % W), 0, 6, 240, 255, 255, 255);
    // bouncing box (position encodes time)
    int bx = (int)((frame * 3) % 340), by = (int)(100 + 60 * ((frame / 60) % 2 ? 1 : -1) * ((frame % 60) / 60.0f));
    if (by < 165) by = 165;
    if (by > 195) by = 195;
    rect(fb, bx, by, 40, 40, 255, 128, 0);
    // frame-counter as 16 block bits along the bottom (binary, LSB left)
    for (int i = 0; i < 16; i++)
        rect(fb, 10 + i * 22, 215, 16, 16, (frame >> i) & 1 ? 0 : 60, (frame >> i) & 1 ? 255 : 60, (frame >> i) & 1 ? 0 : 60);
}

static int lastSendErr = 0;
static int send_all(int s, const void *buf, size_t len) {
    const u8 *p = buf;
    while (len) { ssize_t n = send(s, p, len, 0); if (n <= 0) { lastSendErr = errno; return -1; } p += n; len -= (size_t)n; }
    return 0;
}

// WCF1 header, 20 bytes, all integers little-endian:
// char[4] magic "WCF1"; u32 width(=400); u32 height(=240);
// u32 format(=1 = BGR8-rotated, see notes); u32 payload_len(=288000)
static int send_frame(int s, const u8 *fb) {
    u32 hdr[5]; memcpy(hdr, "WCF1", 4);
    hdr[1] = W; hdr[2] = H; hdr[3] = 1; hdr[4] = FB_BYTES;
    if (send_all(s, hdr, sizeof(hdr)) < 0) return -1;
    return send_all(s, fb, FB_BYTES);
}

int main(void) {
    bootTick = svcGetSystemTick();
    gfxInitDefault();                       // default top format = BGR8
    consoleInit(GFX_BOTTOM, NULL);          // bottom screen = status text only
    printf("witnesscast-spike (SPIKE #1+#2)\nTCP port %d\n", PORT);

    logFile = fopen(LOG_PATH, "w");
    if (!logFile) printf("WARNING: could not open spike.log\n");
    slog("BOOT witnesscast-spike SPIKE#1+#2 protocol WCF1 port %d frame %dx%d fmt=1 payload=%d discovery_udp=%d", PORT, W, H, FB_BYTES, PROBE_UDP_PORT);

    socBuf = (u32 *)memalign(0x1000, SOC_SIZE);
    Result rc = socBuf ? socInit(socBuf, SOC_SIZE) : -1;
    slog("socInit result=0x%08lX buffer=%s", (unsigned long)rc, socBuf ? "ok" : "NULL");
    if (rc != 0) { printf("socInit FAILED rc=0x%08lX\nPress START to exit.\n", (unsigned long)rc); }
    else {
        const char *ip = inet_ntoa((struct in_addr){gethostid()});
        printf("IP: %s\nWaiting for PC viewer...\nSTART = exit\n", ip);
        slog("IP %s", ip);
        listenSock = socket(AF_INET, SOCK_STREAM, 0);
        struct sockaddr_in a = {0};
        a.sin_family = AF_INET; a.sin_port = htons(PORT); a.sin_addr.s_addr = INADDR_ANY;
        int brc = bind(listenSock, (struct sockaddr *)&a, sizeof(a));
        int lrc = listen(listenSock, 1);
        fcntl(listenSock, F_SETFL, O_NONBLOCK);
        slog("TCP server listening on %d (socket=%d bind=%d listen=%d errno=%d)", PORT, listenSock, brc, lrc, errno);
        // SPIKE #2: discovery responder -- UDP listener answering unicast
        // WCFP? probes (DESIGN.md 4.2: no broadcast dependence).
        int prc = probe_init(PROBE_UDP_PORT, PORT, PROBE_PROTOCOL_VERSION, probe_log_cb, NULL);
        slog("PROBE discovery responder %s on UDP %d (advertising TCP %d version %d)",
             prc == 0 ? "listening" : "FAILED to start", PROBE_UDP_PORT, PORT, PROBE_PROTOCOL_VERSION);
        printf("Discovery: UDP %d (unicast probe)\n", PROBE_UDP_PORT);
    }

    u32 frame = 0; u64 lastTick = svcGetSystemTick(), fpsFrames = 0, sentFrames = 0, sentSecond = 0;
    while (aptMainLoop()) {
        hidScanInput();
        if (hidKeysDown() & KEY_START) break;
        u8 *fb = gfxGetFramebuffer(GFX_TOP, GFX_LEFT, NULL, NULL);
        draw_pattern(fb, frame);
        gfxFlushBuffers(); gfxSwapBuffers();

        curFrame = frame;
        if (probe_is_open()) { // answer any pending discovery probes (non-blocking)
            int pa = probe_poll();
            if (pa > 0) probesAnswered += (u32)pa;
        }
        if (listenSock >= 0) {
            if (clientSock < 0) {
                struct sockaddr_in ca; socklen_t cl = sizeof(ca);
                clientSock = accept(listenSock, (struct sockaddr *)&ca, &cl); // non-blocking listen sock
                if (clientSock >= 0) { printf("PC connected!\n"); slog("CLIENT CONNECT from %s", inet_ntoa(ca.sin_addr)); }
            } else if (send_frame(clientSock, fb) < 0) {
                slog("CLIENT DISCONNECT / SEND ERROR errno=%d -- back to accept()", lastSendErr);
                printf("PC disconnected, re-listening.\n"); close(clientSock); clientSock = -1;
            } else { sentFrames++; sentSecond++; }
        }
        frame++; fpsFrames++;
        u64 now = svcGetSystemTick();
        if (now - lastTick >= 268111856ULL) { // ~1 s (268.111856 MHz)
            printf("\x1b[8;1Hframe %lu  ~%lu fps  client:%s   ",
                   (unsigned long)frame, (unsigned long)fpsFrames, clientSock >= 0 ? "yes" : "no");
            slog("TICK frames_total=%lu frames_sent_total=%lu fps_loop=%lu fps_sent=%lu client=%s probes_answered_total=%lu",
                 (unsigned long)frame, (unsigned long)sentFrames, (unsigned long)fpsFrames,
                 (unsigned long)sentSecond, clientSock >= 0 ? "connected" : "none",
                 (unsigned long)probesAnswered);
            lastTick = now; fpsFrames = 0; sentSecond = 0;
        }
        gspWaitForVBlank();
    }
    slog("CLEAN EXIT via START frames_total=%lu frames_sent_total=%lu probes_answered_total=%lu",
         (unsigned long)frame, (unsigned long)sentFrames, (unsigned long)probesAnswered);
    if (logFile) fclose(logFile);
    probe_close();
    if (clientSock >= 0) close(clientSock);
    if (listenSock >= 0) close(listenSock);
    socExit(); gfxExit();
    return 0;
}
