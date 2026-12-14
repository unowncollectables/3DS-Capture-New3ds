/* Compiles the original per-pixel synthetic renderer (copied verbatim
 * from main as ref_capture_synth.c) under ref_-prefixed names, so the
 * host test can compare the current renderer against it. */
#define capture_width ref_capture_width
#define capture_height ref_capture_height
#define capture_slice_lines ref_capture_slice_lines
#define capture_init ref_capture_init
#define capture_frame_width ref_capture_frame_width
#define capture_frame_height ref_capture_frame_height
#define capture_slice_count ref_capture_slice_count
#define capture_slice_lines_h ref_capture_slice_lines_h
#define capture_slice ref_capture_slice
#define capture_slice_scaled ref_capture_slice_scaled
#define capture_checksum ref_capture_checksum
#include "ref_capture_synth.c"
