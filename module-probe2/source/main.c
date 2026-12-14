// probe2: 3DS Capture PATH-BATTERY probe (lane s3-probe2).
//
// One codebase, two vehicles (selected at compile time):
//   VEHICLE_CXI (default): Luma sysmodule CXI, same program ID/filename
//     as the original probe; log = sdmc:/3ds-capture/capture.log.
//     NEVER calls gspInit -- raw srv handles + raw IPC only.
//   VEHICLE_APP: ordinary .3dsx homebrew app (Homebrew Launcher);
//     log = sdmc:/3ds-capture/app-probe.log. Adds step V9 (backdoor),
//     which the CXI vehicle does not attempt in this build.
//
// The battery (fixed order, safest first; every attempt emits a flushed
// TRY line before and a RESULT line after):
//   V0 environment fingerprint        V5 gsp no-right queries (raw IPC)
//   V1 mapping census (QueryMemory    V6 GX transfer (TryAcquireRight,
//      on VAs in OUR OWN space)          correct VAs, immediate release)
//   V2 bit-31 register read           V7 DSP audio step (folded in from
//   V3 bit-31 pixel read                 the Package #4 variant, unchanged)
//   V4 static-window pixel read       V8 secondaries (mempool + soc)
//                                     V9 backdoor (APP ONLY, last)
//
// Safety (DESIGN.md S0, binding): SD-card only -- the sole archive ever
// opened is ARCHIVE_SDMC; the only file writes are the vehicle's log
// (plus nothing else). The bit-31 physmem window is WRITABLE hardware-
// wise; this code only ever READS through it. There is no assignment,
// memset, memcpy-destination or cache-store targeting any window VA
// anywhere in this file (the audit lane greps for exactly that).
// No NAND path exists in this file.

#include <3ds.h>
#include <3ds/ipc.h>
#include <3ds/synchronization.h>
#include <3ds/allocator/mappable.h>

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef VEHICLE_APP
#define VEHICLE_NAME "app-3dsx"
#define LOG_PATH     "/3ds-capture/app-probe.log"
#else
#define VEHICLE_NAME "cxi-sysmodule"
#define LOG_PATH     "/3ds-capture/capture.log"
#endif

#define BUILD_ID        "probe-2"
#define FB_BYTES        192000u
#define SLICE_BYTES     25600u
#define LOG_RING_BYTES  8192u
#define CONFIG_BYTES    4096u
#define PROBE_CAP_BYTES 262144u

// PDC framebuffer registers as PHYSICAL addresses (ROSALINA.md/NTR.md
// agree): top A0/A1 0x10400468/46C, fmt 0x10400470, sel 0x10400478,
// stride 0x10400490, right A0/A1 0x10400494/498; bottom +0x100.
#define PA_REG_TOP_A0    0x10400468u
#define PA_REG_TOP_A1    0x1040046Cu
#define PA_REG_TOP_FMT   0x10400470u
#define PA_REG_TOP_SEL   0x10400478u
#define PA_REG_TOP_STR   0x10400490u
#define PA_REG_TOPR_A0   0x10400494u
#define PA_REG_TOPR_A1   0x10400498u
#define PA_REG_BOT_A0    0x10400568u
#define PA_REG_BOT_A1    0x1040056Cu
#define PA_REG_BOT_FMT   0x10400570u
#define PA_REG_BOT_SEL   0x10400578u
#define PA_REG_BOT_STR   0x10400590u

#define BIT31(pa)        ((u32)(pa) | 0x80000000u)
#define STATIC_VRAM_VA   0x1F000000u

#define VRAM_LO 0x18000000u
#define VRAM_HI 0x18600000u
#define FCRAM_LO 0x20000000u
#define FCRAM_HI 0x30000000u

#define CODE_NOT_REGISTERED 0xFFFFFFFFu
#define CODE_GX_TIMEOUT     0xDEAD0001u

// Battery step ids (probe_paths= tokens V1..V9).
#define ST_V1 0
#define ST_V2 1
#define ST_V3 2
#define ST_V4 3
#define ST_V5 4
#define ST_V6 5
#define ST_V7 6
#define ST_V8 7
#define ST_V9 8
static bool g_paths[9];
static bool g_paths_from_config;

// ---------------------------------------------------------------- time
static u64 g_t0_tick;
static u32 now_ms(void)
{
	return (u32)((svcGetSystemTick() - g_t0_tick) / 268112ULL);
}

// ---------------------------------------------------------------- log
static char   g_ring[LOG_RING_BYTES];
static size_t g_ring_len;
static char   g_line[512];
static FS_Archive g_sdmc;
static bool   g_sdmc_open;
static Handle g_logfile;
static bool   g_logfile_open;
static u64    g_log_offset;

static void log_raw_write(const char *s, size_t len)
{
	if (g_logfile_open) {
		u32 written = 0;
		if (R_SUCCEEDED(FSFILE_Write(g_logfile, &written, g_log_offset,
				s, (u32)len, FS_WRITE_FLUSH)))
			g_log_offset += written;
	}
}

static void log_line(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(g_line, sizeof(g_line), fmt, ap);
	va_end(ap);
	if (n < 0)
		return;
	if ((size_t)n >= sizeof(g_line))
		n = (int)sizeof(g_line) - 1;
	g_line[n++] = '\n';
	if (g_ring_len + (size_t)n > sizeof(g_ring)) {
		size_t keep = sizeof(g_ring) - (size_t)n;
		memmove(g_ring, g_ring + (g_ring_len - keep), keep);
		g_ring_len = keep;
	}
	memcpy(g_ring + g_ring_len, g_line, (size_t)n);
	g_ring_len += (size_t)n;
	log_raw_write(g_line, (size_t)n);
}

static void log_flush_ring(void)
{
	if (!g_logfile_open)
		return;
	u32 written = 0;
	if (R_SUCCEEDED(FSFILE_Write(g_logfile, &written, 0, g_ring,
			(u32)g_ring_len, FS_WRITE_FLUSH)))
		g_log_offset = written;
}

// ---------------------------------------------------------------- config
static int  cfg_port = 39733;
static int  cfg_fps_cap = 30;
static int  cfg_quality = 75;
static char cfg_screens[8] = "top";
static int  cfg_discovery = 1;
static int  cfg_source_sd = 0;

static void parse_probe_paths(const char *v)
{
	// Tokens: V1..V9 separated by ',' ' ' ';' or '|'. "all" = default.
	char buf[128];
	snprintf(buf, sizeof(buf), "%s", v);
	bool any = false;
	for (char *tok = strtok(buf, ", ;|"); tok; tok = strtok(NULL, ", ;|")) {
		if (!strcasecmp(tok, "all"))
			return;	// leave defaults (all on)
		if ((tok[0] == 'V' || tok[0] == 'v') && tok[1] >= '1' &&
				tok[1] <= '9' && tok[2] == '\0') {
			if (!any) {
				memset(g_paths, 0, sizeof(g_paths));
				any = true;
			}
			g_paths[tok[1] - '1'] = true;
		}
	}
	if (any)
		g_paths_from_config = true;
}

