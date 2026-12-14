#ifndef PRIO_H
#define PRIO_H
/* Every module thread priority lives here (lower number = higher
 * priority). The exheader's "Priority" in stream.rsf / stream-ext.rsf
 * is the numerically LOWEST value svcCreateThread accepts, so each
 * constant below must be >= that value; check_thread_prios.py enforces
 * it in make test-all. main.c must not use literal priorities. */
#define PRIO_CAP_NORMAL 0x28   /* capture thread, poll_relax=off */
#define PRIO_ENC_NORMAL 0x2C   /* encoder, encode_prio=normal */
#define PRIO_NET_NORMAL 0x34   /* network, poll_relax=off */
#define PRIO_WATCH      0x34   /* shutdown / sleep watch threads */
#define PRIO_RELAX      0x3D   /* capture + network with poll_relax=on */
#define PRIO_ENC_LOW    0x3E   /* encoder, encode_prio=low (default) */
#define PRIO_ENC_CORE1  0x3F   /* encoder with encode_core=1 */
#define PRIO_PROBE      0x3F   /* core-1 probe thread */
#endif
