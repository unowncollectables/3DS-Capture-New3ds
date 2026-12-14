// probe-sysmodule: 3DS Capture Phase 1 PROBE (Lane 10, sysmodule probe #1).
//
// Implements lanes/design-arch/PROBE-PLAN.md exactly as specified there:
// at boot it attempts framebuffer access in the plan's fixed order
// (services -> GPU register read -> address sanity -> memory-map query ->
// GX display transfer into its OWN buffer -> liveness re-transfer ->
// direct read only if the query says mapped+readable), then the plan's
// secondary measurements (memory pool in 64 KiB increments; soc grant
// timing, measurement only), then 10 s framebuffer-address re-validation
// for the life of the boot, then parks inert.
//
// Every attempt is logged before and after it runs, in the
// ARCHITECTURE.md SS6 format, to sdmc:/3ds-capture/capture.log -- the
// probe's ONLY file write. Its only other file access is reading
// sdmc:/3ds-capture/config.txt. No NAND path exists in this file: the
// sole archive ever opened is ARCHIVE_SDMC.
//
// The probe opens NO listening socket, NO socket at all, and no encoder.
// It is an experiment with a log file, not a streamer.
//
// Safety posture (DESIGN.md SS0): if anything fatal fails, the module
// logs SELFTEST result=INERT and parks. It never exits the process,
// never retries a fatal class, and never dereferences a framebuffer
// address on the strength of the register read alone.

#include <3ds.h>

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// ------------------------------------------------------------------
// Constants
// ------------------------------------------------------------------

#define BUILD_ID        "probe-1"
#define FB_BYTES        192000u   // one raw top frame, RGB565 (plan SS1)
#define SLICE_BYTES     25600u    // one 32-line top slice (plan SS1)
#define LOG_RING_BYTES  8192u     // ARCHITECTURE.md SS3 row 9
#define CONFIG_BYTES    4096u     // ARCHITECTURE.md SS3 row 11
#define PROBE_CAP_BYTES 262144u   // plan SS1: total allocations <= 256 KiB

// LCD framebuffer-setup registers, read via GSPGPU_ReadHWRegs.
// GSP register addresses are relative to 0x1EB00000 (3dbrew,
// GPU/External Registers). PDC0 (top) user VA base 0x1EF00400 ->
// offset 0x00400400; PDC1 (bottom) 0x1EF00500 -> offset 0x00400500.
// Within a PDC block: +0x68 framebuffer A first address, +0x6C A second,
// +0x70 format, +0x78 select, +0x90 stride, +0x94 B first, +0x98 B second.
#define REG_PDC0_BASE   0x00400400u
#define REG_PDC1_BASE   0x00400500u
#define PDC_FB_A0       0x68u
#define PDC_FB_A1       0x6Cu
#define PDC_FORMAT      0x70u
#define PDC_SELECT      0x78u
#define PDC_STRIDE      0x90u
#define PDC_FB_B0       0x94u
#define PDC_FB_B1       0x98u

// Plausible physical ranges for framebuffer memory (plan Step 3):
// VRAM 0x18000000-0x18600000 (6 MiB), FCRAM 0x20000000-0x30000000.
#define VRAM_LO 0x18000000u
#define VRAM_HI 0x18600000u
#define FCRAM_LO 0x20000000u
#define FCRAM_HI 0x30000000u

// Sentinel result code used when a service is not even registered with
// srv: at boot: calling srvGetServiceHandle for an unregistered service
// blocks indefinitely, which would hang the probe (and the boot) -- the
// exact failure the log exists to localise. Documented in PROBE-IMPL.md.
#define CODE_NOT_REGISTERED 0xFFFFFFFFu

// ------------------------------------------------------------------
// Time
// ------------------------------------------------------------------

static u64 g_t0_tick;

static u32 now_ms(void)
{
	// System tick runs at 268,111,856 Hz on ARM11 (approx 268112/ms).
	return (u32)((svcGetSystemTick() - g_t0_tick) / 268112ULL);
}

