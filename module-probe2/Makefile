#---------------------------------------------------------------------------------
# probe2 CXI sysmodule build (vehicle B). Based on module-probe/Makefile.
# RSF and TARGET are selectable so one tree builds both CXI variants:
#   make -f Makefile TARGET=probe2-baseline BUILD=build-base RSF=probe2.rsf
#   make -f Makefile TARGET=probe2-mapping  BUILD=build-map  RSF=probe2-map.rsf
# Run via ./build.sh (sets DEVKITPRO/DEVKITARM and puts tools/ on PATH).
#---------------------------------------------------------------------------------
.SUFFIXES:

ifeq ($(strip $(DEVKITARM)),)
$(error "Please set DEVKITARM in your environment (or run ./build.sh)")
endif

TOPDIR ?= $(CURDIR)
include $(DEVKITARM)/3ds_rules

TARGET		?=	probe2-baseline
BUILD		?=	build-base
RSF		?=	probe2.rsf
SOURCES		:=	source
INCLUDES	:=	include

#---------------------------------------------------------------------------------
ARCH	:=	-march=armv6k -mtune=mpcore -mfloat-abi=hard -mtp=soft

CFLAGS	:=	-g -Wall -O2 -mword-relocations \
			-ffunction-sections -fdata-sections \
			$(ARCH)
CFLAGS	+=	$(INCLUDE) -D__3DS__ -DVEHICLE_CXI=1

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
	@$(MAKE) --no-print-directory -C $(BUILD) -f $(CURDIR)/Makefile TARGET=$(TARGET) BUILD=$(BUILD) RSF=$(RSF)

$(BUILD):
	@mkdir -p $@

clean:
	@echo clean ...
	@rm -fr build-base build-map probe2-baseline.elf probe2-baseline.cxi probe2-mapping.elf probe2-mapping.cxi

#---------------------------------------------------------------------------------
else

# The RSF is a real input: editing it (e.g. TitleInfo Version, which sets
# the program-ID low byte) must relink the CXI.
$(OUTPUT).cxi	:	$(OUTPUT).elf $(TOPDIR)/$(RSF)
	@makerom -f ncch -rsf $(TOPDIR)/$(RSF) -o $@ -elf $<
	@echo "built ... $(notdir $@)"

$(OUTPUT).elf	:	$(OFILES)

-include $(DEPSDIR)/*.d

endif