static void config_parse(char *buf)
{
	char *save = NULL;
	for (char *ln = strtok_r(buf, "\n", &save); ln;
			ln = strtok_r(NULL, "\n", &save)) {
		char *hash = strchr(ln, '#');
		if (hash) *hash = '\0';
		char *eq = strchr(ln, '=');
		if (!eq) continue;
		*eq = '\0';
		char *k = ln, *v = eq + 1;
		while (*k == ' ' || *k == '\t') k++;
		while (*v == ' ' || *v == '\t') v++;
		size_t vl = strlen(v);
		while (vl && (v[vl-1] == ' ' || v[vl-1] == '\t' || v[vl-1] == '\r'))
			v[--vl] = '\0';
		if (!strcasecmp(k, "port")) {
			int p = atoi(v);
			if (p >= 1024 && p <= 65535) cfg_port = p;
		} else if (!strcasecmp(k, "fps_cap")) {
			int f = atoi(v);
			if (f >= 1 && f <= 30) cfg_fps_cap = f;
		} else if (!strcasecmp(k, "jpeg_quality")) {
			int q = atoi(v);
			if (q >= 40 && q <= 95) cfg_quality = q;
		} else if (!strcasecmp(k, "screens")) {
			if (!strcasecmp(v, "top") || !strcasecmp(v, "bottom") ||
					!strcasecmp(v, "both"))
				snprintf(cfg_screens, sizeof(cfg_screens), "%s", v);
		} else if (!strcasecmp(k, "discovery")) {
			cfg_discovery = strcasecmp(v, "off") != 0;
		} else if (!strcasecmp(k, "probe_paths")) {
			parse_probe_paths(v);
		}
	}
}

// ---------------------------------------------------------------- checksum
static u64 checksum64(const u8 *p, size_t n, u64 *nonzero_out)
{
	u64 h = 1469598103934665603ULL;
	u64 nz = 0;
	for (size_t i = 0; i < n; i++) {
		h ^= p[i];
		h *= 1099511628211ULL;
		if (p[i]) nz++;
	}
	if (nonzero_out) *nonzero_out = nz;
	return h;
}

// Streaming FNV-1a over a READ-ONLY window pointer, in 4 KiB chunks
// staged through our own buffer (the window itself is only ever read).
static u64 checksum_window(const volatile u8 *src, size_t n, u64 *nonzero_out)
{
	u8 stage[4096];
	u64 h = 1469598103934665603ULL;
	u64 nz = 0;
	size_t off = 0;
	while (off < n) {
		size_t chunk = n - off;
		if (chunk > sizeof(stage)) chunk = sizeof(stage);
		for (size_t i = 0; i < chunk; i++)
			stage[i] = src[off + i];
		for (size_t i = 0; i < chunk; i++) {
			h ^= stage[i];
			h *= 1099511628211ULL;
			if (stage[i]) nz++;
		}
		off += chunk;
	}
	if (nonzero_out) *nonzero_out = nz;
	return h;
}

// ---------------------------------------------------------------- state
static bool g_fs_ok;
static s64  g_soc_ms = -1;
static u32  g_top_phys, g_top_r_phys, g_bottom_phys;
static u32  g_fb_format, g_fb_stride;
static bool g_addr_ok;
static bool g_census_reg_mapped, g_census_static_mapped;
static bool g_census_bit31vram_known, g_census_bit31vram_mapped;
static u32  g_frame_bytes;	// derived stored-frame size for top
static u64  g_px64_cs;		// first-64 checksum of best pixel path
static bool g_px64_have;

// Per-path verdicts: 0=unrun 1=WORKS 2=DENIED 3=FAULTED 4=SKIPPED
static int  g_pv[6];
static char g_pv_reason[6][48];
static const char *const PV_NAMES[6] = {
	"bit31-regs", "bit31-pixels", "static-window",
	"gsp-info", "gx-transfer", "backdoor"
};
static void set_pv(int idx, int res, const char *reason)
{
	g_pv[idx] = res;
	snprintf(g_pv_reason[idx], sizeof(g_pv_reason[idx]), "%s", reason);
}
static const char *pv_str(int res)
{
	switch (res) {
		case 1: return "WORKS";
		case 2: return "DENIED";
		case 3: return "FAULTED";
		default: return "SKIPPED";
	}
}

// ---------------------------------------------------------------- services
static Result try_service_session(const char *name)
{
	bool registered = false;
	srvIsServiceRegistered(&registered, name);
	if (!registered)
		return (Result)CODE_NOT_REGISTERED;
	Handle h = 0;
	Result r = srvGetServiceHandle(&h, name);
	if (R_SUCCEEDED(r) && h)
		svcCloseHandle(h);
	return r;
}

static void log_svc(const char *name, Result r)
{
	log_line("3DSCAP PROBE try=svc name=%s", name);
	log_line("3DSCAP SVC name=%s result=%s code=0x%08lx",
		name, R_SUCCEEDED(r) ? "GRANTED" : "DENIED",
		(unsigned long)(u32)r);
}

// Raw gsp::Gpu session (NO gspInit, NO right -- see GRANTS.md S0.2).
static Handle g_gsp;
static bool   g_gsp_session;

static Result raw_gsp_open(void)
{
	bool registered = false;
	srvIsServiceRegistered(&registered, "gsp::Gpu");
	if (!registered)
		return (Result)CODE_NOT_REGISTERED;
	return srvGetServiceHandle(&g_gsp, "gsp::Gpu");
}

// TryAcquireRight, cmd 0x00150002 (no libctru wrapper exists).
static Result raw_try_acquire_right(void)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0x15, 1, 2);
	cmdbuf[1] = 0;	// flags
	cmdbuf[2] = IPC_Desc_SharedHandles(1);
	cmdbuf[3] = CUR_PROCESS_HANDLE;
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	return (Result)cmdbuf[1];
}

static Result raw_release_right(void)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0x17, 0, 0);
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	return (Result)cmdbuf[1];
}

// ReadHWRegs, cmd 0x00040080 (rights-required per 3dbrew; V5 logs the
// code it actually gets without the right).
static Result raw_read_hwregs(u32 off, u32 *out)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0x4, 2, 0);
	cmdbuf[1] = off;
	cmdbuf[2] = 4;
	cmdbuf[0x40] = IPC_Desc_StaticBuffer(4, 0);
	cmdbuf[0x40 + 1] = (u32)out;
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	return (Result)cmdbuf[1];
}

// ImportDisplayCaptureInfo, cmd 0x00180000 (not right-gated).
static Result raw_import_capture(GSPGPU_CaptureInfo *info)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0x18, 0, 0);
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	ret = (Result)cmdbuf[1];
	if (R_SUCCEEDED(ret))
		memcpy(info, &cmdbuf[2], 0x20);
	return ret;
}

static Result raw_register_relay(Handle evt, Handle *out_mem, u8 *out_tid)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0x13, 1, 2);
	cmdbuf[1] = 1;	// flags, as libctru gspInit passes
	cmdbuf[2] = IPC_Desc_SharedHandles(1);
	cmdbuf[3] = evt;
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	ret = (Result)cmdbuf[1];
	if (R_SUCCEEDED(ret)) {
		if (out_tid) *out_tid = (u8)(cmdbuf[2] & 0xFF);
		if (out_mem) *out_mem = cmdbuf[4];
	}
	return ret;
}

static Result raw_unregister_relay(void)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0x14, 0, 0);
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	return (Result)cmdbuf[1];
}

