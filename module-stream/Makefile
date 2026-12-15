#---------------------------------------------------------------------------------
# 3DS Capture — sysmodule streaming build (Lane 11).
# Copied from lanes/buildchain (BUILDCHAIN.md SS7): same chain,
#   arm-none-eabi-gcc -> 3dscapture.elf -> makerom -> 3dscapture.cxi
# plus libjpeg-turbo from devkitPro portlibs (encoder BUILD-NOTES.md,
# Option A) for the app-sized encoder link.
# Run via ./build.sh.
#---------------------------------------------------------------------------------
.SUFFIXES:

ifeq ($(strip $(DEVKITARM)),)
$(error "Please set DEVKITARM in your environment (or run ./build.sh)")
endif

TOPDIR ?= $(CURDIR)
include $(DEVKITARM)/3ds_rules

TARGET		:=	3dscapture
BUILD       := build
ifeq ($(COMPACT),1)
BUILD       := build-compact
endif
SOURCES		:=	source
INCLUDES	:=	include

#---------------------------------------------------------------------------------
ARCH	:=	-march=armv6k -mtune=mpcore -mfloat-abi=hard -mtp=soft

CFLAGS	:=	-g -Wall -Wextra -O2 -mword-relocations \
			-ffunction-sections -fdata-sections \
			$(ARCH)
CFLAGS	+=	$(INCLUDE) -D__3DS__

ifeq ($(COMPACT),1)
CFLAGS += -DCAPTURE_COMPACT
endif

ASFLAGS	:=	-g $(ARCH)
LDFLAGS	=	-specs=3dsx.specs -g $(ARCH) -Wl,-Map,$(notdir $*.map) -Wl,--gc-sections

LIBS	:=	-ljpeg -lctru -lm
LIBDIRS	:=	$(CTRULIB) $(DEVKITPRO)/portlibs/3ds

#---------------------------------------------------------------------------------
ifneq ($(BUILD),$(notdir $(CURDIR)))

export OUTPUT	:=	$(CURDIR)/$(TARGET)
export TOPDIR	:=	$(CURDIR)
export VPATH	:=	$(foreach dir,$(SOURCES),$(CURDIR)/$(dir))
export DEPSDIR	:=	$(CURDIR)/$(BUILD)

CFILES		:=	$(foreach dir,$(SOURCES),$(notdir $(wildcard $(dir)/*.c)))
SFILES		:=	$(foreach dir,$(SOURCES),$(notdir $(wildcard $(dir)/*.s)))
export OFILES	:=	$(CFILES:.c=.o) $(SFILES:.s=.o)
export LD	:=	$(CC)
export INCLUDE	:=	$(foreach dir,$(INCLUDES),-I$(CURDIR)/$(dir)) \
			$(foreach dir,$(LIBDIRS),-I$(dir)/include) \
			-I$(CURDIR)/$(BUILD)
export LIBPATHS	:=	$(foreach dir,$(LIBDIRS),-L$(dir)/lib)

.PHONY: all clean
all: $(BUILD)
	@$(MAKE) --no-print-directory -C $(BUILD) -f $(CURDIR)/Makefile

$(BUILD):
	@mkdir -p $@

clean:
	@echo clean ...
	@rm -fr $(BUILD) $(TARGET).elf $(TARGET).cxi $(TARGET)-ext.cxi

#---------------------------------------------------------------------------------
else

# Two CXIs from the same ELF: the default exheader (stream.rsf) and the
# opt-in -ext exheader (stream-ext.rsf: extra grants for fb_method=vram/
# gsp, sleep_pause, encode_core -- see its header).
all_cxi	:	$(OUTPUT).cxi $(OUTPUT)-ext.cxi

# The RSF is a real input: editing it (e.g. TitleInfo Version, which sets
# the program-ID low byte) must relink the CXI.
$(OUTPUT)-ext.cxi	:	$(OUTPUT).elf $(TOPDIR)/stream-ext.rsf
	@makerom -f ncch -rsf $(TOPDIR)/stream-ext.rsf -o $@ -elf $<
	@echo "built ... $(notdir $@)"

$(OUTPUT).cxi	:	$(OUTPUT).elf $(TOPDIR)/stream.rsf
	@makerom -f ncch -rsf $(TOPDIR)/stream.rsf -o $@ -elf $<
	@echo "built ... $(notdir $@)"

# Both profiles share output names. Always relink the selected objects
# so switching back to an older build directory cannot ship stale code.
.PHONY: FORCE
FORCE:
$(OUTPUT).elf	:	$(OFILES) FORCE

-include $(DEPSDIR)/*.d

endif
