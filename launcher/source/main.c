/* 3dscapture-launcher -- 3DS Capture Option B launcher (.3dsx ONLY)
 *
 * Nate's Option B decision (2026-12-11): after each power-on, the user
 * opens this small launcher once in the Homebrew Launcher and taps
 * "start capture". The resident capture sysmodule -- its OWN identity,
 * program ID 0x00040130000CAA02, loaded by Luma from the SD file
 * /luma/sysmodules/00040130000CAA02.cxi -- is launched here via the
 * pm:app service and then stays resident for the whole session (HOME,
 * every title, game switches). This launcher itself does NOT stay
 * resident: START exits it cleanly back to the Homebrew Launcher/HOME.
 *
 * The same ELF also ships as an installable CIA (launcher/cia/, own
 * title ID 000400000CAA3000), so the module can be started from the
 * HOME Menu without the Homebrew Launcher. As a CIA (envIsHomebrew()
 * false) it returns to the HOME Menu by itself ~1.5 s after a
 * successful Start or Stop; as a .3dsx it stays open as before.
 *
 * Safety (DESIGN.md SS0): SD-card files only, nothing installed, zero
 * NAND writes by this app. It uses only libctru userland services:
 * pm:app (launch/terminate the module), fs/SD via stdio (read the
 * module's log as status evidence, write its own log), gfx, hid, and
 * apt (the standard applet main loop). See LAUNCHER.md.
 *
 * Controls (top screen):
 *   A     = Start capture  (PMAPP_LaunchTitle, flags 0)
 *   X     = Stop capture   (PMAPP_TerminateTitle)
 *   Y     = Refresh status (re-probe the module's capture.log)
 *   START = Exit launcher
 *
 * Status detection -- HONEST INFERENCE, not a live query:
 * pm:app offers this app no "is title X running" call we rely on, and
 * the streaming module writes NO periodic heartbeat and NO lock file
 * (verified in module-stream/source/main.c on 2026-12-11: it opens
 * sdmc:/3ds-capture/capture.log once at boot in "w" mode, writes its
 * BOOT/CONFIG/SVC/FB/NET/SELFTEST block, then flushes the log ring
 * every 500 ms -- but only lines actually produced are written. New
 * lines appear on events (ladder changes, client connect/disconnect,
 * discovery probes) and, while a client is connected, a STATS line
 * every 5 s. An idle-but-resident module may write nothing for a long
 * time.) So the status shown here is INFERENCE from, in order:
 *   1. the Result of the last LaunchTitle/TerminateTitle call, and
 *   2. presence / size / mtime of /3ds-capture/capture.log, plus the
 *      last status markers in its tail (BOOT, NET state=LISTENING,
 *      SELFTEST result=INERT/DEGRADED).
 * The screen labels it as inference. A stale log proves the module
 * booted at some point; it does not by itself prove it is alive now.
 */
#include <3ds.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>

#define CAPTURE_PROGRAM_ID 0x00040130000CAA02ULL
#define CAPTURE_LOG_PATH   "sdmc:/3ds-capture/capture.log"
#define LAUNCHER_DIR       "sdmc:/3ds/3dscapture-launcher"
#define LAUNCHER_LOG_PATH  "sdmc:/3ds/3dscapture-launcher/launcher.log"

/* TerminateTitle timeout: 2 seconds, in nanoseconds (the unit the
 * pm:app IPC takes for this command). */
#define TERMINATE_TIMEOUT_NS 2000000000LL

static FILE *ownLog = NULL;

/* Launcher's own log: one line per action + its Result code, flushed
 * immediately so a crash/hang never loses the evidence so far. No
 * timestamps: no reliable boot count is available to a .3dsx, and the
 * task spec accepts timestamp-less lines (action + result per line). */
static void llog(const char *action, Result rc) {
    if (!ownLog) return;
    fprintf(ownLog, "%s result=0x%08lX %s\n", action,
            (unsigned long)rc, R_SUCCEEDED(rc) ? "OK" : "FAILED");
    fflush(ownLog);
}
static void llog_note(const char *note) {
    if (!ownLog) return;
    fprintf(ownLog, "%s\n", note);
    fflush(ownLog);
}

/* ---------------- status probe (inference from capture.log) -------- */
typedef struct {
    int  present;          /* capture.log exists */
    long size;             /* bytes, -1 if unknown */
    long mtime;            /* st_mtime as reported by stat(), -1 if unknown */
    int  saw_boot;         /* tail contains "3DSCAP BOOT" */
    int  saw_listening;    /* tail contains "NET state=LISTENING" */
    int  saw_inert;        /* tail contains "SELFTEST result=INERT" */
    int  saw_degraded;     /* tail contains "SELFTEST result=DEGRADED" */
    int  saw_hb;           /* tail contains a "3DSCAP HB" heartbeat line */
    char last_marker[96];  /* last 3DSCAP line in the tail, truncated */
} Probe;