static Result raw_trigger_queue(void)
{
	u32 *cmdbuf = getThreadCommandBuffer();
	cmdbuf[0] = IPC_MakeHeader(0xC, 0, 0);
	Result ret = svcSendSyncRequest(g_gsp);
	if (R_FAILED(ret)) return ret;
	return (Result)cmdbuf[1];
}

// GX command submission into the relay-queue shared memory. Mirrors
// libctru gspSubmitGxCommand's LDREX/STREX header discipline.
static Result gx_submit(u8 *shared, u8 tid, const u32 gxcmd[8])
{
	u32 *queue = (u32 *)(shared + 0x800 + tid * 0x200);
	u32 header = (u32)__ldrex((s32 *)queue);
	u8 index = (u8)(header & 0xFF);
	u8 total = (u8)((header >> 8) & 0xFF);
	if (total >= 15)
		return (Result)0xDEAD0002;
	u8 next = (u8)((index + total) % 15);
	memcpy(&queue[8 * (1 + next)], gxcmd, 0x20);
	__dsb();
	total++;
	header = (header & 0xFFFF00FF) | ((u32)total << 8);
	while (1) {
		if (!__strex((s32 *)queue, (s32)header)) break;
		header = (u32)__ldrex((s32 *)queue);
		total = (u8)(((header & 0xFF00) >> 8) + 1);
		header = (header & 0xFFFF00FF) | (((u32)total << 8) & 0xFF00);
	}
	if (total == 1)
		return raw_trigger_queue();
	return 0;
}

// ---------------------------------------------------------------- census
// svcQueryMemory on a VA in OUR OWN space (the methodologically correct
// use -- GRANTS.md S3). Returns true if mapped; fills mapped/readable.
static bool census_va(u32 va, const char *label, bool *readable_out)
{
	MemInfo info;
	PageInfo page;
	memset(&info, 0, sizeof(info));
	memset(&page, 0, sizeof(page));
	log_line("3DSCAP PROBE2 try=census va=0x%08lx label=%s",
		(unsigned long)va, label);
	Result qr = svcQueryMemory(&info, &page, va);
	bool mapped = R_SUCCEEDED(qr) && info.state != MEMSTATE_FREE;
	bool readable = mapped && (info.perm & MEMPERM_READ);
	if (readable_out) *readable_out = readable;
	log_line("3DSCAP PROBE2 census va=0x%08lx label=%s mapped=%s readable=%s state=%lu perm=%lu result=%s code=0x%08lx",
		(unsigned long)va, label, mapped ? "yes" : "no",
		readable ? "yes" : "no", (unsigned long)info.state,
		(unsigned long)info.perm, R_SUCCEEDED(qr) ? "OK" : "FAIL",
		(unsigned long)(u32)qr);
	return mapped;
}

// Read one PDC register through the bit-31 window. READ ONLY.
static u32 win_reg(u32 pa)
{
	return *(const volatile u32 *)BIT31(pa);
}

static bool addr_plausible(u32 a)
{
	return (a >= VRAM_LO && a < VRAM_HI) || (a >= FCRAM_LO && a < FCRAM_HI);
}

static u32 bpp_of(u32 fmt)
{
	switch (fmt & 7) {
		case 0: return 4;
		case 1: return 3;
		default: return 2;
	}
}

// Full-frame read attempt through a READ-ONLY window VA. Emits the
// 64-byte read, the full-frame read and the 500 ms liveness re-read.
static bool window_pixel_read(const char *method, u32 win_va,
		u64 *full_cs_out)
{
	u8 first64[64];
	const volatile u8 *src = (const volatile u8 *)win_va;
	log_line("3DSCAP PROBE2 try=pixel-read method=%s va=0x%08lx bytes=64",
		method, (unsigned long)win_va);
	for (int i = 0; i < 64; i++)
		first64[i] = src[i];
	u64 nz64 = 0;
	u64 cs64 = checksum64(first64, 64, &nz64);
	log_line("3DSCAP PROBE2 pixel-read method=%s bytes=64 result=OK checksum=0x%016llx nonzero_bytes=%llu",
		method, (unsigned long long)cs64, (unsigned long long)nz64);
	if (!g_px64_have) {
		g_px64_cs = cs64;
		g_px64_have = true;
	}

	log_line("3DSCAP PROBE2 try=pixel-read method=%s va=0x%08lx bytes=%lu",
		method, (unsigned long)win_va, (unsigned long)g_frame_bytes);
	u64 nz = 0;
	u64 cs = checksum_window(src, g_frame_bytes, &nz);
	log_line("3DSCAP FB read method=%s result=OK checksum=0x%016llx nonzero_bytes=%llu",
		method, (unsigned long long)cs, (unsigned long long)nz);
	if (full_cs_out) *full_cs_out = cs;

	svcSleepThread(500000000ULL);	// 500 ms liveness gap
	u64 nz2 = 0;
	u64 cs2 = checksum_window(src, g_frame_bytes, &nz2);
	const char *live = (cs2 != cs && nz > 0 && nz2 > 0) ? "CHANGED" :
		(cs2 == cs) ? "UNCHANGED" : "UNPROVEN";
	log_line("3DSCAP PROBE liveness result=%s checksum1=0x%016llx checksum2=0x%016llx",
		live, (unsigned long long)cs, (unsigned long long)cs2);
	return nz > 0;
}

// ==================================================================
// AUDIO PROBE STEP -- folded in from lanes/s2-audioprobe (Package #4
// variant) UNCHANGED in behaviour and log dialect. See AUDIO-PROBE.md
// there: query-then-read of the two DSP shared areas, read-only.
// ==================================================================
#define DSP_AREA0_PHYS  0x1FF50000u
#define DSP_AREA1_PHYS  0x1FF70000u
#define DSP_AREA_BYTES  0x8000u
#define DSP_OUT_OFF     0x0A80u
#define DSP_OUT_BYTES   640u
#define DSP_FC_OFF      0x7FFEu

typedef struct {
	bool readable;
	u16  fc[3];
	u64  out_cs[3];
	u64  out_nz[3];
	bool have[3];
} DspAreaObs;

static DspAreaObs g_dsp_obs[2];

static void dsp_read_set(int idx, int set)
{
	const u32 base = idx ? DSP_AREA1_PHYS : DSP_AREA0_PHYS;
	svcInvalidateProcessDataCache(CUR_PROCESS_HANDLE, base,
		DSP_AREA_BYTES);
	const volatile u8 *area = (const volatile u8 *)base;
	u16 fc = 0;
	memcpy(&fc, (const void *)(area + DSP_FC_OFF), sizeof(fc));
	u8 out[DSP_OUT_BYTES];
	memcpy(out, (const void *)(area + DSP_OUT_OFF), DSP_OUT_BYTES);
	u64 nz = 0;
	u64 cs = checksum64(out, DSP_OUT_BYTES, &nz);
	g_dsp_obs[idx].fc[set] = fc;
	g_dsp_obs[idx].out_cs[set] = cs;
	g_dsp_obs[idx].out_nz[set] = nz;
	g_dsp_obs[idx].have[set] = true;
	log_line("3DSCAP DSP read area=%d set=%d phys=0x%08lx frame_counter=%u output_checksum=0x%016llx output_nonzero_bytes=%llu tick_ms=%lu",
		idx, set, (unsigned long)base, (unsigned)fc,
		(unsigned long long)cs, (unsigned long long)nz,
		(unsigned long)now_ms());
}