// ------------------------------------------------------------------
// Log: RAM ring first (services are not up yet at BOOT), flushed to the
// SD log file the moment fs:USER + SDMC are available, then written
// through line-by-line with a flush per line, so a hang leaves the
// last TRY line on the card.
// ------------------------------------------------------------------

static char   g_ring[LOG_RING_BYTES];
static size_t g_ring_len;
static char   g_line[512];
static FS_Archive g_sdmc;
static bool   g_sdmc_open;
static Handle g_logfile;
static bool   g_logfile_open;
static u64    g_log_offset;

/* S6-LOG (F-LOG-1, probe analogue): the probe does NOT share the
 * streaming module's stdio log path -- it writes through per line
 * with FSFILE_Write -- but it had the same accounting gap: a short
 * or failed write lost bytes uncounted. These counters close it;
 * they are surfaced on the "3DSCAP PROBE logloss" line emitted just
 * before the VERDICT line. */
static u32 g_log_lost_records = 0;
static u32 g_log_lost_bytes = 0;

static u32 log_count_records(const char *p, size_t len)
{
	/* Same rule as the streaming module (S6-LOG): a record counts
	 * as lost exactly when its terminating '\n' is among the lost
	 * bytes. */
	u32 rec = 0;
	for (size_t i = 0; i < len; i++) if (p[i] == '\n') rec++;
	return rec;
}

static void log_raw_write(const char *s, size_t len)
{
	if (g_logfile_open) {
		u32 written = 0;
		if (R_SUCCEEDED(FSFILE_Write(g_logfile, &written, g_log_offset,
				s, (u32)len, FS_WRITE_FLUSH))) {
			g_log_offset += written;
			if ((size_t)written < len) {
				g_log_lost_bytes += (u32)(len - (size_t)written);
				g_log_lost_records +=
					log_count_records(s + written, len - (size_t)written);
			}
		} else {
			g_log_lost_bytes += (u32)len;
			g_log_lost_records += log_count_records(s, len);
		}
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

	// Append to the RAM ring (drop-oldest is unnecessary: the probe's
	// whole boot log is far smaller than the ring; on overflow we keep
	// the tail, which is where the verdict lives).
	if (g_ring_len + (size_t)n > sizeof(g_ring)) {
		size_t keep = sizeof(g_ring) - (size_t)n;
		memmove(g_ring, g_ring + (g_ring_len - keep), keep);
		g_ring_len = keep;
	}
	memcpy(g_ring + g_ring_len, g_line, (size_t)n);
	g_ring_len += (size_t)n;

	log_raw_write(g_line, (size_t)n);
}

// Called once fs + SDMC + the log file are open: write everything the
// ring accumulated before the file existed, in order.
static void log_flush_ring(void)
{
	if (!g_logfile_open)
		return;
	u32 written = 0;
	if (R_SUCCEEDED(FSFILE_Write(g_logfile, &written, 0, g_ring,
			(u32)g_ring_len, FS_WRITE_FLUSH))) {
		g_log_offset = written;
		if ((size_t)written < g_ring_len) {
			g_log_lost_bytes += (u32)(g_ring_len - (size_t)written);
			g_log_lost_records += log_count_records(
				g_ring + written, g_ring_len - (size_t)written);
		}
	} else if (g_ring_len) {
		g_log_lost_bytes += (u32)g_ring_len;
		g_log_lost_records += log_count_records(g_ring, g_ring_len);
	}
}

// ------------------------------------------------------------------
// Config (ARCHITECTURE.md SS5 keys; probe forces log=on per plan Step 0)
// ------------------------------------------------------------------

static int  cfg_port = 39733;
static int  cfg_fps_cap = 30;
static int  cfg_quality = 75;
static char cfg_screens[8] = "top";
static int  cfg_discovery = 1;
static int  cfg_source_sd = 0;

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
		}
		// "log" is deliberately not honoured: the plan (Step 0) forces
		// log=on semantics for the probe's own log.
	}
}

// ------------------------------------------------------------------
// Checksum helpers (FNV-1a 64 -- evidence, not cryptography)
// ------------------------------------------------------------------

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

// ------------------------------------------------------------------
// Probe state carried across steps
// ------------------------------------------------------------------

