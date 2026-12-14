# Host build of the simulator's same-encoder helper (tools/jpeg_enc).
# console_simulator2.py uses it when present (JPEG bytes through the
# console's own jpeg_slice_encoder.c wrapper) and falls back to Pillow
# when it is not. Needs a C compiler and libjpeg(-turbo) dev headers.
# Note: this links the host's libjpeg-turbo, not the 3.1.3 build the
# console uses, so JPEG bytes can differ in detail from the console's;
# the protocol bytes do not.
CC     ?= cc
CFLAGS ?= -O2 -Wall -Wextra
ENC     = ../module-stream/source/jpeg_slice_encoder.c

jpeg_enc: jpeg_enc.c $(ENC) ../module-stream/source/jpeg_slice_encoder.h
	$(CC) $(CFLAGS) -I../module-stream/source -o $@ jpeg_enc.c $(ENC) -ljpeg

clean:
	rm -f jpeg_enc
.PHONY: clean
