# Host (PC) tests for module-stream's portable code. Needs a C compiler
# and the libjpeg(-turbo) development headers (Debian/Ubuntu:
# libjpeg62-turbo-dev or libjpeg-turbo8-dev).
#   make test          build + run
#   make bench         also print timings
CC      ?= cc
CFLAGS  ?= -O2 -g
CFLAGS  += -Wall -Wextra -std=gnu11 -I../source -I.
SRC      = test_host.c test_fb.c fake_fbsrc.c ref_wrap.c \
           ../source/capture.c ../source/capture_synth.c ../source/fbconv.c \
           ../source/wire.c \
           ../source/crc32.c ../source/probe.c ../source/governor.c \
           ../source/jpeg_slice_encoder.c ../source/launch.c

.PHONY: test bench clean
test: test_host
	./test_host
bench: test_host
	./test_host --bench
test_host: $(SRC) $(wildcard ../source/*.h) $(wildcard *.h)
	$(CC) $(CFLAGS) -o $@ $(SRC) -ljpeg -lm
clean:
	rm -f test_host