static void audio_probe_step(void)
{
	const u32 bases[2] = { DSP_AREA0_PHYS, DSP_AREA1_PHYS };
	log_line("3DSCAP DSP try=tap method=querymem-then-read areas=0x%08lx,0x%08lx mode=read-only grants_added=none",
		(unsigned long)bases[0], (unsigned long)bases[1]);
	bool any_readable = false;
	for (int i = 0; i < 2; i++) {
		MemInfo info;
		PageInfo page;
		memset(&info, 0, sizeof(info));
		memset(&page, 0, sizeof(page));
		log_line("3DSCAP DSP try=querymem area=%d phys=0x%08lx",
			i, (unsigned long)bases[i]);
		Result qr = svcQueryMemory(&info, &page, bases[i]);
		bool mapped = R_SUCCEEDED(qr) && info.state != MEMSTATE_FREE;
		bool readable = mapped && (info.perm & MEMPERM_READ);
		g_dsp_obs[i].readable = readable;
		if (readable)
			any_readable = true;
		log_line("3DSCAP DSP query area=%d phys=0x%08lx mapped=%s readable=%s result=%s code=0x%08lx",
			i, (unsigned long)bases[i],
			mapped ? "yes" : "no", readable ? "yes" : "no",
			R_SUCCEEDED(qr) ? "OK" : "FAIL",
			(unsigned long)(u32)qr);
	}
	if (!any_readable) {
		log_line("3DSCAP DSP VERDICT tap=DENIED branch=C1-FAIL reason=no-area-mapped-readable");
		return;
	}
	u32 tick_start = now_ms();
	for (int i = 0; i < 2; i++)
		if (g_dsp_obs[i].readable)
			dsp_read_set(i, 0);
	svcSleepThread(50000000ULL);
	for (int i = 0; i < 2; i++)
		if (g_dsp_obs[i].readable)
			dsp_read_set(i, 1);
	for (int s = 0; s < 60; s++)
		svcSleepThread(1000000000ULL);
	u32 tick_end = now_ms();
	for (int i = 0; i < 2; i++)
		if (g_dsp_obs[i].readable)
			dsp_read_set(i, 2);
	void *pool_probe = linearAlloc(65536);
	log_line("3DSCAP DSP pool-check mapping_cost_bytes=0 extra_alloc_64k=%s",
		pool_probe ? "OK" : "FAIL");
	if (pool_probe)
		linearFree(pool_probe);
	bool any_advancing = false, any_live_mix = false;
	for (int i = 0; i < 2; i++) {
		if (!g_dsp_obs[i].readable)
			continue;
		DspAreaObs *o = &g_dsp_obs[i];
		u16 d50 = (u16)(o->fc[1] - o->fc[0]);
		u16 d60 = (u16)(o->fc[2] - o->fc[0]);
		bool advancing = d50 > 0 && d60 > 0;
		bool changed = o->out_cs[0] != o->out_cs[1] ||
			o->out_cs[1] != o->out_cs[2];
		bool nonzero = o->out_nz[2] > 0;
		bool parity_ok = ((o->fc[2] & 1) != 0) == (i == 1);
		if (advancing)
			any_advancing = true;
		if (advancing && changed && nonzero)
			any_live_mix = true;
		u32 elapsed = tick_end - tick_start;
		u32 fc_rate_milli = elapsed ?
			(u32)((u64)d60 * 1000000ULL / elapsed) : 0;
		log_line("3DSCAP DSP area=%d summary counter_delta_50ms=%u counter_delta_60s=%u counter_rate_milli_per_sec=%lu parity_ok=%s samples_changed=%s samples_nonzero=%s",
			i, (unsigned)d50, (unsigned)d60,
			(unsigned long)fc_rate_milli,
			parity_ok ? "yes" : "no",
			changed ? "yes" : "no", nonzero ? "yes" : "no");
		log_line("3DSCAP DSP drift area=%d fc_start=%u fc_end=%u tick_start_ms=%lu tick_end_ms=%lu",
			i, (unsigned)o->fc[0], (unsigned)o->fc[2],
			(unsigned long)tick_start, (unsigned long)tick_end);
	}
	if (any_live_mix)
		log_line("3DSCAP DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE reason=counter-advancing+samples-live");
	else if (any_advancing)
		log_line("3DSCAP DSP VERDICT tap=READABLE branch=C1-COUNTER-ONLY reason=counter-advances-but-samples-silent-or-static");
	else
		log_line("3DSCAP DSP VERDICT tap=READABLE branch=C1-UNPROVEN-STATIC reason=counter-not-advancing");
}
// ==================== end AUDIO PROBE STEP ========================

#ifdef VEHICLE_APP
// ==================================================================
// V9 -- svcCustomBackdoor (SVC 0x80) conversion attempt (APP ONLY).
// The kernel-side body is minimal and self-contained: a volatile byte
// copy loop, NO external calls (volatile accesses cannot be turned
// into a memcpy call by the compiler). Addresses are pre-validated by
// V2/V3 before this runs. Stub is in backdoor.s.
// ==================================================================
extern void svcCustomBackdoor(void *func, ...);

typedef struct {
	u32 src_kva;	// kernel VA of the framebuffer (KERNPA2VA)
	u8 *dst;	// caller's user-mode buffer
	u32 size;
	u32 done;	// set to 1 by the kernel-side body on completion
} BdArgs;

static void bd_copy_kernel(BdArgs *a)
{
	const volatile u8 *s = (const volatile u8 *)a->src_kva;
	volatile u8 *d = (volatile u8 *)a->dst;
	for (u32 i = 0; i < a->size; i++)
		d[i] = s[i];
	a->done = 1;
}
#endif

