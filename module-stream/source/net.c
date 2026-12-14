/* net.c -- Network thread: the send ring, the WCF2 stream server
 * (TCP 39733, PROTOCOL SS1/SS5.4) and the UDP 39734 discovery
 * responder (PROTOCOL SS6.1, lifted from spike2-disc probe.c with
 * the protocol version byte now 2 for WCF2).
 *
 * ARCHITECTURE SS2.1: Network is the lowest-priority worker; if it
 * is starved the ring fills and frames drop -- designed behaviour.
 * PROTOCOL SS1.4: TCP_NODELAY set; per-send() deadline 250 ms; a
 * stalled viewer kills its own connection. SS1.2: one viewer at a
 * time; a second connection is accepted and immediately closed.
 * SS1.3: viewer->console bytes are discarded uninterpreted.
 */
#include "stream.h"
#include "probe.h"

#include <errno.h>
#include <fcntl.h>
#include <malloc.h>
#include <string.h>
#include <unistd.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>

static uint32_t soc_ctx[SOC_CTX_BYTES / 4] __attribute__((aligned(0x1000)));

/* ---------------- send ring (byte ring + packet lengths) -------- */
static void ring_write(const uint8_t *p, uint32_t len) {
    while (len) {
        uint32_t chunk = SEND_RING_BYTES - g.ring_head;
        if (chunk > len) chunk = len;
        memcpy(g.send_ring + g.ring_head, p, chunk);
        g.ring_head = (g.ring_head + chunk) % SEND_RING_BYTES;
        g.ring_used += chunk;
        p += chunk; len -= chunk;
    }
}
static void ring_read(uint8_t *p, uint32_t len) {
    while (len) {
        uint32_t chunk = SEND_RING_BYTES - g.ring_tail;
        if (chunk > len) chunk = len;
        memcpy(p, g.send_ring + g.ring_tail, chunk);
        g.ring_tail = (g.ring_tail + chunk) % SEND_RING_BYTES;
        g.ring_used -= chunk;
        p += chunk; len -= chunk;
    }
}

int ring_enqueue_packet(const uint8_t *hdr, uint32_t hdr_len,
                        const uint8_t *payload, uint32_t payload_len) {
    uint32_t total = hdr_len + payload_len;
    LightLock_Lock(&g.ring_lock);
    if (g.pkt_count >= 16 || total > SEND_RING_BYTES - g.ring_used) {
        LightLock_Unlock(&g.ring_lock);
        return -1;                    /* drop whole packet (SS3.3) */
    }
    ring_write(hdr, hdr_len);
    if (payload_len) ring_write(payload, payload_len);
    g.pkt_len[g.pkt_head] = total;
    g.pkt_enq_tick[g.pkt_head] = now_tick();   /* send-latency origin */
    g.pkt_head = (g.pkt_head + 1) % 16;
    g.pkt_count++;
    LightLock_Unlock(&g.ring_lock);
    return 0;
}

void ring_clear(void) {
    LightLock_Lock(&g.ring_lock);
    g.ring_head = g.ring_tail = g.ring_used = 0;
    g.pkt_head = g.pkt_tail = g.pkt_count = 0;
    LightLock_Unlock(&g.ring_lock);
}

/* Pop the next packet into the staging-sized caller buffer.
 * Returns its length, or 0 if the ring is empty. */
static uint32_t ring_pop_packet(uint8_t *out, uint64_t *enq_tick) {
    LightLock_Lock(&g.ring_lock);
    if (!g.pkt_count) { LightLock_Unlock(&g.ring_lock); return 0; }
    uint32_t len = g.pkt_len[g.pkt_tail];
    if (enq_tick) *enq_tick = g.pkt_enq_tick[g.pkt_tail];
    g.pkt_tail = (g.pkt_tail + 1) % 16;
    g.pkt_count--;
    ring_read(out, len);
    LightLock_Unlock(&g.ring_lock);
    return len;
}

static uint8_t tx_buf[32 + MAX_PAYLOAD];

