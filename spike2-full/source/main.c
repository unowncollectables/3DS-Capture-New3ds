// witnesscast-spike2-full -- SPIKE #2 FULL INTEGRATION (.3dsx ONLY, SD-card
// only, zero NAND access, libctru userland only; dev unit only, never red XL)
// Integrates: both-screen capture (spike2-bottom patterns/counters),
// console-side de-rotation + BGR->RGB conversion, sliced baseline JPEG
// (libjpeg-turbo via jpeg_slice_encoder, 4:2:0, q70), WCF2 wire format
// (PROTOCOL.md: 32-byte header, one JPEG per frame per screen, CRC-32,
// per-screen frame counters), TCP 39733, discovery responder UDP 39734
// (probe.c lifted from spike2-disc, version byte 2).
// Send policy (deliberately simple, see SPIKE2-FULL.md): FIXED rung R2 --
// top 20 fps, bottom 5 fps, quality 70. No send queue/ring: one staging
// buffer, one frame in flight; a send that fails/times out (250 ms)
// drops the frame and closes the connection (PROTOCOL S5.4 posture).
// The full adaptive governor is the future sysmodule's job, not this spike's.
// Exit: START. Removal: delete /3ds/witnesscast-spike2-full/ from the SD card.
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
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include "probe.h"
#include "jpeg_slice_encoder.h"

#define PORT 39733
#define TOP_W 400
#define BOT_W 320
#define SCR_H 240
#define QUALITY 70                 /* PROTOCOL ladder rung R2 */
#define TOP_INTERVAL_MS 50         /* R2: top 20 fps */
#define BOT_INTERVAL_MS 200        /* R2: bottom 5 fps */
#define MAX_PAYLOAD 163840         /* PROTOCOL S3.3 staging ceiling */
#define SOC_SIZE 0x100000
#define TICKS_PER_MS 268112ULL     /* 268111856 Hz -> ms, rounded */

static u32 *socBuf = NULL;
static int listenSock = -1, clientSock = -1;

#define LOG_PATH "sdmc:/3ds/witnesscast-spike2-full/spike2.log"
static FILE *logFile = NULL;
static u64 bootTick = 0;
static u32 curFrame = 0;
static void slog(const char *fmt, ...) {
    if (!logFile) return;
    double secs = bootTick ? (double)(svcGetSystemTick() - bootTick) / 268111856.0 : 0.0;
    fprintf(logFile, "[%8.2fs frame %lu] ", secs, (unsigned long)curFrame);
    va_list ap; va_start(ap, fmt); vfprintf(logFile, fmt, ap); va_end(ap);
    fputc('\n', logFile); fflush(logFile);
}
static u64 now_ms(void) { return svcGetSystemTick() / TICKS_PER_MS; }