// ---------------------------------------------------------------- main
int main(void)
{
	g_t0_tick = svcGetSystemTick();
	memset(g_paths, 1, sizeof(g_paths));	// default: all steps

	// ---- setup: baseline lines into the ring, services, SD log ----
	log_line("3DSCAP BOOT build=%s proto=WCF2 log=on vehicle=%s",
		BUILD_ID, VEHICLE_NAME);
	log_line("3DSCAP CONFIG source=defaults port=%d fps_cap=%d quality=%d screens=%s discovery=%s",
		cfg_port, cfg_fps_cap, cfg_quality, cfg_screens,
		cfg_discovery ? "on" : "off");

	u8 *frame_buf = (u8 *)linearAlloc(FB_BYTES);
	u8 *slice_buf = (u8 *)linearAlloc(SLICE_BYTES);
	u32 allocd = (frame_buf ? FB_BYTES : 0) + (slice_buf ? SLICE_BYTES : 0);
	log_line("3DSCAP MEM requested=%u allocated=%u result=%s failed_row=%s",
		(unsigned)(FB_BYTES + SLICE_BYTES), (unsigned)allocd,
		(frame_buf && slice_buf) ? "OK" : "FAIL",
		frame_buf ? (slice_buf ? "none" : "slice") : "frame");
	bool mem_floor_ok = frame_buf && slice_buf;

	Result r_srv = srvInit();
	log_svc("srv:", r_srv);
	// Session census only (handles closed at once); the battery's gsp
	// work re-opens its own raw session in V5/V6. NO gspInit anywhere.
	log_svc("gsp::Gpu", try_service_session("gsp::Gpu"));
	Result r_fs_sess = try_service_session("fs:USER");
	log_svc("fs:USER", r_fs_sess);
	u32 soc_first_try_ms = now_ms();
	Result r_soc_sess = try_service_session("soc:U");
	log_svc("soc:U", r_soc_sess);
	if (R_SUCCEEDED(r_soc_sess))
		g_soc_ms = (s64)soc_first_try_ms;

	if (R_SUCCEEDED(r_fs_sess)) {
		Result r = fsInit();
		if (R_FAILED(r))
			log_line("3DSCAP PROBE svc-init name=fs:USER result=FAIL code=0x%08lx",
				(unsigned long)(u32)r);
		else
			g_fs_ok = true;
	}
	if (g_fs_ok) {
		Result r = FSUSER_OpenArchive(&g_sdmc, ARCHIVE_SDMC,
			fsMakePath(PATH_EMPTY, ""));
		if (R_SUCCEEDED(r)) {
			g_sdmc_open = true;
			FSUSER_CreateDirectory(g_sdmc,
				fsMakePath(PATH_ASCII, "/3ds-capture"), 0);
			Handle cf = 0;
			if (R_SUCCEEDED(FSUSER_OpenFile(&cf, g_sdmc,
					fsMakePath(PATH_ASCII, "/3ds-capture/config.txt"),
					FS_OPEN_READ, 0))) {
				static char cbuf[CONFIG_BYTES];
				u32 rd = 0;
				if (R_SUCCEEDED(FSFILE_Read(cf, &rd, 0, cbuf,
						CONFIG_BYTES - 1))) {
					cbuf[rd] = '\0';
					config_parse(cbuf);
					cfg_source_sd = 1;
				}
				FSFILE_Close(cf);
			}
			log_line("3DSCAP CONFIG source=%s port=%d fps_cap=%d quality=%d screens=%s discovery=%s",
				cfg_source_sd ? "sd" : "defaults",
				cfg_port, cfg_fps_cap, cfg_quality, cfg_screens,
				cfg_discovery ? "on" : "off");
			if (R_SUCCEEDED(FSUSER_OpenFile(&g_logfile, g_sdmc,
					fsMakePath(PATH_ASCII, LOG_PATH),
					FS_OPEN_WRITE | FS_OPEN_CREATE, 0))) {
				FSFILE_SetSize(g_logfile, 0);
				g_logfile_open = true;
				log_flush_ring();
			}
		} else {
			log_line("3DSCAP PROBE sdmc-archive result=FAIL code=0x%08lx",
				(unsigned long)(u32)r);
		}
	}
	{
		char set[40];
		int n = 0;
		for (int i = 0; i < 9; i++)
			if (g_paths[i])
				n += snprintf(set + n, sizeof(set) - n, "%sV%d",
					n ? "," : "", i + 1);
		log_line("3DSCAP PROBE2 paths=%s source=%s",
			n ? set : "none",
			g_paths_from_config ? "config" : "default-all");
	}

	// ================= V0: environment fingerprint =================
	log_line("3DSCAP PROBE2 try=fingerprint step=V0");
	{
		u32 kv = osGetKernelVersion();
		log_line("3DSCAP PROBE2 fingerprint vehicle=%s build=%s kernel=0x%08lx mem_app=%lu mem_sys=%lu mem_base=%lu tick_ms=%lu",
			VEHICLE_NAME, BUILD_ID, (unsigned long)kv,
			(unsigned long)osGetMemRegionSize(MEMREGION_APPLICATION),
			(unsigned long)osGetMemRegionSize(MEMREGION_SYSTEM),
			(unsigned long)osGetMemRegionSize(MEMREGION_BASE),
			(unsigned long)now_ms());
	}

	// ================= V1: mapping census =================
	if (g_paths[ST_V1]) {
		log_line("3DSCAP PROBE2 try=census-all step=V1");
		bool rd = false;
		g_census_reg_mapped = census_va(BIT31(PA_REG_TOP_A0),
			"bit31-regs", &rd);
		g_census_static_mapped = census_va(STATIC_VRAM_VA,
			"static-vram", &rd);
		// The bit-31 VRAM VA is censused after V2, once the
		// framebuffer PA is known (see V2 block).
	} else {
		log_line("3DSCAP PROBE2 census-all result=SKIPPED reason=probe_paths");
	}

	// ================= V2: bit-31 register read =================
	if (g_paths[ST_V2]) {
		log_line("3DSCAP PROBE2 try=bit31-regs step=V2 va=0x%08lx",
			(unsigned long)BIT31(PA_REG_TOP_A0));
		u32 a0 = win_reg(PA_REG_TOP_A0);
		u32 a1 = win_reg(PA_REG_TOP_A1);
		u32 b0 = win_reg(PA_REG_TOPR_A0);
		u32 b1 = win_reg(PA_REG_TOPR_A1);
		u32 sel = win_reg(PA_REG_TOP_SEL);
		u32 fmt = win_reg(PA_REG_TOP_FMT);
		u32 strd = win_reg(PA_REG_TOP_STR);
		u32 ba0 = win_reg(PA_REG_BOT_A0);
		u32 ba1 = win_reg(PA_REG_BOT_A1);
		u32 bsel = win_reg(PA_REG_BOT_SEL);
		g_top_phys = (sel & 1) ? a1 : a0;
		g_top_r_phys = (sel & 1) ? b1 : b0;
		g_bottom_phys = (bsel & 1) ? ba1 : ba0;
		g_fb_format = fmt;
		g_fb_stride = strd;
		log_line("3DSCAP FB top phys=0x%08lx bottom phys=0x%08lx result=ADDR_OK code=0x00000000",
			(unsigned long)g_top_phys, (unsigned long)g_bottom_phys);
		log_line("3DSCAP PROBE2 bit31-regs top_a0=0x%08lx top_a1=0x%08lx top_sel=0x%08lx format=0x%08lx stride=%lu bot_a0=0x%08lx bot_a1=0x%08lx bot_sel=0x%08lx",
			(unsigned long)a0, (unsigned long)a1, (unsigned long)sel,
			(unsigned long)fmt, (unsigned long)strd,
			(unsigned long)ba0, (unsigned long)ba1,
			(unsigned long)bsel);
		// Step-3 sanity checks, inherited from the original probe.
		const char *failed = "none";
		if (!g_top_phys || !g_bottom_phys)
			failed = "nonzero";
		else if ((g_top_phys & 7) || (g_bottom_phys & 7) ||
				(g_top_r_phys & 7))
			failed = "align";
		else if (!addr_plausible(g_top_phys) ||
				!addr_plausible(g_bottom_phys) ||
				(g_top_r_phys && !addr_plausible(g_top_r_phys)))
			failed = "range";
		else {
			svcSleepThread(100000000ULL);
			u32 tsel = win_reg(PA_REG_TOP_SEL);
			u32 t2 = (tsel & 1) ? win_reg(PA_REG_TOP_A1)
					    : win_reg(PA_REG_TOP_A0);
			u32 s2 = win_reg(PA_REG_BOT_SEL);
			u32 bt2 = (s2 & 1) ? win_reg(PA_REG_BOT_A1)
					   : win_reg(PA_REG_BOT_A0);
			if (t2 != g_top_phys || bt2 != g_bottom_phys)
				failed = "stable";
			else if (g_top_phys == g_bottom_phys ||
					(g_top_r_phys &&
					 g_top_r_phys == g_bottom_phys))
				failed = "coherent";
		}
		g_addr_ok = !strcmp(failed, "none");
		log_line("3DSCAP PROBE fb-sanity checks=nonzero,align,range,stable,coherent result=%s failed=%s",
			g_addr_ok ? "PASS" : "FAIL", failed);
		if (g_addr_ok) {
			set_pv(0, 1, "window-read-sane");
			// Stored-frame size: stride (bytes/row) x 400 rows,
			// with a format-derived fallback if stride is odd.
			u32 fb = g_fb_stride * 400u;
			if (fb < 48000u || fb > 384000u)
				fb = bpp_of(g_fb_format) * 240u * 400u;
			g_frame_bytes = fb;
			log_line("3DSCAP PROBE2 frame-geometry format=0x%08lx stride=%lu frame_bytes=%lu",
				(unsigned long)g_fb_format,
				(unsigned long)g_fb_stride,
				(unsigned long)g_frame_bytes);
			// V1 supplement: census the bit-31 VRAM VA now
			// that the PA is known.
			if (g_paths[ST_V1] &&
					g_top_phys >= VRAM_LO &&
					g_top_phys < VRAM_HI) {
				bool rd2 = false;
				g_census_bit31vram_mapped = census_va(
					BIT31(g_top_phys), "bit31-vram", &rd2);
				g_census_bit31vram_known = true;
			}
		} else {
			set_pv(0, 2, failed);
		}
	} else {
		log_line("3DSCAP PROBE2 bit31-regs result=SKIPPED reason=probe_paths");
		set_pv(0, 4, "probe_paths");
	}

	// ================= V3: bit-31 pixel read =================
	if (g_paths[ST_V3]) {
		if (!g_addr_ok) {
			log_line("3DSCAP PROBE2 pixel-read method=bit31 result=SKIPPED reason=no-valid-address");
			set_pv(1, 4, "no-valid-address");
		} else if (!g_census_bit31vram_known ||
				!g_census_bit31vram_mapped) {
			log_line("3DSCAP PROBE2 pixel-read method=bit31 result=SKIPPED reason=census-not-mapped");
			set_pv(1, 4, "census-not-mapped");
		} else {
			u64 cs = 0;
			bool nz = window_pixel_read("bit31",
				BIT31(g_top_phys), &cs);
			set_pv(1, nz ? 1 : 2, nz ? "full-frame-nonzero" :
				"frame-all-zero");
		}
	} else {
		set_pv(1, 4, "probe_paths");
	}

	// ================= V4: static-window pixel read =================
	if (g_paths[ST_V4]) {
		if (!g_addr_ok) {
			log_line("3DSCAP PROBE2 pixel-read method=static-window result=SKIPPED reason=no-valid-address");
			set_pv(2, 4, "no-valid-address");
		} else if (!(g_top_phys >= VRAM_LO && g_top_phys < VRAM_HI)) {
			log_line("3DSCAP PROBE2 pixel-read method=static-window result=SKIPPED reason=fb-not-in-vram");
			set_pv(2, 4, "fb-not-in-vram");
		} else if (!g_census_static_mapped) {
			log_line("3DSCAP PROBE2 pixel-read method=static-window result=SKIPPED reason=census-not-mapped");
			set_pv(2, 4, "census-not-mapped");
		} else {
			u32 va = STATIC_VRAM_VA + (g_top_phys - VRAM_LO);
			u64 cs = 0;
			bool nz = window_pixel_read("static-window", va, &cs);
			set_pv(2, nz ? 1 : 2, nz ? "full-frame-nonzero" :
				"frame-all-zero");
		}
	} else {
		set_pv(2, 4, "probe_paths");
	}

	// ================= V5: gsp no-right queries =================
	bool gx_src_static = false;
	if (g_paths[ST_V5] || g_paths[ST_V6]) {
		log_line("3DSCAP PROBE2 try=gsp-session step=V5");
		Result ro = raw_gsp_open();
		g_gsp_session = R_SUCCEEDED(ro);
		log_line("3DSCAP PROBE2 gsp-session result=%s code=0x%08lx",
			g_gsp_session ? "OK" : "FAIL", (unsigned long)(u32)ro);
	}
	if (g_paths[ST_V5]) {
		if (!g_gsp_session) {
			log_line("3DSCAP PROBE2 gsp-info result=SKIPPED reason=no-session");
			set_pv(3, 4, "no-session");
		} else {
			log_line("3DSCAP PROBE2 try=gsp-info method=import-capture step=V5");
			GSPGPU_CaptureInfo info;
			memset(&info, 0, sizeof(info));
			Result ri = raw_import_capture(&info);
			log_line("3DSCAP PROBE2 gsp-info result=%s code=0x%08lx top_fb0=0x%08lx top_fb1=0x%08lx top_format=%lu top_stride=%lu bot_fb0=0x%08lx bot_fb1=0x%08lx bot_format=%lu bot_stride=%lu",
				R_SUCCEEDED(ri) ? "OK" : "FAIL",
				(unsigned long)(u32)ri,
				(unsigned long)(u32)info.screencapture[0].framebuf0_vaddr,
				(unsigned long)(u32)info.screencapture[0].framebuf1_vaddr,
				(unsigned long)info.screencapture[0].format,
				(unsigned long)info.screencapture[0].framebuf_widthbytesize,
				(unsigned long)(u32)info.screencapture[1].framebuf0_vaddr,
				(unsigned long)(u32)info.screencapture[1].framebuf1_vaddr,
				(unsigned long)info.screencapture[1].format,
				(unsigned long)info.screencapture[1].framebuf_widthbytesize);
			// Cross-check vs V2: translate the returned top VA
			// back to a PA (VRAM window or BASE linear window).
			if (R_SUCCEEDED(ri) && g_addr_ok) {
				u32 va = (u32)info.screencapture[0].framebuf0_vaddr;
				u32 pa = 0;
				if (va >= 0x1F000000u && va < 0x1F600000u)
					pa = va - 0x1F000000u + VRAM_LO;
				else if (va >= 0x30000000u && va < 0x40000000u)
					pa = va - 0x10000000u;
				log_line("3DSCAP PROBE2 gsp-info-xcheck top_va=0x%08lx derived_pa=0x%08lx v2_pa=0x%08lx match=%s",
					(unsigned long)va, (unsigned long)pa,
					(unsigned long)g_top_phys,
					(pa && pa == g_top_phys) ? "yes" : "no");
			}
			set_pv(3, R_SUCCEEDED(ri) ? 1 : 2,
				R_SUCCEEDED(ri) ? "import-ok" : "import-failed");
			// Raw ReadHWRegs attempt WITHOUT the right: the
			// result code is the evidence (GRANTS.md: rights-
			// required).
			log_line("3DSCAP PROBE2 try=readhwregs-noright step=V5 offset=0x400468");
			u32 regv = 0;
			Result rr = raw_read_hwregs(0x400468u, &regv);
			log_line("3DSCAP PROBE2 readhwregs-noright result=%s code=0x%08lx value=0x%08lx",
				R_SUCCEEDED(rr) ? "OK" : "FAIL",
				(unsigned long)(u32)rr, (unsigned long)regv);
		}
	} else {
		set_pv(3, 4, "probe_paths");
	}

	// ================= V6: GX transfer, fixed =================
	if (g_paths[ST_V6]) {
		if (!g_gsp_session) {
			log_line("3DSCAP PROBE2 gx-transfer result=SKIPPED reason=no-session");
			set_pv(4, 4, "no-session");
		} else if (!g_addr_ok) {
			log_line("3DSCAP PROBE2 gx-transfer result=SKIPPED reason=no-valid-address");
			set_pv(4, 4, "no-valid-address");
		} else {
			log_line("3DSCAP PROBE2 try=try-acquire-right step=V6");
			Result ra = raw_try_acquire_right();
			log_line("3DSCAP PROBE2 try-acquire-right result=%s code=0x%08lx",
				R_SUCCEEDED(ra) ? "OK" : "FAIL",
				(unsigned long)(u32)ra);
			if (R_FAILED(ra)) {
				log_line("3DSCAP PROBE2 gx-transfer result=SKIPPED reason=right-unavailable");
				set_pv(4, 4, "right-unavailable");
			} else {
				// Source VA: prefer the static VRAM window
				// (V4) -- the VA form GSP can translate;
				// else the bit-31 window VA (V3); else the
				// formula translation of the PA.
				u32 src_va;
				const char *src_kind;
				if (g_pv[2] == 1) {
					src_va = STATIC_VRAM_VA +
						(g_top_phys - VRAM_LO);
					src_kind = "static-window";
					gx_src_static = true;
				} else if (g_pv[1] == 1) {
					src_va = BIT31(g_top_phys);
					src_kind = "bit31-window";
				} else if (g_top_phys >= VRAM_LO &&
						g_top_phys < VRAM_HI) {
					src_va = STATIC_VRAM_VA +
						(g_top_phys - VRAM_LO);
					src_kind = "formula-vram";
				} else {
					src_va = 0x30000000u +
						(g_top_phys - FCRAM_LO);
					src_kind = "formula-fcram-linear";
				}
				(void)gx_src_static;
				log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u",
					(unsigned long)src_va, (unsigned)FB_BYTES);
				Handle evt = 0;
				Handle memh = 0;
				u8 tid = 0;
				u8 *shared = NULL;
				Result stage = svcCreateEvent(&evt, RESET_ONESHOT);
				if (R_SUCCEEDED(stage))
					stage = raw_register_relay(evt, &memh, &tid);
				if (R_SUCCEEDED(stage)) {
					shared = (u8 *)mappableAlloc(0x1000);
					if (shared)
						stage = svcMapMemoryBlock(memh,
							(u32)shared,
							MEMPERM_READWRITE,
							MEMPERM_READWRITE);
					else
						stage = (Result)0xDEAD0003;
				}
				Result gr = stage;
				bool done = false;
				if (R_SUCCEEDED(stage) && frame_buf) {
					u32 in_fmt;
					switch (g_fb_format & 7) {
						case 0: in_fmt = GX_TRANSFER_FMT_RGBA8; break;
						case 1: in_fmt = GX_TRANSFER_FMT_RGB8; break;
						default:
						case 2: in_fmt = GX_TRANSFER_FMT_RGB565; break;
						case 3: in_fmt = GX_TRANSFER_FMT_RGB5A1; break;
						case 4: in_fmt = GX_TRANSFER_FMT_RGBA4; break;
					}
					u32 flags = GX_TRANSFER_FLIP_VERT(0) |
						GX_TRANSFER_OUT_TILED(0) |
						GX_TRANSFER_RAW_COPY(0) |
						GX_TRANSFER_IN_FORMAT(in_fmt) |
						GX_TRANSFER_OUT_FORMAT(GX_TRANSFER_FMT_RGB565) |
						GX_TRANSFER_SCALING(GX_TRANSFER_SCALE_NO);
					memset(frame_buf, 0, FB_BYTES);
					svcFlushProcessDataCache(
						CUR_PROCESS_HANDLE, (u32)frame_buf,
						FB_BYTES);
					u32 gxcmd[8];
					gxcmd[0] = 0x01000100u | 0x03u;
					gxcmd[1] = src_va;
					gxcmd[2] = (u32)frame_buf;	// VA, NOT phys
					gxcmd[3] = GX_BUFFER_DIM(240, 400);
					gxcmd[4] = GX_BUFFER_DIM(240, 400);
					gxcmd[5] = flags;
					gxcmd[6] = gxcmd[7] = 0;
					gr = gx_submit(shared, tid, gxcmd);
					if (R_SUCCEEDED(gr)) {
						// 2 s budget: event wakeups +
						// queue-drain check.
						u32 waited = 0;
						while (waited < 2000) {
							u32 *q = (u32 *)(shared +
								0x800 + tid * 0x200);
							if (((*q >> 8) & 0xFF) == 0) {
								done = true;
								break;
							}
							svcWaitSynchronization(evt,
								100000000LL);
							waited += 100;
						}
						if (!done)
							gr = (Result)CODE_GX_TIMEOUT;
					}
				}
				if (shared) {
					svcUnmapMemoryBlock(memh, (u32)shared);
					mappableFree(shared);
				}
				if (memh) {
					raw_unregister_relay();
					svcCloseHandle(memh);
				}
				if (evt)
					svcCloseHandle(evt);
				if (R_SUCCEEDED(gr) && done) {
					svcInvalidateProcessDataCache(
						CUR_PROCESS_HANDLE, (u32)frame_buf,
						FB_BYTES);
					u64 nz = 0;
					u64 cs = checksum64(frame_buf, FB_BYTES, &nz);
					log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u result=OK code=0x00000000",
						(unsigned long)src_va,
						(unsigned)FB_BYTES);
					log_line("3DSCAP FB read method=gx-transfer result=OK checksum=0x%016llx nonzero_bytes=%llu",
						(unsigned long long)cs,
						(unsigned long long)nz);
					log_line("3DSCAP PROBE2 gx-transfer src_kind=%s src_va=0x%08lx dst_va=0x%08lx",
						src_kind, (unsigned long)src_va,
						(unsigned long)(u32)frame_buf);
					set_pv(4, nz ? 1 : 2, nz ? "transfer-nonzero" :
						"transfer-all-zero");
				} else {
					log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u result=%s code=0x%08lx",
						(unsigned long)src_va,
						(unsigned)FB_BYTES,
						(gr == (Result)CODE_GX_TIMEOUT) ?
							"TIMEOUT" : "FAIL",
						(unsigned long)(u32)gr);
					log_line("3DSCAP FB read method=gx-transfer result=FAIL checksum=0x0000000000000000 nonzero_bytes=0");
					set_pv(4, (gr == (Result)CODE_GX_TIMEOUT) ?
						3 : 2, (gr == (Result)CODE_GX_TIMEOUT) ?
						"queue-timeout" : "submit-failed");
				}
				// Release the right IMMEDIATELY after the
				// transfer evidence is captured.
				Result rrel = raw_release_right();
				log_line("3DSCAP PROBE2 release-right result=%s code=0x%08lx",
					R_SUCCEEDED(rrel) ? "OK" : "FAIL",
					(unsigned long)(u32)rrel);
			}
		}
	} else {
		set_pv(4, 4, "probe_paths");
	}
	if (g_gsp_session) {
		svcCloseHandle(g_gsp);
		g_gsp_session = false;
	}

	// ================= V7: DSP audio step =================
	if (g_paths[ST_V7]) {
		audio_probe_step();
	} else {
		log_line("3DSCAP DSP VERDICT tap=SKIPPED branch=not-run reason=probe_paths");
	}

	// ================= V8: secondaries =================
	bool pool_floor_ok = false;
	if (g_paths[ST_V8]) {
		void *held[24];
		int nheld = 0;
		u32 total = 0;
		for (int i = 0; i < 24; i++) {
			void *p = linearAlloc(65536);
			if (!p) break;
			held[nheld++] = p;
			total += 65536;
		}
		log_line("3DSCAP PROBE mempool max_contiguous=%u total_held=%u ceiling_reached=%s",
			nheld ? 65536u : 0u, (unsigned)total,
			total >= 1572864u ? "yes" : "no");
		for (int i = 0; i < nheld; i++)
			linearFree(held[i]);
		pool_floor_ok = mem_floor_ok &&
			((FB_BYTES + SLICE_BYTES + total) >= PROBE_CAP_BYTES);
		if (g_soc_ms < 0) {
			for (int i = 0; i < 30 && g_soc_ms < 0; i++) {
				svcSleepThread(500000000ULL);
				Result r = try_service_session("soc:U");
				if (R_SUCCEEDED(r))
					g_soc_ms = (s64)now_ms();
				else if (i == 0)
					log_line("3DSCAP PROBE soc-poll result=pending code=0x%08lx",
						(unsigned long)(u32)r);
			}
		}
		if (g_soc_ms >= 0)
			log_line("3DSCAP NET state=WAIT_SOC t_soc_ready=%lld t_iface_up=pending",
				(long long)g_soc_ms);
		else
			log_line("3DSCAP NET state=WAIT_SOC t_soc_ready=pending t_iface_up=pending");
	} else {
		pool_floor_ok = mem_floor_ok;
		log_line("3DSCAP PROBE2 secondaries result=SKIPPED reason=probe_paths");
	}

	// ================= V9: backdoor (APP ONLY, LAST) =================
