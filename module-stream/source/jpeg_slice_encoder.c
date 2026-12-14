/* jpeg_slice_encoder.c -- see jpeg_slice_encoder.h.
 * Built against libjpeg-turbo 3.1.3 (the version devkitPro portlibs
 * ships for 3DS: JPEG_LIB_VERSION 62). Uses only the classic libjpeg
 * compression API + a custom destination manager, so the identical
 * file compiles on host (gcc/clang) and under devkitARM.
 */
#include "jpeg_slice_encoder.h"

#include <setjmp.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>   /* jpeglib.h requires FILE / size_t plumbing */
#include <jpeglib.h>

/* ---- error handling: libjpeg's default handler calls exit(); ours
 * longjmps back into the wrapper so a bad frame is a dropped frame. */
struct JsliceErr {
    struct jpeg_error_mgr pub;
    jmp_buf jb;
    char msg[JMSG_LENGTH_MAX];
};
static void jslice_error_exit(j_common_ptr cinfo) {
    struct JsliceErr *e = (struct JsliceErr *)cinfo->err;
    (*cinfo->err->format_message)(cinfo, e->msg);
    longjmp(e->jb, 1);
}

/* ---- destination manager: fixed caller buffer, never grows. ---- */
struct JsliceDest {
    struct jpeg_destination_mgr pub;
    uint8_t *buf;
    size_t cap;
    int overflow;
};
static void jslice_init_dest(j_compress_ptr cinfo) {
    struct JsliceDest *d = (struct JsliceDest *)cinfo->dest;
    d->pub.next_output_byte = d->buf;
    d->pub.free_in_buffer = d->cap;
    d->overflow = 0;
}
static boolean jslice_empty_dest(j_compress_ptr cinfo) {
    /* Buffer full: refuse to grow. Returning FALSE makes libjpeg
     * raise an error, which our handler turns into JSLICE_ERR_FULL
     * via the overflow flag -- i.e. "drop this frame", per design. */
    struct JsliceDest *d = (struct JsliceDest *)cinfo->dest;
    d->overflow = 1;
    return FALSE;
}
static void jslice_term_dest(j_compress_ptr cinfo) { (void)cinfo; }

struct JsliceEnc {
    struct jpeg_compress_struct cinfo;
    struct JsliceErr err;
    struct JsliceDest dest;
    int width, height, lines_fed;
    int started;
};

JsliceEnc *jslice_open(int width, int height, int quality,
                       uint8_t *out_buf, size_t out_cap) {
    return jslice_open_ex(width, height, quality, out_buf, out_cap, 0);
}

JsliceEnc *jslice_open_ex(int width, int height, int quality,
                          uint8_t *out_buf, size_t out_cap,
                          int subsample444) {
    return jslice_open_opts(width, height, quality, out_buf, out_cap,
                            subsample444, 0);
}

JsliceEnc *jslice_open_opts(int width, int height, int quality,
                            uint8_t *out_buf, size_t out_cap,
                            int subsample444, int fast) {
    if (width <= 0 || height <= 0 || quality < 1 || quality > 100 ||
        !out_buf || out_cap < 1024)
        return NULL;
    /* volatile: read after the setjmp below returns via longjmp. */
    JsliceEnc *volatile enc = (JsliceEnc *)calloc(1, sizeof(*enc));
    if (!enc) return NULL;
    enc->width = width;
    enc->height = height;

    enc->cinfo.err = jpeg_std_error(&enc->err.pub);
    enc->err.pub.error_exit = jslice_error_exit;
    if (setjmp(enc->err.jb)) {          /* create failed */
        jpeg_destroy_compress(&enc->cinfo);
        free(enc);
        return NULL;
    }
    jpeg_CreateCompress(&enc->cinfo, JPEG_LIB_VERSION,
                        sizeof(enc->cinfo));

    enc->dest.buf = out_buf;
    enc->dest.cap = out_cap;
    enc->dest.pub.init_destination = jslice_init_dest;
    enc->dest.pub.empty_output_buffer = jslice_empty_dest;
    enc->dest.pub.term_destination = jslice_term_dest;
    enc->cinfo.dest = &enc->dest.pub;

    enc->cinfo.image_width = (JDIMENSION)width;
    enc->cinfo.image_height = (JDIMENSION)height;
    enc->cinfo.input_components = 3;
    enc->cinfo.in_color_space = JCS_RGB;
    jpeg_set_defaults(&enc->cinfo);     /* baseline, Huffman, 4:2:0 */
    jpeg_set_quality(&enc->cinfo, quality, TRUE);
    if (fast) enc->cinfo.dct_method = JDCT_IFAST;
    if (subsample444) {
        enc->cinfo.comp_info[0].h_samp_factor = 1;
        enc->cinfo.comp_info[0].v_samp_factor = 1;
        /* components 1..2 already default to 1x1 */
    }
    return enc;
}