static void probe_capture_log(Probe *p) {
    memset(p, 0, sizeof(*p));
    p->size = -1; p->mtime = -1;

    struct stat st;
    if (stat(CAPTURE_LOG_PATH, &st) != 0) return;   /* not present */
    p->present = 1;
    p->size = (long)st.st_size;
    p->mtime = (long)st.st_mtime;

    /* Read the tail (last 4 KiB is plenty: the whole boot block is
     * well under that) and scan it for the module's own markers. The
     * module holds the file open for append-style ring flushes; a
     * plain read of a FAT file it is not actively writing this instant
     * is the best evidence available to us -- and is labelled as such. */
    FILE *f = fopen(CAPTURE_LOG_PATH, "rb");
    if (!f) return;
    static char buf[4097];
    long want = p->size > 4096 ? 4096 : p->size;
    if (want > 0 && fseek(f, p->size - want, SEEK_SET) == 0) {
        size_t got = fread(buf, 1, (size_t)want, f);
        buf[got] = 0;
        p->saw_boot      = strstr(buf, "3DSCAP BOOT") != NULL;
        p->saw_listening = strstr(buf, "NET state=LISTENING") != NULL;
        p->saw_inert     = strstr(buf, "SELFTEST result=INERT") != NULL;
        p->saw_degraded  = strstr(buf, "SELFTEST result=DEGRADED") != NULL;
        /* Round 2: the module writes a heartbeat every 250 ms, which
         * soon pushes the boot block out of this tail; a heartbeat
         * line is better evidence anyway. */
        p->saw_hb        = strstr(buf, "3DSCAP HB ") != NULL;
        /* Keep the last line that starts with the module's tag. */
        char *save = NULL;
        for (char *line = strtok_r(buf, "\n", &save); line;
             line = strtok_r(NULL, "\n", &save)) {
            if (strncmp(line, "3DSCAP", 6) == 0)
                snprintf(p->last_marker, sizeof(p->last_marker), "%s", line);
        }
    }
    fclose(f);
}

/* One-line plain-words summary of the probe, explicitly an inference. */
static const char *probe_summary(const Probe *p, char *buf, size_t n) {
    if (!p->present)
        snprintf(buf, n, "no capture.log found - no evidence the module has run");
    else if (p->saw_inert)
        snprintf(buf, n, "module log says it went INERT (see its log)");
    else if (p->saw_hb)
        snprintf(buf, n, "module heartbeat in its log (inference: resident)");
    else if (p->saw_listening)
        snprintf(buf, n, "module log says BOOT + LISTENING (inference: resident)");
    else if (p->saw_boot)
        snprintf(buf, n, "module log has a BOOT line (inference only)");
    else
        snprintf(buf, n, "capture.log exists but no BOOT marker in its tail");
    return buf;
}

/* ---------------- UI ------------------------------------------------ */
static void draw(const char *last_action,
                 Result last_rc, int have_rc, const Probe *p) {
    char summary[128];
    printf("\x1b[2J\x1b[H");
    printf("3DS Capture\n");
    printf("========================================\n");
    printf("Resident module: 00040130000CAA02\n");
    printf("File: /luma/sysmodules/00040130000CAA02.cxi\n\n");

    printf("Status (inference from the module's log):\n");
    printf("  %s\n", probe_summary(p, summary, sizeof(summary)));
    if (p->present) {
        printf("  capture.log: %ld bytes", p->size);
        if (p->mtime >= 0) {
            time_t t = (time_t)p->mtime;
            struct tm *tmv = localtime(&t);
            if (tmv) printf(", modified %04d-%02d-%02d %02d:%02d:%02d",
                            tmv->tm_year + 1900, tmv->tm_mon + 1, tmv->tm_mday,
                            tmv->tm_hour, tmv->tm_min, tmv->tm_sec);
        }
        printf("\n");
        if (p->last_marker[0])
            printf("  last module line: %.37s\n", p->last_marker);
    }
    printf("\n");

    printf("Last action:\n");
    printf("  %s\n", last_action);
    if (have_rc)
        printf("  Result code: 0x%08lX (%s)\n", (unsigned long)last_rc,
               R_SUCCEEDED(last_rc) ? "success" : "failure");
    printf("\n");

    printf("Controls:\n");
    printf("  A     Start capture\n");
    printf("  X     Stop capture\n");
    printf("  Y     Refresh status\n");
    printf("  START Exit launcher\n");
    if (!envIsHomebrew())
        printf("  (CIA: returns to HOME after Start/Stop)\n");
}