#ifdef VEHICLE_APP
	if (g_paths[ST_V9]) {
		log_line("3DSCAP PROBE2 try=backdoor step=V9");
		if (!g_addr_ok) {
			log_line("3DSCAP PROBE2 backdoor result=SKIPPED reason=no-valid-address");
			set_pv(5, 4, "no-valid-address");
		} else {
			// POINT OF NO RETURN: everything above is flushed
			// line-by-line; if the SVC faults, the log ends
			// here and that is the evidence.
			log_line("3DSCAP PROBE2 POINT OF NO RETURN step=V9 method=svcCustomBackdoor svc=0x80");
			u32 kv = osGetKernelVersion();
			u32 koff = (GET_VERSION_MINOR(kv) < 44) ?
				0xD0000000u : 0xC0000000u;
			static u8 bd_dst[64];
			memset(bd_dst, 0, sizeof(bd_dst));
			BdArgs args;
			args.src_kva = g_top_phys + koff;
			args.dst = bd_dst;
			args.size = 64;
			args.done = 0;
			log_line("3DSCAP PROBE2 backdoor-args src_pa=0x%08lx src_kva=0x%08lx bytes=64 comparative=%s",
				(unsigned long)g_top_phys,
				(unsigned long)args.src_kva,
				(g_pv[1] == 1 || g_pv[2] == 1) ? "yes" : "no");
			svcCustomBackdoor((void *)bd_copy_kernel, &args);
			if (args.done) {
				u64 nz = 0;
				u64 cs = checksum64(bd_dst, 64, &nz);
				const char *cmp = "na";
				if (g_px64_have)
					cmp = (cs == g_px64_cs) ? "yes" : "no";
				log_line("3DSCAP PROBE2 backdoor result=OK checksum=0x%016llx nonzero_bytes=%llu match_window64=%s",
					(unsigned long long)cs,
					(unsigned long long)nz, cmp);
				set_pv(5, nz ? 1 : 2, nz ? "kernel-copy-nonzero" :
					"kernel-copy-all-zero");
			} else {
				log_line("3DSCAP PROBE2 backdoor result=FAIL reason=done-flag-clear");
				set_pv(5, 3, "done-flag-clear");
			}
		}
	} else {
		set_pv(5, 4, "probe_paths");
	}
