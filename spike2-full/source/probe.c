// probe.c -- WitnessCast discovery responder (SPIKE #2, lane 6)
// See probe.h for the wire format and the DESIGN.md section 4.2 rationale
// (no broadcast dependence; unicast probes answered unicast).
//
// Thin portability shim: the socket headers below are provided by both
// libctru's newlib port (console, -D__3DS__) and host glibc (POSIX).
// No platform-specific code is needed beyond those includes.
#include "probe.h"

#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>

static int          probe_sock    = -1;
static uint16_t     probe_tcp_port = 0;
static uint8_t      probe_version  = 0;
static probe_log_fn probe_logger   = NULL;
static void        *probe_log_ctx  = NULL;

size_t probe_handle_packet(const uint8_t *in, size_t in_len,
                           uint16_t tcp_port, uint8_t proto_version,
                           uint8_t *out, size_t out_cap) {
    if (!in || !out) return 0;
    if (in_len != PROBE_PACKET_LEN) return 0;                 /* wrong length */
    if (memcmp(in, PROBE_MAGIC_QUERY, 5) != 0) return 0;      /* wrong magic */
    if (out_cap < PROBE_RESPONSE_LEN) return 0;
    memcpy(out, PROBE_MAGIC_RESPONSE, 5);
    memcpy(out + 5, in + 5, 4);                               /* nonce echo, verbatim */
    out[9]  = (uint8_t)(tcp_port & 0xFF);                     /* LE low byte first */
    out[10] = (uint8_t)((tcp_port >> 8) & 0xFF);
    out[11] = proto_version;
    return PROBE_RESPONSE_LEN;
}

int probe_init(uint16_t udp_port, uint16_t tcp_port, uint8_t proto_version,
               probe_log_fn log_fn, void *log_ctx) {
    if (probe_sock >= 0) probe_close();
    probe_tcp_port = tcp_port;
    probe_version  = proto_version;
    probe_logger   = log_fn;
    probe_log_ctx  = log_ctx;

    probe_sock = socket(AF_INET, SOCK_DGRAM, 0);
    if (probe_sock < 0) return -1;

    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family      = AF_INET;
    a.sin_port        = htons(udp_port);
    a.sin_addr.s_addr = INADDR_ANY;
    if (bind(probe_sock, (struct sockaddr *)&a, sizeof(a)) < 0) {
        close(probe_sock); probe_sock = -1; return -1;
    }
    /* Non-blocking: probe_poll() is called from the app's frame loop on
     * console and from a sleep loop in the host harness; it must never
     * stall either. */
    if (fcntl(probe_sock, F_SETFL, O_NONBLOCK) < 0) {
        close(probe_sock); probe_sock = -1; return -1;
    }
    return 0;
}

int probe_poll(void) {
    if (probe_sock < 0) return -1;
    int answered = 0;
    for (;;) {
        uint8_t buf[64];
        uint8_t resp[PROBE_RESPONSE_LEN];
        struct sockaddr_in src;
        socklen_t slen = sizeof(src);
        ssize_t n = recvfrom(probe_sock, buf, sizeof(buf), 0,
                             (struct sockaddr *)&src, &slen);
        if (n < 0) break; /* EAGAIN/EWOULDBLOCK: queue drained. Any other
                           * error also ends this poll; the socket stays
                           * open and the next poll retries. */
        size_t rlen = probe_handle_packet(buf, (size_t)n, probe_tcp_port,
                                          probe_version, resp, sizeof(resp));
        if (rlen == 0) continue; /* malformed probe: silently ignore */
        /* Unicast back to the prober's exact source address/port. */
        ssize_t sent = sendto(probe_sock, resp, rlen, 0,
                              (struct sockaddr *)&src, slen);
        if (sent != (ssize_t)rlen) {
            /* Portability fallback: some host sandboxes/firewalls reject
             * sendto() on an unconnected UDP socket (EPERM) while
             * allowing connected UDP. Reply via connect()+send() on the
             * SAME bound socket -- the wire datagram is identical (same
             * source port, same destination, same bytes) -- then
             * disconnect (AF_UNSPEC) so the listener again accepts
             * probes from any address. On the console (libctru) and on
             * ordinary hosts sendto() above succeeds and this path
             * never runs. */
            if (connect(probe_sock, (struct sockaddr *)&src, slen) == 0) {
                sent = send(probe_sock, resp, rlen, 0);
                struct sockaddr unspec;
                memset(&unspec, 0, sizeof(unspec));
                unspec.sa_family = AF_UNSPEC;
                (void)connect(probe_sock, &unspec, sizeof(unspec));
            }
        }
        if (sent == (ssize_t)rlen) {
            answered++;
            if (probe_logger) {
                const char *ip = inet_ntoa(src.sin_addr);
                if (ip) probe_logger(probe_log_ctx, ip);
            }
        }
    }
    return answered;
}

void probe_close(void) {
    if (probe_sock >= 0) { close(probe_sock); probe_sock = -1; }
    probe_logger = NULL; probe_log_ctx = NULL;
}

int probe_is_open(void) { return probe_sock >= 0 ? 1 : 0; }