static bool g_gsp_ok;
static bool g_fs_ok;
static u32  g_top_phys, g_top_r_phys, g_bottom_phys;
static u32  g_fb_format, g_fb_stride;
static bool g_addr_ok;
static bool g_gx_ok;
static u64  g_gx_checksum;
static u64  g_gx_nonzero;
static bool g_direct_ok;
static u64  g_direct_checksum;
static int  g_liveness;		// 0=UNPROVEN 1=CHANGED 2=UNCHANGED
static s64  g_soc_ms = -1;	// ms from boot to first soc:U grant, -1=never

// Read one 32-bit PDC register via gsp::Gpu. Returns the service result.
static Result read_pdc(u32 pdc_base, u32 off, u32 *out)
{
	*out = 0;
	return GSPGPU_ReadHWRegs(pdc_base + off, out, 4);
}

// Step 2's register read: both screens' framebuffer addresses + the
// top screen's format/stride (needed to size the Step 4b transfer).
static Result read_fb_regs(u32 *top, u32 *top_r, u32 *bottom,
		u32 *format, u32 *stride)
{
	u32 a0 = 0, a1 = 0, b0 = 0, b1 = 0, sel = 0;
	Result r;
	if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_FB_A0, &a0))) return r;
	if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_FB_A1, &a1))) return r;
	if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_FB_B0, &b0))) return r;
	if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_FB_B1, &b1))) return r;
	if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_SELECT, &sel))) return r;
	if (format) {
		if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_FORMAT, format)))
			return r;
	}
	if (stride) {
		if (R_FAILED(r = read_pdc(REG_PDC0_BASE, PDC_STRIDE, stride)))
			return r;
	}
	u32 bot = 0, bot1 = 0;
	if (R_FAILED(r = read_pdc(REG_PDC1_BASE, PDC_FB_A0, &bot))) return r;
	if (R_FAILED(r = read_pdc(REG_PDC1_BASE, PDC_FB_A1, &bot1))) return r;

	// SELECT bit0 names the displayed framebuffer; A0/A1 are the two
	// top-left buffers, B0/B1 the two top-right (3D) buffers.
	*top = (sel & 1) ? a1 : a0;
	*top_r = (sel & 1) ? b1 : b0;
	*bottom = (sel & 1) ? bot1 : bot;
	return 0;
}

static bool addr_plausible(u32 a)
{
	return (a >= VRAM_LO && a < VRAM_HI) || (a >= FCRAM_LO && a < FCRAM_HI);
}

// Step 4b: one GX display transfer of the top framebuffer into our own
// linear buffer, converted to RGB565 so any source format lands in
// exactly FB_BYTES. gxCmdQueue gives the completion wait a real
// timeout (plan: "wait for completion with a timeout").
static gxCmdEntry_s g_gx_entries[8];
static gxCmdQueue_s g_gx_queue;

static Result gx_transfer_top(u8 *dst_linear)
{
	u32 in_fmt;
	switch (g_fb_format & 7) {
		case 0: in_fmt = GX_TRANSFER_FMT_RGBA8; break;
		case 1: in_fmt = GX_TRANSFER_FMT_RGB8; break;
		default:
		case 2: in_fmt = GX_TRANSFER_FMT_RGB565; break;
		case 3: in_fmt = GX_TRANSFER_FMT_RGB5A1; break;
		case 4: in_fmt = GX_TRANSFER_FMT_RGBA4; break;
	}
	u32 flags = GX_TRANSFER_FLIP_VERT(0) | GX_TRANSFER_OUT_TILED(0) |
		GX_TRANSFER_RAW_COPY(0) |
		GX_TRANSFER_IN_FORMAT(in_fmt) |
		GX_TRANSFER_OUT_FORMAT(GX_TRANSFER_FMT_RGB565) |
		GX_TRANSFER_SCALING(GX_TRANSFER_SCALE_NO);

	memset(&g_gx_queue, 0, sizeof(g_gx_queue));
	g_gx_queue.entries = g_gx_entries;
	g_gx_queue.maxEntries = 8;
	GX_BindQueue(&g_gx_queue);
	gxCmdQueueRun(&g_gx_queue);

	// The framebuffer is stored rotated: 240 px wide x 400 lines in
	// memory, i.e. the 400x240 screen transposed (DESIGN.md SS8.1's
	// native layout). GX takes physical addresses on both sides.
	Result r = GX_DisplayTransfer(
		(u32 *)g_top_phys, GX_BUFFER_DIM(240, 400),
		(u32 *)osConvertVirtToPhys(dst_linear), GX_BUFFER_DIM(240, 400),
		flags);
	bool done = false;
	if (R_SUCCEEDED(r))
		done = gxCmdQueueWait(&g_gx_queue, 2000000000LL); // 2 s
	gxCmdQueueStop(&g_gx_queue);
	GX_BindQueue(NULL);
	if (R_FAILED(r))
		return r;
	if (!done)
		return (Result)0xDEAD0001;	// local TIMEOUT sentinel, logged as such
	// The GPU wrote into our buffer behind the CPU's back: invalidate.
	GSPGPU_InvalidateDataCache(dst_linear, FB_BYTES);
	return 0;
}

