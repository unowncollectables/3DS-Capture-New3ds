#---------------------------------------------------------------------------------
# 3DS Capture — build-chain lane. Builds a minimal Luma sysmodule .cxi:
#   arm-none-eabi-gcc -> probe.elf -> makerom -> probe.cxi
# Run via ./build.sh (sets DEVKITPRO/DEVKITARM and puts tools/ on PATH).
#---------------------------------------------------------------------------------
.SUFFIXES:

ifeq ($(strip $(DEVKITARM)),)
$(error "Please set DEVKITARM in your environment (or run ./build.sh)")
endif

TOPDIR ?= $(CURDIR)
include $(DEVKITARM)/3ds_rules

TARGET		:=	probe
BUILD		:=	build
SOURCES		:=	source
INCLUDES	:=	include

#---------------------------------------------------------------------------------
ARCH	:=	-march=armv6k -mtune=mpcore -mfloat-abi=hard -mtp=soft

CFLAGS	:=	-g -Wall -O2 -mword-relocations \
			-ffunction-sections -fdata-sections \
			$(ARCH)
CFLAGS	+=	$(INCLUDE) -D__3DS__

ASFLAGS	:=	-g $(ARCH)
LDFLAGS	=	-specs=3dsx.specs -g $(ARCH) -Wl,-Map,$(notdir $*.map) -Wl,--gc-sections

LIBS	:=	-lctru -lm
LIBDIRS	:=	$(CTRULIB)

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
	@rm -fr $(BUILD) $(TARGET).elf $(TARGET).cxi

#---------------------------------------------------------------------------------
else

# The RSF is a real input: editing it (e.g. TitleInfo Version, which sets
# the program-ID low byte) must relink the CXI.
$(OUTPUT).cxi	:	$(OUTPUT).elf $(TOPDIR)/probe.rsf
	@makerom -f ncch -rsf $(TOPDIR)/probe.rsf -o $@ -elf $<
	@echo "built ... $(notdir $@)"

$(OUTPUT).elf	:	$(OFILES)

-include $(DEPSDIR)/*.d

endif