/* STREAM_END header (PROTOCOL SS2.4): top-screen dims, payload 0. */
static void build_stream_end(uint8_t hdr[32]) {
    memset(hdr, 0, 32);
    memcpy(hdr, "WCF2", 4);
    hdr[4] = 2; hdr[5] = 32; hdr[6] = 0;
    hdr[7] = 0x04;                                /* STREAM_END (SS2.4) */
    uint32_t ctr = g.counter[0];
    memcpy(hdr + 8, &ctr, 4);
    hdr[13] = 8;
    uint16_t uw = 400, uh = 240;
    memcpy(hdr + 16, &uw, 2);
    memcpy(hdr + 18, &uh, 2);
    /* payload_len 0, quality 0, crc 0 per SS2.4 */
}

/* Send len bytes on a non-blocking socket within deadline_ms.
 * Returns 0 when everything went out, -1 on error or timeout. */
static int send_all(int sock, const uint8_t *p, uint32_t len,
                    uint32_t deadline_ms) {
    uint32_t sent = 0;
    uint64_t deadline = now_tick() + (uint64_t)deadline_ms * 268112ULL;
    while (sent < len) {
        ssize_t n = send(sock, p + sent, len - sent, 0);
        if (n > 0) { sent += (uint32_t)n; continue; }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            if (now_tick() > deadline) return -1;
            svcSleepThread(1000000ULL);
            continue;
        }
        return -1;
    }
    return 0;
}

/* TCP listener on the configured port, non-blocking. -1 on failure. */
static int open_listener(void) {
    int s = socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) return -1;
    int one = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)g.cfg.port);
    a.sin_addr.s_addr = INADDR_ANY;
    if (bind(s, (struct sockaddr *)&a, sizeof(a)) < 0 || listen(s, 2) < 0) {
        close(s);
        return -1;
    }
    fcntl(s, F_SETFL, O_NONBLOCK);
    return s;
}

/* accept() errors that only mean "nobody is waiting". */
static int accept_idle_errno(int e) {
    return e == EAGAIN || e == EWOULDBLOCK || e == EINTR ||
           e == ECONNABORTED;
}

/* ---------------- discovery logging callback -------------------- */
static void disc_log(void *ctx, const char *src_ip) {
    (void)ctx;
    slogf("3DSCAP NET discovery probe answered src=%s", src_ip);
}