/* ---- CRC-32 (IEEE, poly 0xEDB88320, zlib-compatible; PROTOCOL S2.7) ---- */
static u32 crcTable[256]; static int crcReady = 0;
static u32 crc32_calc(const u8 *buf, size_t len) {
    if (!crcReady) { for (u32 i = 0; i < 256; i++) { u32 c = i; for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1; crcTable[i] = c; } crcReady = 1; }
    u32 c = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; i++) c = crcTable[(c ^ buf[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

/* ---- test patterns: copied from spike2-bottom (draw_top/draw_bottom) ---- */
static inline void px(u8 *fb, int w, int x, int y, u8 r, u8 g, u8 b) {
    if (x < 0 || x >= w || y < 0 || y >= SCR_H) return;
    u32 i = ((u32)x * SCR_H + (u32)(SCR_H - 1 - y)) * 3;
    fb[i] = b; fb[i + 1] = g; fb[i + 2] = r;
}
static void rect(u8 *fb, int w, int x, int y, int rw, int rh, u8 r, u8 g, u8 b) {
    for (int yy = y; yy < y + rh; yy++) for (int xx = x; xx < x + rw; xx++) px(fb, w, xx, yy, r, g, b);
}
static void draw_top(u8 *fb, u32 frame, u32 topSeq) {
    memset(fb, 0, TOP_W * SCR_H * 3);
    static const u8 bars[8][3] = {{255,255,255},{255,255,0},{0,255,255},{0,255,0},
                                  {255,0,255},{255,0,0},{0,0,255},{0,0,0}};
    for (int i = 0; i < 8; i++) rect(fb, TOP_W, i * 50, 0, 50, 160, bars[i][0], bars[i][1], bars[i][2]);
    rect(fb, TOP_W, (int)(frame % TOP_W), 0, 6, 240, 255, 255, 255);
    int bx = (int)((frame * 3) % 340); rect(fb, TOP_W, bx, 180, 40, 40, 255, 128, 0);
    for (int i = 0; i < 16; i++)
        rect(fb, TOP_W, 10 + i * 22, 215, 16, 16, (topSeq >> i) & 1 ? 0 : 60, (topSeq >> i) & 1 ? 255 : 60, (topSeq >> i) & 1 ? 0 : 60);
}
static void draw_bottom(u8 *fb, u32 frame, u32 botSeq) {
    memset(fb, 0, BOT_W * SCR_H * 3);
    static const u8 stripes[6][3] = {{128,0,255},{255,0,128},{0,128,255},
                                     {0,255,128},{128,255,0},{255,64,0}};
    for (int i = 0; i < 6; i++) rect(fb, BOT_W, 0, i * 40, BOT_W, 40, stripes[i][0], stripes[i][1], stripes[i][2]);
    rect(fb, BOT_W, 0, (int)(frame % SCR_H), BOT_W, 6, 255, 255, 255);
    rect(fb, BOT_W, (int)((frame * 5) % 260), (int)((frame * 2) % 160), 40, 40, 0, 200, 255);
    rect(fb, BOT_W, 0, 0, BOT_W, 4, 255, 255, 0); rect(fb, BOT_W, 0, SCR_H - 4, BOT_W, 4, 255, 255, 0);
    rect(fb, BOT_W, 0, 0, 4, SCR_H, 255, 255, 0); rect(fb, BOT_W, BOT_W - 4, 0, 4, SCR_H, 255, 255, 0);
    for (int i = 0; i < 16; i++)
        rect(fb, BOT_W, 8 + i * 19, 218, 14, 14, (botSeq >> i) & 1 ? 255 : 20, (botSeq >> i) & 1 ? 0 : 20, (botSeq >> i) & 1 ? 200 : 80);
}

/* ---- streaming state ---- */
static u8 staging[MAX_PAYLOAD];
static u8 strip[TOP_W * JSLICE_LINES * 3];   /* 38,400 B slice buffer */
static u32 ctr[2] = {0, 0};                  /* per-screen frame counters (S2.5) */
static int dropBefore[2] = {0, 0}, cfgChanged[2] = {1, 1};
static u64 sentTotal[2] = {0, 0}, dropTotal[2] = {0, 0};
static u32 lastSize[2] = {0, 0}, lastEncMs[2] = {0, 0};
static u32 probesAnswered = 0;

static void probe_log_cb(void *ctx, const char *src_ip) {
    (void)ctx;
    slog("PROBE answered discovery probe from %s (udp=39734 tcp=%d version=2)", src_ip, PORT);
}

static int lastSendErr = 0;
/* Client socket is non-blocking. Each wait for writability is capped at
 * 250 ms (PROTOCOL S1.4 per-send timeout): a viewer that stops reading
 * fails the send instead of back-pressuring the encoder -- the frame is
 * dropped and the connection closed (drop-don't-buffer). (libctru's
 * headers have no SO_SNDTIMEO, hence select().) */
static int send_all(int s, const void *buf, size_t len) {
    const u8 *p = buf;
    while (len) {
        ssize_t n = send(s, p, len, 0);
        if (n > 0) { p += n; len -= (size_t)n; continue; }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            fd_set wf; FD_ZERO(&wf); FD_SET(s, &wf);
            struct timeval tv; tv.tv_sec = 0; tv.tv_usec = 250000;
            if (select(s + 1, NULL, &wf, NULL, &tv) > 0) continue;
            lastSendErr = ETIMEDOUT; return -1; /* 250 ms timeout / select error */
        }
        lastSendErr = errno; return -1;
    }
    return 0;
}
static void put_u16le(u8 *p, u16 v) { p[0] = v & 0xFF; p[1] = (v >> 8) & 0xFF; }
static void put_u32le(u8 *p, u32 v) { p[0] = v & 0xFF; p[1] = (v >> 8) & 0xFF; p[2] = (v >> 16) & 0xFF; p[3] = (v >> 24) & 0xFF; }

/* Capture one frame for `screen` (0=top,1=bottom) from its rotated BGR8
 * framebuffer, convert slice-by-slice to upright RGB888, JPEG-encode into
 * staging, then send one WCF2 packet. Counter value is consumed at capture
 * begin (S2.5) even on failure. Returns 0 sent, -1 dropped/encode-failed,
 * -2 send failed (caller closes the connection). */
static int stream_frame(int screen, const u8 *fb) {
    int w = screen == 0 ? TOP_W : BOT_W;
    u32 counter = ctr[screen]++;
    u64 capTickMs = now_ms();
    u64 encStart = svcGetSystemTick();
    JsliceEnc *enc = jslice_open(w, SCR_H, QUALITY, staging, sizeof(staging)); /* default 4:2:0 */
    if (!enc) { dropBefore[screen] = 1; dropTotal[screen]++; slog("DROP screen=%s counter=%lu reason=no-encoder", screen ? "bottom" : "top", (unsigned long)counter); return -1; }
    int rc = JSLICE_OK;
    for (int slice = 0; slice < 8 && rc == JSLICE_OK; slice++) {
        int lines = (slice < 7) ? JSLICE_LINES : 16;
        for (int ly = 0; ly < lines; ly++) {
            int y = slice * JSLICE_LINES + ly;
            for (int x = 0; x < w; x++) {
                u32 s = ((u32)x * SCR_H + (u32)(SCR_H - 1 - y)) * 3;  /* rotated BGR8 source */
                u32 d = ((u32)ly * w + x) * 3;
                strip[d] = fb[s + 2]; strip[d + 1] = fb[s + 1]; strip[d + 2] = fb[s]; /* -> upright RGB */
            }
        }
        rc = jslice_feed(enc, strip, lines);
        svcSleepThread(0); /* yield between slices (PROTOCOL S3.5) */
    }
    size_t outLen = 0;
    if (rc == JSLICE_OK) rc = jslice_finish(enc, &outLen);
    jslice_close(enc);
    u64 encTicks = svcGetSystemTick() - encStart;
    u32 encMs = (u32)(encTicks / TICKS_PER_MS);
    if (rc != JSLICE_OK || outLen == 0 || outLen > MAX_PAYLOAD) {
        dropBefore[screen] = 1; dropTotal[screen]++;
        slog("DROP screen=%s counter=%lu reason=encode rc=%d enc_ms=%lu", screen ? "bottom" : "top", (unsigned long)counter, rc, (unsigned long)encMs);
        return -1;
    }
    u8 hdr[32]; memset(hdr, 0, sizeof(hdr));
    memcpy(hdr, "WCF2", 4);
    hdr[4] = 2; hdr[5] = 32; hdr[6] = (u8)screen;
    hdr[7] = (u8)((dropBefore[screen] ? 1 : 0) | (cfgChanged[screen] ? 2 : 0));
    put_u32le(hdr + 8, counter);
    hdr[12] = 0; hdr[13] = 8; hdr[14] = QUALITY; hdr[15] = 0;
    put_u16le(hdr + 16, (u16)w); put_u16le(hdr + 18, SCR_H);
    put_u32le(hdr + 20, (u32)outLen);
    put_u32le(hdr + 24, (u32)capTickMs);
    put_u32le(hdr + 28, crc32_calc(staging, outLen));
    if (send_all(clientSock, hdr, sizeof(hdr)) < 0 || send_all(clientSock, staging, outLen) < 0) {
        dropBefore[screen] = 1; dropTotal[screen]++;
        slog("SEND ERROR screen=%s counter=%lu errno=%d enc_bytes=%u enc_ms=%lu -- closing connection (drop-don't-buffer)",
             screen ? "bottom" : "top", (unsigned long)counter, lastSendErr, (unsigned)outLen, (unsigned long)encMs);
        return -2;
    }
    dropBefore[screen] = 0; cfgChanged[screen] = 0;
    sentTotal[screen]++; lastSize[screen] = (u32)outLen; lastEncMs[screen] = encMs;
    slog("FRAME screen=%s counter=%lu enc_bytes=%u enc_ms=%lu quality=%d enc_ticks=%llu", screen ? "bottom" : "top",
         (unsigned long)counter, (unsigned)outLen, (unsigned long)encMs, QUALITY, (unsigned long long)encTicks);
    return 0;
}

int main(void) {
    bootTick = svcGetSystemTick();
    gfxInitDefault();   /* BGR8 on BOTH screens; no bottom text console */
    logFile = fopen(LOG_PATH, "w");
    slog("BOOT witnesscast-spike2-full SPIKE#2-FULL protocol=WCF2 version=2 tcp=%d discovery_udp=39734 rung=R2-fixed top_fps=20 bottom_fps=5 quality=%d top=%dx%d bottom=%dx%d max_payload=%d crc32_test=%08lX",
         PORT, QUALITY, TOP_W, SCR_H, BOT_W, SCR_H, MAX_PAYLOAD, (unsigned long)crc32_calc((const u8 *)"123456789", 9));

    socBuf = (u32 *)memalign(0x1000, SOC_SIZE);
    Result rc = socBuf ? socInit(socBuf, SOC_SIZE) : -1;
    slog("socInit result=0x%08lX buffer=%s", (unsigned long)rc, socBuf ? "ok" : "NULL");
    if (rc == 0) {
        slog("IP %s", inet_ntoa((struct in_addr){gethostid()}));
        listenSock = socket(AF_INET, SOCK_STREAM, 0);
        struct sockaddr_in a = {0};
        a.sin_family = AF_INET; a.sin_port = htons(PORT); a.sin_addr.s_addr = INADDR_ANY;
        int brc = bind(listenSock, (struct sockaddr *)&a, sizeof(a));
        int lrc = listen(listenSock, 1);
        fcntl(listenSock, F_SETFL, O_NONBLOCK);
        slog("TCP server listening on %d (socket=%d bind=%d listen=%d errno=%d)", PORT, listenSock, brc, lrc, errno);
        int prc = probe_init(PROBE_UDP_PORT, PORT, 2, probe_log_cb, NULL);
        slog("PROBE discovery responder %s on UDP 39734 (advertising TCP %d version 2)", prc == 0 ? "listening" : "FAILED to start", PORT);
    }

    u32 frame = 0;
    u64 lastTick = svcGetSystemTick(), fpsFrames = 0;
    u64 sentSecond[2] = {0, 0}, sentPrev[2] = {0, 0};
    u64 nextTopMs = 0, nextBotMs = 0;
    while (aptMainLoop()) {
        hidScanInput();
        if (hidKeysDown() & KEY_START) break;
        if (probe_is_open()) { int pa = probe_poll(); if (pa > 0) probesAnswered += (u32)pa; }
        u8 *fbTop = gfxGetFramebuffer(GFX_TOP, GFX_LEFT, NULL, NULL);
        u8 *fbBot = gfxGetFramebuffer(GFX_BOTTOM, GFX_LEFT, NULL, NULL);
        draw_top(fbTop, frame, ctr[0]);
        draw_bottom(fbBot, frame, ctr[1]);
        gfxFlushBuffers(); gfxSwapBuffers();
        curFrame = frame;

        if (listenSock >= 0) {
            if (clientSock < 0) {
                struct sockaddr_in ca; socklen_t cl = sizeof(ca);
                int s = accept(listenSock, (struct sockaddr *)&ca, &cl);
                if (s >= 0) {
                    /* one viewer at a time: a second connection is accepted+closed (S1.2) --
                       listen backlog=1 + we only accept when free approximates this in the spike */
                    clientSock = s;
                    int one = 1; setsockopt(clientSock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
                    fcntl(clientSock, F_SETFL, O_NONBLOCK); /* send timeout is enforced in send_all via select() */
                    cfgChanged[0] = cfgChanged[1] = 1;
                    nextTopMs = nextBotMs = now_ms();
                    slog("CLIENT CONNECT from %s", inet_ntoa(ca.sin_addr));
                }
            } else {
                u64 ms = now_ms();
                int did = 0;
                if (ms >= nextTopMs) {           /* top has strict priority (S5.4) */
                    int r = stream_frame(0, fbTop);
                    nextTopMs = ms + TOP_INTERVAL_MS; did = 1;
                    if (r == -2) { close(clientSock); clientSock = -1; slog("CLIENT DISCONNECT (send failure) -- back to accept()"); }
                }
                if (clientSock >= 0 && !did && ms >= nextBotMs) {
                    int r = stream_frame(1, fbBot);
                    nextBotMs = ms + BOT_INTERVAL_MS;
                    if (r == -2) { close(clientSock); clientSock = -1; slog("CLIENT DISCONNECT (send failure) -- back to accept()"); }
                }
            }
        }
        frame++; fpsFrames++;
        u64 now = svcGetSystemTick();
        if (now - lastTick >= 268111856ULL) {
            for (int s = 0; s < 2; s++) { sentSecond[s] = sentTotal[s] - sentPrev[s]; sentPrev[s] = sentTotal[s]; }
            slog("TICK frames_total=%lu top_sent_total=%lu bottom_sent_total=%lu fps_loop=%lu fps_sent_top=%lu fps_sent_bottom=%lu top_enc_bytes=%lu bottom_enc_bytes=%lu top_enc_ms=%lu bottom_enc_ms=%lu drops_top=%lu drops_bottom=%lu probes_answered_total=%lu client=%s",
                 (unsigned long)frame, (unsigned long)sentTotal[0], (unsigned long)sentTotal[1],
                 (unsigned long)fpsFrames, (unsigned long)sentSecond[0], (unsigned long)sentSecond[1],
                 (unsigned long)lastSize[0], (unsigned long)lastSize[1],
                 (unsigned long)lastEncMs[0], (unsigned long)lastEncMs[1],
                 (unsigned long)dropTotal[0], (unsigned long)dropTotal[1],
                 (unsigned long)probesAnswered, clientSock >= 0 ? "connected" : "none");
            lastTick = now; fpsFrames = 0;
        }
        gspWaitForVBlank();
    }
    slog("CLEAN EXIT via START frames_total=%lu top_sent_total=%lu bottom_sent_total=%lu drops_top=%lu drops_bottom=%lu probes_answered_total=%lu",
         (unsigned long)frame, (unsigned long)sentTotal[0], (unsigned long)sentTotal[1],
         (unsigned long)dropTotal[0], (unsigned long)dropTotal[1], (unsigned long)probesAnswered);
    if (logFile) fclose(logFile);
    probe_close();
    if (clientSock >= 0) close(clientSock);
    if (listenSock >= 0) close(listenSock);
    socExit(); gfxExit();
    return 0;
}
