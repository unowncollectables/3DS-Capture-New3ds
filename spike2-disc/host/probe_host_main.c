// probe_host_main.c -- HOST-ONLY harness for the discovery responder.
// Not part of the console build (it lives outside source/, so the
// devkitARM Makefile never sees it). Compiles probe.c with the host gcc
// and runs the responder on this machine so a Python client can probe
// it over localhost UDP -- the no-console proof for SPIKE #2.
// Usage: probe_host [seconds-to-run]   (default 10)
// Prints one "PROBE answered ... from <ip>" line per answered probe,
// mirroring the console app's spike.log line.
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include "../source/probe.h"

static void host_log(void *ctx, const char *src_ip) {
    (void)ctx;
    printf("PROBE answered discovery probe from %s (tcp_port=%d version=%d)\n",
           src_ip, 39733, PROBE_PROTOCOL_VERSION);
    fflush(stdout);
}

int main(int argc, char **argv) {
    int seconds = (argc > 1) ? atoi(argv[1]) : 10;
    if (probe_init(PROBE_UDP_PORT, 39733, PROBE_PROTOCOL_VERSION,
                   host_log, NULL) != 0) {
        fprintf(stderr, "probe_init FAILED on UDP %d\n", PROBE_UDP_PORT);
        return 1;
    }
    printf("HOST responder listening UDP %d (advertising TCP %d, version %d)\n",
           PROBE_UDP_PORT, 39733, PROBE_PROTOCOL_VERSION);
    fflush(stdout);
    long total = 0;
    for (int i = 0; i < seconds * 100; i++) {
        int n = probe_poll();
        if (n > 0) total += n;
        usleep(10000); /* 10 ms */
    }
    printf("HOST responder exiting, probes_answered_total=%ld\n", total);
    probe_close();
    return 0;
}