int main(void) {
    gfxInitDefault();
    consoleInit(GFX_TOP, NULL);   /* UI lives on the top screen only */

    /* Own log first, so even a pm:app failure is on record. Creating
     * our own folder/file on SD is the only write this app makes,
     * besides the pm:app calls the user explicitly triggers. */
    mkdir("sdmc:/3ds", 0777);
    mkdir(LAUNCHER_DIR, 0777);
    ownLog = fopen(LAUNCHER_LOG_PATH, "a");
    llog_note("LAUNCHER BOOT 3dscapture-launcher (append)");

    Result pm_rc = pmAppInit();
    llog("PMAPP_INIT", pm_rc);

    Probe probe;
    probe_capture_log(&probe);

    char last_action[128];
    Result last_rc = pm_rc;
    int have_rc = 1;
    if (R_SUCCEEDED(pm_rc))
        snprintf(last_action, sizeof(last_action),
                 "ready - pm:app connected; nothing launched yet by this launcher");
    else
        snprintf(last_action, sizeof(last_action),
                 "pm:app init FAILED - Start/Stop will not work (see Result)");

    int dirty = 1;
    int exit_by_start = 0;
    const int is_cia = !envIsHomebrew();
    int auto_exit = 0;      /* CIA: leave after a successful Start/Stop */
    llog_note(is_cia ? "LAUNCHER MODE cia (auto-return to HOME after start/stop)"
                     : "LAUNCHER MODE 3dsx");
    while (aptMainLoop()) {
        hidScanInput();
        u32 down = hidKeysDown();

        if (down & KEY_START) { exit_by_start = 1; break; }

        if (down & KEY_A) {
            if (R_FAILED(pm_rc)) {
                snprintf(last_action, sizeof(last_action),
                         "Start pressed, but pm:app is not connected");
                last_rc = pm_rc; have_rc = 1;
                llog("START_SKIPPED_PM_NOT_CONNECTED", pm_rc);
            } else {
                FS_ProgramInfo info;
                memset(&info, 0, sizeof(info));
                info.programId = CAPTURE_PROGRAM_ID;
                info.mediaType = MEDIATYPE_NAND;
                /* launchFlags = 0, per spec. PM returns success if the
                 * module is already running, so a second A press is a
                 * harmless no-op -- the wording below says exactly
                 * that instead of claiming a fresh start. */
                Result rc = PMAPP_LaunchTitle(&info, 0);
                last_rc = rc; have_rc = 1;
                if (R_SUCCEEDED(rc))
                    snprintf(last_action, sizeof(last_action),
                             "capture started (capture was already running or started - PM success covers both)");
                else
                    snprintf(last_action, sizeof(last_action),
                             "Start capture FAILED - see Result code");
                llog("START PMAPP_LaunchTitle", rc);
                if (is_cia && R_SUCCEEDED(rc)) auto_exit = 1;
                /* Give the module a moment to boot and write its log,
                 * then re-probe so the status reflects the attempt. */
                svcSleepThread(1000000000ULL);   /* 1 s */
                probe_capture_log(&probe);
            }
            dirty = 1;
        }

        if (down & KEY_X) {
            if (R_FAILED(pm_rc)) {
                snprintf(last_action, sizeof(last_action),
                         "Stop pressed, but pm:app is not connected");
                last_rc = pm_rc; have_rc = 1;
                llog("STOP_SKIPPED_PM_NOT_CONNECTED", pm_rc);
            } else {
                Result rc = PMAPP_TerminateTitle(CAPTURE_PROGRAM_ID,
                                                 TERMINATE_TIMEOUT_NS);
                last_rc = rc; have_rc = 1;
                if (R_SUCCEEDED(rc))
                    snprintf(last_action, sizeof(last_action), "stop sent");
                else
                    snprintf(last_action, sizeof(last_action),
                             "Stop FAILED - see Result code (module may not be running)");
                llog("STOP PMAPP_TerminateTitle", rc);
                if (is_cia && R_SUCCEEDED(rc)) auto_exit = 1;
                svcSleepThread(300000000ULL);    /* 0.3 s */
                probe_capture_log(&probe);
            }
            dirty = 1;
        }

        if (down & KEY_Y) {
            probe_capture_log(&probe);
            snprintf(last_action, sizeof(last_action), "status refreshed");
            have_rc = 0;
            llog_note("REFRESH status re-probed");
            dirty = 1;
        }

        if (dirty) {
            draw(last_action, last_rc, have_rc, &probe);
            dirty = 0;
        }
        if (auto_exit) {
            printf("\nDone - going back to the HOME Menu...\n");
            gfxFlushBuffers();
            gfxSwapBuffers();
            gspWaitForVBlank();
            svcSleepThread(1500000000ULL);   /* 1.5 s to read it */
            break;
        }
        gfxFlushBuffers();
        gfxSwapBuffers();
        gspWaitForVBlank();
    }

    /* aptMainLoop() returning false (HOME -> close, power off) also
     * lands here, so name the exit honestly. */
    llog_note(exit_by_start ? "LAUNCHER EXIT via START (clean)"
              : auto_exit ? "LAUNCHER EXIT cia auto-return to HOME (clean)"
                          : "LAUNCHER EXIT via system close (clean)");
    if (ownLog) fclose(ownLog);
    if (R_SUCCEEDED(pm_rc)) pmAppExit();
    gfxExit();
    return 0;
}
