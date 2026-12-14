// probe.h -- WitnessCast discovery responder (SPIKE #2, lane 6)
// COORDINATOR PIN / DESIGN.md section 4.2: discovery must NOT depend on
// broadcast. The viewer finds the console by (1) last-known IP, then
// (2) a unicast /24 UDP probe sweep, then (3) manual IP entry. This module
// is the CONSOLE side of step 2 only.
//
// Wire format (all multi-byte integers little-endian):
//   Probe    (viewer -> console, UDP port 39734, exactly 9 bytes):
//              char[5] "WCFP?" + uint8 nonce[4]
//   Response (console -> prober, unicast UDP back to the probe's source
//             address/port, exactly 12 bytes):
//              char[5] "WCFP!" + uint8 nonce[4] (echoed verbatim)
//              + uint16 LE TCP data port (39733)
//              + uint8 protocol version (1 = WCF1)
//   Anything else (wrong magic, wrong length) is MALFORMED and is
//   silently ignored: no response, no state change.
//
// Portability: plain BSD/POSIX sockets only. This file and probe.c
// compile unchanged under libctru (devkitARM, -D__3DS__) and under host
// POSIX (gcc on Linux) -- the only shim is the include below. The module
// owns no libctru types, so the future sysmodule lane can lift
// probe.c/probe.h as-is.
//
// Safety: UDP listener only, SD-card app context only, no file or NAND
// access of any kind inside this module.
#ifndef WITNESSCAST_PROBE_H
#define WITNESSCAST_PROBE_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PROBE_UDP_PORT        39734
#define PROBE_MAGIC_QUERY     "WCFP?"
#define PROBE_MAGIC_RESPONSE  "WCFP!"
#define PROBE_PACKET_LEN      9    /* 5 magic + 4 nonce */
#define PROBE_RESPONSE_LEN    12   /* 5 magic + 4 nonce + 2 port + 1 version */
#define PROBE_PROTOCOL_VERSION 2   /* WCF2 (lifted from spike2-disc lane 6, version bumped 1 -> 2 per PROTOCOL.md S6.1) */

/* Called once per answered probe, with the prober's dotted-quad IP.
 * The callback must not block. ctx is the opaque pointer given to
 * probe_init(). May be NULL (no logging). */
typedef void (*probe_log_fn)(void *ctx, const char *src_ip);

/* Pure packet handler (no sockets): validates `in`/`in_len` as a probe
 * and, if valid, writes the response into `out` (capacity >=
 * PROBE_RESPONSE_LEN) and returns PROBE_RESPONSE_LEN. Returns 0 for a
 * malformed packet (caller must send nothing). Exposed so host tests
 * can exercise the byte format without a socket. tcp_port and
 * proto_version are the values advertised in the response. */
size_t probe_handle_packet(const uint8_t *in, size_t in_len,
                           uint16_t tcp_port, uint8_t proto_version,
                           uint8_t *out, size_t out_cap);

/* Open the non-blocking UDP listener on udp_port.
 * Returns 0 on success, -1 on failure (socket/bind/fcntl error).
 * log_fn/log_ctx may be NULL. */
int probe_init(uint16_t udp_port, uint16_t tcp_port, uint8_t proto_version,
               probe_log_fn log_fn, void *log_ctx);

/* Drain all pending datagrams (non-blocking). Each valid probe gets one
 * unicast response to its source address/port, then log_fn fires.
 * Returns the number of probes answered in this call (>= 0), or -1 if
 * the responder is not initialised. Never blocks. */
int probe_poll(void);

/* Close the listener. Safe to call when not initialised. */
void probe_close(void);

/* 1 if the listener socket is open, else 0. */
int probe_is_open(void);

#ifdef __cplusplus
}
#endif

#endif /* WITNESSCAST_PROBE_H */