/* ---------------- network thread -------------------------------- */
void network_thread(void *arg) {
    (void)arg;
    /* soc bring-up with backoff (ARCHITECTURE SS7: WAIT_SOC is a
     * state, not a failure; retries 1s -> 2s -> 5s -> 15s cap). */
    int backoff_ms = 1000;
    Result rc = -1;
    while (!g.shutdown_req && !g.inert) {
        HB(HB_NET, HBS_NET_SOCINIT);
        rc = socInit((u32 *)soc_ctx, (u32)g.cfg.soc_buffer_kb * 1024u);
        if (R_SUCCEEDED(rc)) break;
        svcSleepThread((uint64_t)backoff_ms * 1000000ULL);
        backoff_ms = backoff_ms < 2000 ? 2000 : backoff_ms < 5000 ? 5000 : 15000;
    }
    if (R_FAILED(rc)) return;         /* parked by shutdown/inert (soc never came up) */
    g.soc_ready_ms = (int)now_ms();
    slogf("3DSCAP SVC name=soc:U result=GRANTED code=0x00000000");

    int listener = open_listener();
    if (listener < 0) {
        slogf("3DSCAP SELFTEST result=INERT reason=bind-listen");
        g.inert = 1;
        socExit();                    /* release soc:U on the early-out */
        return;
    }
    /* Listener health: a Wi-Fi drop or sleep can leave the listening
     * socket permanently failing (every accept() a hard error). The
     * old loop polled such a socket forever, so the module never took
     * a viewer again until reboot. After ~1 s of consecutive hard
     * errors the listener is rebuilt, retried every 5 s. */
    int accept_hard_errs = 0;
    uint32_t listener_retry_ms = 0;

    int disc_ok = 0;
    int disc_down_logged = 0;
    uint32_t disc_retry_ms = 0;
    if (g.cfg.discovery_on) {
        disc_ok = probe_init(PROBE_UDP_PORT, (uint16_t)g.cfg.port, PROBE_PROTOCOL_VERSION,
                             disc_log, NULL) == 0;
        if (!disc_ok) {
            slogf("3DSCAP NET state=DEGRADED reason=discovery-responder-failed");
            disc_down_logged = 1;
        }
    }
    g.net_listening = 1;

    int client = -1;
    for (;;) {
        /* Launch hold-off: poll slowly while the module is idle. The
         * module's own sockets only; the game's networking is never
         * touched. Queued frames are still sent. */
        const int quiet = launch_quiet_now();
        if (g.shutdown_req) {
            HB(HB_NET, HBS_NET_SHUTDOWN);
            /* Clean stop (srv 0x100): tell the viewer in-band before
             * closing (PROTOCOL SS2.4, DECISIONS D23). The supervisor
             * used to enqueue STREAM_END and sleep, but this loop broke
             * out on the same flag first, so it was never sent. Packets
             * leave the ring whole, so the stream is at a packet
             * boundary here and the header can go straight out. */
            if (client >= 0) {
                uint8_t end_hdr[32];
                build_stream_end(end_hdr);
                int ok = send_all(client, end_hdr, 32, 250) == 0;
                slogf("3DSCAP NET state=CLIENT_GONE reason=shutdown stream_end=%s",
                      ok ? "sent" : "failed");
            }
            break;
        }
        if (g.cfg.discovery_on) {
            if (probe_is_open()) {
                HB(HB_NET, HBS_NET_PROBE);
                probe_poll();   /* bounded drain (PROBE_POLL_MAX_PACKETS) */
                disc_down_logged = 0;
            } else {
                /* Discovery socket lost: logged degradation + retry
                 * on a 5 s cadence. The stream path never depends on
                 * the responder; it sheds discovery, never the client. */
                if (!disc_down_logged) {
                    slogf("3DSCAP NET state=DEGRADED reason=discovery-socket-lost");
                    disc_down_logged = 1;
                }
                uint32_t tnow = now_ms();
                if (tnow - disc_retry_ms >= 5000) {
                    disc_retry_ms = tnow;
                    if (probe_init(PROBE_UDP_PORT, (uint16_t)g.cfg.port,
                                   PROBE_PROTOCOL_VERSION,
                                   disc_log, NULL) == 0)
                        slogf("3DSCAP NET state=LISTENING discovery=recovered");
                }
            }
        }

        if (listener < 0) {
            uint32_t tnow = now_ms();
            if (tnow - listener_retry_ms >= 5000) {
                listener_retry_ms = tnow;
                listener = open_listener();
                if (listener >= 0)
                    slogf("3DSCAP NET state=LISTENING port=%d listener=recovered",
                          g.cfg.port);
            }
        }

        if (client < 0 && listener >= 0) {
            HB(HB_NET, HBS_NET_ACCEPT);
            struct sockaddr_in ca; socklen_t cl = sizeof(ca);
            int s = accept(listener, (struct sockaddr *)&ca, &cl);
            if (s < 0 && !accept_idle_errno(errno)) {
                if (++accept_hard_errs >= 100) {
                    slogf("3DSCAP NET state=DEGRADED reason=listener-lost errno=%d",
                          errno);
                    close(listener);
                    listener = -1;
                    listener_retry_ms = now_ms();
                    accept_hard_errs = 0;
                }
            } else if (s < 0) {
                accept_hard_errs = 0;
            }
            if (s >= 0) {
                accept_hard_errs = 0;
                client = s;
                int nd = 1;
                setsockopt(client, IPPROTO_TCP, TCP_NODELAY, &nd, sizeof(nd));
                if (g.cfg.tcp_sndbuf_kb > 0) {
                    /* Opt-in (default off): a larger send buffer lets
                     * send() take more of a frame per call. Comes out
                     * of the soc:U context, so keep it modest. */
                    int sb = g.cfg.tcp_sndbuf_kb * 1024;
                    if (setsockopt(client, SOL_SOCKET, SO_SNDBUF, &sb, sizeof(sb)) < 0)
                        slogf("3DSCAP NET state=DEGRADED reason=sndbuf-refused errno=%d", errno);
                }
                fcntl(client, F_SETFL, O_NONBLOCK);
                ring_clear();                     /* no stale frames from a previous viewer */
                gov_on_connect();                 /* SS5.5 */
                g.client_connected = 1;
                slogf("3DSCAP NET state=CLIENT_CONNECTED client=%s",
                      inet_ntoa(ca.sin_addr));
            }
        } else if (client >= 0) {
            /* SS1.2: a second connection is accepted + closed. */
            if (listener >= 0) {
                struct sockaddr_in ca; socklen_t cl = sizeof(ca);
                int extra = accept(listener, (struct sockaddr *)&ca, &cl);
                if (extra >= 0) close(extra);
            }

            /* SS1.3: discard anything the viewer sends. */
            uint8_t sink[256];
            int peer_gone = 0;
            HB(HB_NET, HBS_NET_RECV);
            for (;;) {
                ssize_t rn = recv(client, sink, sizeof(sink), MSG_DONTWAIT);
                if (rn > 0) continue;
                /* rn == 0 is an orderly FIN from the viewer; without
                 * this the module only noticed a closed viewer when a
                 * later send() failed, and kept refusing new viewers
                 * (extra connections are accepted+closed) meanwhile. */
                if (rn == 0 || errno == ECONNRESET || errno == ENOTCONN ||
                    errno == ECONNABORTED || errno == EPIPE)
                    peer_gone = 1;
                break;
            }
            if (peer_gone) {
                close(client); client = -1;
                g.client_connected = 0;
                ring_clear();
                slogf("3DSCAP NET state=CLIENT_GONE reason=peer-closed");
                continue;
            }

            uint64_t enq_tick = 0;
            uint32_t len = ring_pop_packet(tx_buf, &enq_tick);
            if (len) {
                HB(HB_NET, HBS_NET_SEND);
                /* Send with a 250 ms deadline (SS1.4/SS5.4); the
                 * send_timeout_ms key (default 250) can widen it. */
                int failed = send_all(client, tx_buf, len,
                                      (uint32_t)g.cfg.send_timeout_ms) != 0;
                if (!failed) {
                    /* Real send-queue metric for the governor: time
                     * this packet spent from ring enqueue to fully
                     * sent (queue wait + wire time). */
                    uint32_t lat_ms = (uint32_t)((now_tick() - enq_tick) / 268112ULL);
                    LightLock_Lock(&g.stats_lock);
                    g.send_lat_sum_ms += lat_ms;
                    g.send_lat_cnt++;
                    LightLock_Unlock(&g.stats_lock);
                }
                if (failed) {
                    close(client); client = -1;
                    g.client_connected = 0;
                    ring_clear();
                    slogf("3DSCAP NET state=CLIENT_GONE reason=send-timeout-or-error");
                }
            } else {
                HB(HB_NET, HBS_NET_IDLE);
                /* 2 ms idle poll; poll_relax=on: 10 ms; hold-off: 100 ms */
                svcSleepThread(quiet ? 100000000ULL
                                     : g.cfg.poll_relax ? 10000000ULL : 2000000ULL);
            }
        }
        /* 10 ms accept poll; poll_relax=on: 50 ms; hold-off: 100 ms */
        if (client < 0) svcSleepThread(quiet ? 100000000ULL
                                             : g.cfg.poll_relax ? 50000000ULL : 10000000ULL);
    }
    HB(HB_NET, HBS_NET_EXIT);
    if (client >= 0) close(client);
    if (listener >= 0) close(listener);
    (void)disc_ok;
    probe_close();   /* safe even if the responder is not initialised */
    socExit();
}