int jslice_feed(JsliceEnc *enc, const uint8_t *rows, int n_lines) {
    if (!enc || !rows || n_lines <= 0) return JSLICE_ERR_ARG;
    if (enc->lines_fed + n_lines > enc->height) return JSLICE_ERR_ARG;
    if (setjmp(enc->err.jb))
        return enc->dest.overflow ? JSLICE_ERR_FULL : JSLICE_ERR_LIB;
    if (!enc->started) {
        jpeg_start_compress(&enc->cinfo, TRUE);
        enc->started = 1;
    }
    JSAMPROW rowptrs[JSLICE_LINES];
    for (int i = 0; i < n_lines; i++)
        rowptrs[i] = (JSAMPROW)(rows + (size_t)i * enc->width * 3);
    JDIMENSION done = jpeg_write_scanlines(&enc->cinfo, rowptrs,
                                           (JDIMENSION)n_lines);
    if (done != (JDIMENSION)n_lines)
        /* A short write with the overflow flag set is a staging-
         * buffer overflow, not a library error: libjpeg's Huffman
         * path treats empty_output_buffer()==FALSE as suspension
         * and returns a short count instead of raising, so the
         * documented JSLICE_ERR_FULL for overflow (header comment)
         * is decided here. (CHROMA-PREP drive-by fix, applied to
         * module-stream by lane B3: the unmodified wrapper returned
         * JSLICE_ERR_LIB on this path; success-path output bytes
         * are unaffected, and encode.c aborts the frame on any
         * non-OK code either way.) */
        return enc->dest.overflow ? JSLICE_ERR_FULL : JSLICE_ERR_LIB;
    enc->lines_fed += n_lines;
    return JSLICE_OK;
}

int jslice_finish(JsliceEnc *enc, size_t *out_len) {
    if (!enc || !out_len) return JSLICE_ERR_ARG;
    if (enc->lines_fed != enc->height) return JSLICE_ERR_ARG;
    if (setjmp(enc->err.jb))
        return enc->dest.overflow ? JSLICE_ERR_FULL : JSLICE_ERR_LIB;
    jpeg_finish_compress(&enc->cinfo);
    *out_len = enc->dest.cap - enc->dest.pub.free_in_buffer;
    return JSLICE_OK;
}

int jslice_reset(JsliceEnc *enc, int quality,
                 uint8_t *out_buf, size_t out_cap) {
    if (!enc || quality < 1 || quality > 100 || !out_buf || out_cap < 1024)
        return JSLICE_ERR_ARG;
    if (setjmp(enc->err.jb))
        return JSLICE_ERR_LIB;
    /* Back to CSTATE_START whatever happened to the previous frame
     * (finished, aborted mid-scan, or failed with a longjmp); keeps
     * the permanent pool, frees the per-image pool. */
    jpeg_abort_compress(&enc->cinfo);
    enc->dest.buf = out_buf;
    enc->dest.cap = out_cap;
    enc->dest.overflow = 0;
    enc->lines_fed = 0;
    enc->started = 0;
    jpeg_set_quality(&enc->cinfo, quality, TRUE);
    return JSLICE_OK;
}

void jslice_close(JsliceEnc *enc) {
    if (!enc) return;
    /* destroy is safe even after an error longjmp */
    if (!setjmp(enc->err.jb))
        jpeg_destroy_compress(&enc->cinfo);
    free(enc);
}
