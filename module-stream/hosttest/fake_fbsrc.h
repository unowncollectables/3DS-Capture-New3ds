#ifndef FAKE_FBSRC_H
#define FAKE_FBSRC_H
#include "fbsrc.h"
struct FakeFb {
    int init_ret;                  /* what fbsrc_init returns */
    int init_calls;
    int latch_calls[2];
    int last_want_right[2];
    const char *fail[2];           /* non-NULL: latch fails with this */
    struct FbLatch latch[2];
    int has_right;
    struct FbLatch right;
    int flush_calls;
    const char *flush_fail;        /* non-NULL: cache flush fails */
    int flip_after;                /* >0: latch #n onward returns alt_pa */
    uint32_t alt_pa;
};
extern struct FakeFb g_fake;
#endif