#else
	set_pv(5, 4, "cxi-vehicle-not-attempted");
	log_line("3DSCAP PROBE2 backdoor result=SKIPPED reason=cxi-vehicle-not-attempted");
#endif

	// ================= verdicts =================
	for (int i = 0; i < 6; i++)
		log_line("3DSCAP PATH name=%s result=%s reason=%s",
			PV_NAMES[i], pv_str(g_pv[i]), g_pv_reason[i]);

	bool any_pixel = g_pv[1] == 1 || g_pv[2] == 1 || g_pv[4] == 1 ||
		g_pv[5] == 1;
	const char *fb_access = g_pv[4] == 1 ? "gx-transfer" :
		any_pixel ? "direct" : "none";
	bool mem_ok = pool_floor_ok;
	int outcome;
	if (!any_pixel && g_pv[3] != 1 && g_pv[0] != 1)
		outcome = 1;	// O1: nothing at the grant/access layer worked
	else if (!g_addr_ok)
		outcome = 2;	// O2: addresses unobtainable
	else if (g_pv[4] == 1)
		outcome = 3;	// O3: retired via GX transfer
	else if (any_pixel)
		outcome = 4;	// O4: retired via direct read
	else
		outcome = 5;	// O5: addresses known, no read path works
	const char *selftest;
	char reason[32];
	if (!mem_ok) {
		selftest = "INERT";
		snprintf(reason, sizeof(reason), "O6-mempool-floor");
	} else if (!any_pixel && g_pv[4] != 1) {
		selftest = "INERT";
		snprintf(reason, sizeof(reason), "O%d", outcome);
	} else if (g_soc_ms < 0) {
		selftest = "DEGRADED";
		snprintf(reason, sizeof(reason), "O7-soc-never-granted");
	} else {
		selftest = "PASS";
		snprintf(reason, sizeof(reason), "O%d", outcome);
	}
	log_line("3DSCAP PROBE VERDICT fb_access=%s mem_ok=%s soc_ms=%lld outcome=O%d",
		fb_access, mem_ok ? "yes" : "no", (long long)g_soc_ms, outcome);
	log_line("3DSCAP SELFTEST result=%s reason=%s", selftest, reason);

	if (g_logfile_open) FSFILE_Close(g_logfile);
	if (g_sdmc_open) FSUSER_CloseArchive(g_sdmc);
	if (g_fs_ok) fsExit();
	srvExit();

#ifdef VEHICLE_APP
	return 0;
#else
	// CXI vehicle: park inert for the life of the boot (the original
	// probe's posture). Exit only on the srv 0x100 notification.
	for (;;) {
		svcSleepThread(1000000000ULL);
		u32 notId = 0;
		if (R_SUCCEEDED(srvReceiveNotification(&notId)) && notId == 0x100)
			break;
	}
	return 0;
#endif
}