// ------------------------------------------------------------------
// Service attempt helper (Step 1). Guards against the unregistered-
// service hang described at CODE_NOT_REGISTERED.
// ------------------------------------------------------------------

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

// ------------------------------------------------------------------
// main
// ------------------------------------------------------------------

int main(void)
{
	g_t0_tick = svcGetSystemTick();

	// ---------------- Step 0: baseline ----------------
	// BOOT + CONFIG (defaults; the SD config, if any, is re-logged
	// with source=sd after fs is up -- the file cannot be read before
	// the fs session exists, see PROBE-IMPL.md).
	log_line("3DSCAP BOOT build=%s proto=WCF2 log=on", BUILD_ID);
	log_line("3DSCAP CONFIG source=defaults port=%d fps_cap=%d quality=%d screens=%s discovery=%s",
		cfg_port, cfg_fps_cap, cfg_quality, cfg_screens,
		cfg_discovery ? "on" : "off");

	// Probe buffers: one full-frame transfer target + one slice
	// buffer, both linear (GX writes physical memory; the transfer
	// target must be physically contiguous).
	u8 *frame_buf = (u8 *)linearAlloc(FB_BYTES);
	u8 *slice_buf = (u8 *)linearAlloc(SLICE_BYTES);
	u32 allocd = (frame_buf ? FB_BYTES : 0) + (slice_buf ? SLICE_BYTES : 0);
	log_line("3DSCAP MEM requested=%u allocated=%u result=%s failed_row=%s",
		(unsigned)(FB_BYTES + SLICE_BYTES), (unsigned)allocd,
		(frame_buf && slice_buf) ? "OK" : "FAIL",
		frame_buf ? (slice_buf ? "none" : "slice") : "frame");

	// ---------------- Step 1: service grants ----------------
	// Declared order = the RSF ServiceAccessControl order = the order
	// the product would ship: srv:, gsp::Gpu, fs:USER, soc:U.
	Result r_srv = srvInit();
	log_svc("srv:", r_srv);

	Result r_gsp_sess = try_service_session("gsp::Gpu");
	log_svc("gsp::Gpu", r_gsp_sess);

	Result r_fs_sess = try_service_session("fs:USER");
	log_svc("fs:USER", r_fs_sess);

	// soc:U's first attempt happens here (Step 1); Step 6 keeps
	// polling and owns the timing verdict.
	u32 soc_first_try_ms = now_ms();
	Result r_soc_sess = try_service_session("soc:U");
	log_svc("soc:U", r_soc_sess);
	if (R_SUCCEEDED(r_soc_sess))
		g_soc_ms = (s64)soc_first_try_ms;

	// Functional inits on top of the granted sessions.
	if (R_SUCCEEDED(r_gsp_sess)) {
		Result r = gspInit();
		if (R_FAILED(r)) {
			log_line("3DSCAP PROBE svc-init name=gsp::Gpu result=FAIL code=0x%08lx",
				(unsigned long)(u32)r);
		} else {
			g_gsp_ok = true;
		}
	}
	if (R_SUCCEEDED(r_fs_sess)) {
		Result r = fsInit();
		if (R_FAILED(r)) {
			log_line("3DSCAP PROBE svc-init name=fs:USER result=FAIL code=0x%08lx",
				(unsigned long)(u32)r);
		} else {
			g_fs_ok = true;
		}
	}

	// Bring up the SD log as soon as fs allows: open the SDMC archive
	// (the ONLY archive this module ever opens), create our folder,
	// read config if present, open/truncate the log, flush the ring.
	if (g_fs_ok) {
		Result r = FSUSER_OpenArchive(&g_sdmc, ARCHIVE_SDMC,
			fsMakePath(PATH_EMPTY, ""));
		if (R_SUCCEEDED(r)) {
			g_sdmc_open = true;
			FSUSER_CreateDirectory(g_sdmc,
				fsMakePath(PATH_ASCII, "/3ds-capture"), 0);
			// Config read (read-only, SD only).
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
			// Log file: create + truncate, SD only.
			if (R_SUCCEEDED(FSUSER_OpenFile(&g_logfile, g_sdmc,
					fsMakePath(PATH_ASCII, "/3ds-capture/capture.log"),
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

	bool mem_floor_ok = frame_buf && slice_buf;

	// ---------------- Step 2: GPU right + register read ----------------
	if (!g_gsp_ok) {
		log_line("3DSCAP PROBE try=fb-addr method=readhwregs");
		log_line("3DSCAP FB top phys=0x00000000 bottom phys=0x00000000 result=SKIPPED reason=no-session code=0x%08lx",
			(unsigned long)(u32)r_gsp_sess);
	} else {
		log_line("3DSCAP PROBE try=gpu-right");
		Result rr = GSPGPU_AcquireRight(0);
		log_line("3DSCAP PROBE gpu-right result=%s code=0x%08lx",
			R_SUCCEEDED(rr) ? "OK" : "FAIL", (unsigned long)(u32)rr);
		// The right is advisory for register reads; a failure is
		// logged and the read is still attempted (the read's own
		// result is the evidence the plan asks for).

		log_line("3DSCAP PROBE try=fb-addr method=readhwregs");
		u32 top = 0, top_r = 0, bot = 0, fmt = 0, stride = 0;
		Result r = read_fb_regs(&top, &top_r, &bot, &fmt, &stride);
		if (R_SUCCEEDED(r)) {
			g_top_phys = top;
			g_top_r_phys = top_r;
			g_bottom_phys = bot;
			g_fb_format = fmt;
			g_fb_stride = stride;
			log_line("3DSCAP FB top phys=0x%08lx bottom phys=0x%08lx result=ADDR_OK code=0x00000000",
				(unsigned long)top, (unsigned long)bot);
			log_line("3DSCAP PROBE fb-regs top_right phys=0x%08lx format=0x%08lx stride=%lu",
				(unsigned long)top_r, (unsigned long)fmt,
				(unsigned long)stride);
		} else {
			log_line("3DSCAP FB top phys=0x00000000 bottom phys=0x00000000 result=ADDR_FAIL code=0x%08lx",
				(unsigned long)(u32)r);
		}

		// ---------------- Step 3: address sanity ----------------
		if (R_SUCCEEDED(r)) {
			const char *failed = "none";
			if (!g_top_phys || !g_bottom_phys)
				failed = "nonzero";
			else if ((g_top_phys & 7) || (g_bottom_phys & 7) ||
					(g_top_r_phys & 7))
				failed = "align";
			else if (!addr_plausible(g_top_phys) ||
					!addr_plausible(g_bottom_phys) ||
					(g_top_r_phys &&
					 !addr_plausible(g_top_r_phys)))
				failed = "range";
			else {
				// Stability: re-read ~100 ms later, must agree.
				svcSleepThread(100000000ULL);
				u32 t2 = 0, tr2 = 0, b2 = 0;
				Result r2 = read_fb_regs(&t2, &tr2, &b2, NULL, NULL);
				if (R_FAILED(r2) || t2 != g_top_phys ||
						b2 != g_bottom_phys)
					failed = "stable";
				else if (g_top_phys == g_bottom_phys ||
						(g_top_r_phys &&
						 g_top_r_phys == g_bottom_phys))
					failed = "coherent";
			}
			g_addr_ok = !strcmp(failed, "none");
			log_line("3DSCAP PROBE fb-sanity checks=nonzero,align,range,stable,coherent result=%s failed=%s",
				g_addr_ok ? "PASS" : "FAIL", failed);
		}
	}

	// ---------------- Step 4: read attempts, safest first ----------------
	bool query_mapped_readable = false;
	if (g_addr_ok) {
		// 4a: memory-map query (pure query, touches nothing).
		const u32 addrs[3] = { g_top_phys, g_top_r_phys, g_bottom_phys };
		const char *names[3] = { "top", "top_right", "bottom" };
		for (int i = 0; i < 3; i++) {
			if (!addrs[i]) continue;
			MemInfo info;
			PageInfo page;
			memset(&info, 0, sizeof(info));
			memset(&page, 0, sizeof(page));
			Result qr = svcQueryMemory(&info, &page, addrs[i]);
			bool mapped = R_SUCCEEDED(qr) &&
				info.state != MEMSTATE_FREE;
			bool readable = mapped && (info.perm & MEMPERM_READ);
			if (i == 0)
				query_mapped_readable = readable;
			log_line("3DSCAP PROBE try=querymem phys=0x%08lx screen=%s mapped=%s readable=%s result=%s",
				(unsigned long)addrs[i], names[i],
				mapped ? "yes" : "no", readable ? "yes" : "no",
				R_SUCCEEDED(qr) ? "OK" : "FAIL");
		}

		// 4b: GX display transfer into our own buffer.
		log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u",
			(unsigned long)g_top_phys, (unsigned)FB_BYTES);
		memset(frame_buf, 0, FB_BYTES);
		GSPGPU_FlushDataCache(frame_buf, FB_BYTES);
		Result gr = gx_transfer_top(frame_buf);
		if (gr == (Result)0xDEAD0001) {
			log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u result=TIMEOUT code=0x%08lx",
				(unsigned long)g_top_phys, (unsigned)FB_BYTES,
				(unsigned long)(u32)gr);
			log_line("3DSCAP FB read method=gx-transfer result=FAIL checksum=0x0000000000000000 nonzero_bytes=0");
		} else if (R_FAILED(gr)) {
			log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u result=FAIL code=0x%08lx",
				(unsigned long)g_top_phys, (unsigned)FB_BYTES,
				(unsigned long)(u32)gr);
			log_line("3DSCAP FB read method=gx-transfer result=FAIL checksum=0x0000000000000000 nonzero_bytes=0");
		} else {
			u64 nz = 0;
			u64 cs = checksum64(frame_buf, FB_BYTES, &nz);
			g_gx_ok = true;
			g_gx_checksum = cs;
			g_gx_nonzero = nz;
			log_line("3DSCAP PROBE try=gx-transfer src=0x%08lx bytes=%u result=OK code=0x00000000",
				(unsigned long)g_top_phys, (unsigned)FB_BYTES);
			log_line("3DSCAP FB read method=gx-transfer result=OK checksum=0x%016llx nonzero_bytes=%llu",
				(unsigned long long)cs, (unsigned long long)nz);

			// 4c: liveness -- wait ~500 ms, transfer again into
			// the SAME buffer (checksum of transfer 1 is already
			// recorded; a second resident buffer would break the
			// plan's 256 KiB footprint cap -- see PROBE-IMPL.md).
			svcSleepThread(500000000ULL);
			memset(frame_buf, 0, FB_BYTES);
			GSPGPU_FlushDataCache(frame_buf, FB_BYTES);
			Result gr2 = gx_transfer_top(frame_buf);
			if (R_SUCCEEDED(gr2)) {
				u64 nz2 = 0;
				u64 cs2 = checksum64(frame_buf, FB_BYTES, &nz2);
				if (cs2 != cs && nz > 0 && nz2 > 0)
					g_liveness = 1;	// CHANGED
				else if (cs2 == cs)
					g_liveness = 2;	// UNCHANGED
				else
					g_liveness = 0;	// UNPROVEN (one side empty)
				log_line("3DSCAP PROBE liveness result=%s checksum1=0x%016llx checksum2=0x%016llx",
					g_liveness == 1 ? "CHANGED" :
					g_liveness == 2 ? "UNCHANGED" : "UNPROVEN",
					(unsigned long long)cs,
					(unsigned long long)cs2);
			} else {
				log_line("3DSCAP PROBE liveness result=UNPROVEN checksum1=0x%016llx checksum2=0x0000000000000000",
					(unsigned long long)cs);
			}
		}

		// 4d: direct read, ONLY if 4a said mapped + readable.
		if (query_mapped_readable) {
			// svcQueryMemory said this range is mapped readable in
			// OUR address space; the physical address is the VA to
			// read in that case. 64 bytes only, per plan.
			u8 first64[64];
			memcpy(first64, (const void *)g_top_phys, sizeof(first64));
			u64 nz = 0;
			u64 cs = checksum64(first64, sizeof(first64), &nz);
			g_direct_ok = true;
			g_direct_checksum = cs;
			const char *cmp = "na";
			if (g_gx_ok) {
				u64 gcs = checksum64(frame_buf, 64, NULL);
				// frame_buf currently holds transfer #2; the
				// comparison is indicative only (documented).
				cmp = (gcs == cs) ? "yes" : "no";
			}
			log_line("3DSCAP PROBE try=direct-read result=OK checksum=0x%016llx match_gx64=%s",
				(unsigned long long)cs, cmp);
		} else {
			log_line("3DSCAP PROBE try=direct-read result=SKIPPED reason=querymem-negative checksum=0x0000000000000000");
		}
	} else {
		log_line("3DSCAP FB read method=none result=FAIL checksum=0x0000000000000000 nonzero_bytes=0");
		log_line("3DSCAP PROBE try=direct-read result=SKIPPED reason=no-valid-address checksum=0x0000000000000000");
	}

	// ---------------- Step 5: memory-pool measurement ----------------
	bool pool_floor_ok = false;
	{
		void *held[24];
		int nheld = 0;
		u32 total = 0;
		for (int i = 0; i < 24; i++) {	// 24 x 64 KiB = 1.5 MiB ceiling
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
		// O6 floor test: probe buffers (held throughout) plus the
		// measured pool must reach the plan's 256 KiB footprint cap.
		pool_floor_ok = mem_floor_ok &&
			((FB_BYTES + SLICE_BYTES + total) >= PROBE_CAP_BYTES);
	}

	// ---------------- Step 6: soc timing (measurement only) ----------------
	// No socInit, no socket, no listener, no traffic: session-grant
	// polling only. socInit's context buffer alone (0x100000 in
	// homebrew practice) would break the probe's 256 KiB cap, so
	// interface-up is reported as pending -- see PROBE-IMPL.md.
	if (g_soc_ms < 0) {
		for (int i = 0; i < 30 && g_soc_ms < 0; i++) {
			svcSleepThread(500000000ULL);	// 500 ms between polls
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

	// ---------------- Step 8 (verdict; Step 7 runs after, for life) ----
	const char *fb_access = g_gx_ok ? "gx-transfer" :
		g_direct_ok ? "direct" : "none";
	bool mem_ok = pool_floor_ok;
	int outcome;
	if (!g_gsp_ok)
		outcome = 1;					// O1: grant layer closed
	else if (!g_addr_ok)
		outcome = 2;					// O2: addresses unobtainable
	else if (g_gx_ok && g_liveness == 1)
		outcome = 3;					// O3: retired, positively
	else if (!g_gx_ok && g_direct_ok)
		outcome = 4;					// O4: retired via direct read
	else if (g_gx_ok)
		outcome = 3;	// GX works; liveness UNPROVEN is not a failure
					// (plan 4c) -- O3 branch minus the CHANGED
					// evidence, named in the reason token below.
	else
		outcome = 5;					// O5: no read path works

	const char *selftest;
	char reason[32];
	if (!mem_ok) {
		selftest = "INERT";
		snprintf(reason, sizeof(reason), "O6-mempool-floor");
	} else if (!strcmp(fb_access, "none")) {
		selftest = "INERT";
		snprintf(reason, sizeof(reason), "O%d", outcome);
	} else if (g_soc_ms < 0) {
		selftest = "DEGRADED";
		snprintf(reason, sizeof(reason), "O7-soc-never-granted");
	} else if (g_gx_ok && g_liveness != 1) {
		selftest = "DEGRADED";
		snprintf(reason, sizeof(reason), "O3-liveness-unproven");
	} else {
		selftest = "PASS";
		snprintf(reason, sizeof(reason), "O%d", outcome);
	}
	log_line("3DSCAP PROBE logloss records=%lu bytes=%lu",
		(unsigned long)g_log_lost_records,
		(unsigned long)g_log_lost_bytes);
	log_line("3DSCAP PROBE VERDICT fb_access=%s mem_ok=%s soc_ms=%lld outcome=O%d",
		fb_access, mem_ok ? "yes" : "no", (long long)g_soc_ms, outcome);
	log_line("3DSCAP SELFTEST result=%s reason=%s", selftest, reason);

	if (g_gsp_ok)
		GSPGPU_ReleaseRight();

	// ---------------- Step 7: re-validation for the life of the boot --
	// Every 10 s: register re-read only (cheap, no transfers), logged
	// ONLY on change. On a change, one transfer is re-run so the log
	// also carries post-transition liveness evidence (plan 4c note).
	// The srv exit notification (0x100) ends the loop; otherwise the
	// probe parks here inert -- no timers, no sockets, no retries of
	// any failed attempt above.
	u32 last_top = g_top_phys, last_bot = g_bottom_phys;
	for (;;) {
		bool exit_req = false;
		for (int s = 0; s < 10; s++) {
			svcSleepThread(1000000000ULL);	// 1 s
			u32 notId = 0;
			if (R_SUCCEEDED(srvReceiveNotification(&notId)) &&
					notId == 0x100) {
				exit_req = true;
				break;
			}
		}
		if (exit_req)
			break;
		if (!g_gsp_ok || !g_addr_ok)
			continue;
		u32 t2 = 0, tr2 = 0, b2 = 0;
		Result r = read_fb_regs(&t2, &tr2, &b2, NULL, NULL);
		if (R_FAILED(r))
			continue;
		bool changed = (t2 != last_top) || (b2 != last_bot);
		if (!changed)
			continue;	// plan Step 7: log only on change
		{
			log_line("3DSCAP PROBE fb-recheck t=%lu top phys=0x%08lx changed=yes",
				(unsigned long)now_ms(), (unsigned long)t2);
			last_top = t2;
			last_bot = b2;
			g_top_phys = t2;
			g_bottom_phys = b2;
			if (frame_buf) {
				memset(frame_buf, 0, FB_BYTES);
				GSPGPU_FlushDataCache(frame_buf, FB_BYTES);
				Result gr = gx_transfer_top(frame_buf);
				if (R_SUCCEEDED(gr)) {
					u64 nz = 0;
					u64 cs = checksum64(frame_buf, FB_BYTES, &nz);
					log_line("3DSCAP PROBE liveness result=%s checksum1=0x%016llx checksum2=0x%016llx source=recheck",
						(g_gx_ok && cs != g_gx_checksum && nz > 0) ?
							"CHANGED" : "UNPROVEN",
						(unsigned long long)g_gx_checksum,
						(unsigned long long)cs);
				}
			}
		}
	}

	// Exit path (only reached on the srv 0x100 notification).
	if (g_logfile_open) FSFILE_Close(g_logfile);
	if (g_sdmc_open) FSUSER_CloseArchive(g_sdmc);
	if (g_fs_ok) fsExit();
	if (g_gsp_ok) gspExit();
	srvExit();
	return 0;
}
