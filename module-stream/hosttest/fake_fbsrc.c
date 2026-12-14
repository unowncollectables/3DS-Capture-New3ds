/* fake_fbsrc.c -- host stand-in for fbsrc_3ds.c (see fake_fbsrc.h). */
#include <stdio.h>
#include "fake_fbsrc.h"

struct FakeFb g_fake;

const char *fbsrc_method_name(int m) {
    switch (m) {
    case FBM_AUTO: return "auto";
    case FBM_BIT31: return "bit31";
    case FBM_VRAM: return "vram";
    case FBM_GSP: return "gsp";
    default: return "none";
    }
}

int fbsrc_init(int method, int select, char *info, size_t n) {
    g_fake.init_calls++;
    snprintf(info, n, "requested=%s method=%s fake=yes select=%d",
             fbsrc_method_name(method), fbsrc_method_name(g_fake.init_ret), select);
    return g_fake.init_ret;
}

const char *fbsrc_latch(int screen, int want_right, struct FbLatch *out) {
    g_fake.latch_calls[screen]++;
    g_fake.last_want_right[screen] = want_right;
    if (g_fake.fail[screen]) return g_fake.fail[screen];
    *out = g_fake.latch[screen];
    if (screen == 0 && want_right && g_fake.has_right) *out = g_fake.right;
    if (g_fake.flip_after && g_fake.latch_calls[screen] >= g_fake.flip_after)
        out->pa = g_fake.alt_pa;
    return NULL;
}

const char *fbsrc_cache_flush(const struct FbLatch *l) {
    (void)l;
    g_fake.flush_calls++;
    return g_fake.flush_fail;
}

void fbsrc_set_gpu_guard(int on) { g_fake.gpu_guard = on; }

const char *fbsrc_revalidate(int screen, const struct FbLatch *l) {
    (void)screen; (void)l;
    g_fake.reval_calls++;
    return g_fake.reval_fail;
}

void fbsrc_shutdown(void) {}
