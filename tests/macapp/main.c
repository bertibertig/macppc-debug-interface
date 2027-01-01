/* MacDbgTest: target app for macdbg's end-to-end tests.
   - writes MacDbgTest.log and "out" beside itself (LaunchAPPL / log tests)
   - with the agent: logs every key and click, checkpoints, variables
     `counter` and `label`, commands "add N", "fib N", "hang" (busy loop), "crash" (exit without
     clean shutdown), "show W H [depth [1]]" (a game in miniature: moving picture,
     with 1 every pixel changes every time, with 2 it is not handed over, so
     that the agent has to read the screen; "rate" tells and restarts pictures,
     time and the longest picture,
     and a 440 Hz tone, each handed to the recorder; `shown` counts the
     pictures; "show 0 0" ends it), "quit"; profiling via -finstrument-functions
   - quits after `seconds` (default 4, command "stay" keeps it running)
   - autotest stand-in (macdbg project_autotest): options.cfg `autotest=<file>`
     -> MDBTAUTOTEST.log with result=pass (result=fail if the script says
     "fail") and shot1.bmp; "linger" in the script keeps the app running */
#include <Events.h>
#include <Files.h>
#include <Processes.h>
#include <Quickdraw.h>
#include <QDOffscreen.h>
#include <Timer.h>
#include <Windows.h>
#include <Fonts.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "macdbg.h"

static long counter;
static char label[32] = "hello";
static long seconds = 4;
static int stay;

static void Write(const char *name, const char *mode, const char *text)
{
    FILE *f = fopen(name, mode);
    if (f) { fputs(text, f); fclose(f); }
}

static long fib(long n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }

static void busy_work(void)
{
    static volatile long sum;
    for (long i = 0; i < 20000; i++) sum += i;
}

/* ---- "show": what a port does per picture ---- */
#define RATE 22050
static long shown;
static GWorldPtr gShow;
static WindowPtr gShowWin;
static short gShowW, gShowH, gShowDepth, gShowBusy;
static unsigned long long gToneAt, gRateAt, gLastAt, gLongest;
static long gRateFrom;

static unsigned long long Now(void)
{
    UnsignedWide u;
    Microseconds(&u);
    return ((unsigned long long)u.hi << 32) | u.lo;
}

static void Show(int w, int h, int depth)
{
    Rect r;
    if (gShow) { DisposeGWorld(gShow); gShow = NULL; }
    if (gShowWin) { DisposeWindow(gShowWin); gShowWin = NULL; }
    if (w < 64 || h < 64) return;
    SetRect(&r, 0, 0, w, h);
    if (NewGWorld(&gShow, depth, &r, NULL, NULL, useTempMem)) { gShow = NULL; return; }
    LockPixels(GetGWorldPixMap(gShow));
    OffsetRect(&r, 20, 50);
    gShowWin = NewCWindow(NULL, &r, "\pShow", true, plainDBox, (WindowPtr)-1, false, 0);
    gShowW = w; gShowH = h; gShowDepth = depth;
    gToneAt = Now();
    shown = gRateFrom = 0;
    gRateAt = gToneAt;
    gLastAt = gLongest = 0;
}

static void ShowFrame(void)
{
    PixMapHandle pm = GetGWorldPixMap(gShow);
    char *base = GetPixBaseAddr(pm);
    long row = (**pm).rowBytes & 0x3FFF;
    int bar = (shown * 4) % (gShowW - 32);
    for (int y = 0; y < gShowH; y++) { /* red, green, blue stripes; a white bar moves over them */
        unsigned short *p = (unsigned short *)(base + y * row);
        unsigned long *q = (unsigned long *)p;
        if (gShowDepth == 32) {
            for (int x = 0; x < gShowW; x++)
                q[x] = x >= bar && x < bar + 32 ? 0xFFFFFF : x * 3 < gShowW ? 0xFF0000 : x * 3 < gShowW * 2 ? 0xFF00 : 0xFF;
            continue;
        }
        if (gShowBusy == 1) {
            for (int x = 0; x < gShowW; x++) p[x] = (x * y + shown * 33) & 0x7FFF;
            continue;
        }
        for (int x = 0; x < gShowW; x++)
            p[x] = x >= bar && x < bar + 32 ? 0x7FFF : x * 3 < gShowW ? 0x7C00 : x * 3 < gShowW * 2 ? 0x3E0 : 0x1F;
    }
    SetPort(gShowWin);
    CopyBits((BitMap *)*pm, &((GrafPtr)gShowWin)->portBits, &gShow->portRect, &gShowWin->portRect, srcCopy, NULL);
    shown++;
    {
        unsigned long long now = Now();
        if (gLastAt && now - gLastAt > gLongest) gLongest = now - gLastAt;
        gLastAt = now;
    }
    if (gShowBusy == 2) return;
    MDB_Frame(base, row, gShowW, gShowH, gShowDepth);
    for (;;) { /* what a sound callback would have delivered since */
        static short pcm[1024];
        static long phase;
        if (Now() - gToneAt < 1024 * 1000000ULL / RATE) break;
        gToneAt += 1024 * 1000000ULL / RATE;
        for (int i = 0; i < 1024; i++) pcm[i] = (phase++ * 440 / (RATE / 2)) & 1 ? 8000 : -8000;
        MDB_Audio(pcm, 1024, RATE, 1, 16);
    }
}

static int OnCommand(const char *cmd, char *reply, int size)
{
    if (!strncmp(cmd, "add ", 4)) {
        counter += atol(cmd + 4);
        snprintf(reply, size, "counter=%ld", counter);
        return 0;
    }
    if (!strncmp(cmd, "fib ", 4)) {
        long n = atol(cmd + 4);
        snprintf(reply, size, "fib(%ld)=%ld", n, fib(n));
        return 0;
    }
    if (!strcmp(cmd, "addr")) {
        snprintf(reply, size, "fib=%lx *fib=%lx MDB_Init=%lx *MDB_Init=%lx", (unsigned long)fib,
                 *(unsigned long *)fib, (unsigned long)MDB_Init, *(unsigned long *)MDB_Init);
        return 0;
    }
    if (!strncmp(cmd, "show ", 5)) {
        int w = 0, h = 0, depth = 16, busy = 0;
        sscanf(cmd + 5, "%d %d %d %d", &w, &h, &depth, &busy);
        Show(w, h, depth);
        gShowBusy = busy;
        snprintf(reply, size, gShow ? "showing %dx%d" : "not showing", w, h);
        return 0;
    }
    if (!strcmp(cmd, "rate")) {
        unsigned long long now = Now();
        snprintf(reply, size, "pictures=%ld ms=%ld longest_us=%ld", shown - gRateFrom,
                 (long)((now - gRateAt) / 1000), (long)gLongest);
        gRateFrom = shown;
        gRateAt = now;
        gLongest = 0;
        return 0;
    }
    if (!strcmp(cmd, "stay")) { stay = 1; snprintf(reply, size, "staying"); return 0; }
    if (!strcmp(cmd, "crash")) {
        MDB_Log("simulated crash");
        ExitToShell(); /* no MDB_Shutdown, no atexit */
    }
    if (!strcmp(cmd, "hang")) { /* never yields: freezes the whole (cooperative) Mac */
        MDB_Log("simulated freeze");
        for (volatile unsigned long spin = 0;; spin++) {}
    }
    return -1;
}

static void Autotest(void)
{
    char l[256], script[64] = "", text[512] = "";
    FILE *f = fopen("options.cfg", "r");
    if (!f) return;
    while (fgets(l, sizeof l, f))
        if (!strncmp(l, "autotest=", 9)) {
            strncpy(script, l + 9, sizeof script - 1);
            script[strcspn(script, "\r\n")] = 0;
        }
    fclose(f);
    if (!script[0]) return;
    f = fopen(script, "r");
    if (f) { fread(text, 1, sizeof text - 1, f); fclose(f); }
    if (strstr(text, "linger")) stay = 1;
    /* 4x2 bottom-up 24-bit BMP: lower row red, upper row blue */
    static const unsigned char bmp[54 + 24] = {
        'B', 'M', 78, 0, 0, 0, 0, 0, 0, 0, 54, 0, 0, 0, 40, 0, 0, 0, 4, 0, 0, 0, 2, 0, 0, 0,
        1, 0, 24, 0, 0, 0, 0, 0, 24, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255,
        255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0};
    f = fopen("shot1.bmp", "wb");
    if (f) { fwrite(bmp, 1, sizeof bmp, f); fclose(f); }
    snprintf(l, sizeof l, "script %s\rresult=%s shots=1\r", script,
             strstr(text, "fail") ? "fail" : "pass");
    Write("MDBTAUTOTEST.log", "w", l);
}

int main(void)
{
    char line[256];
    ProcessSerialNumber psn = {0, kCurrentProcess};
    ProcessInfoRec info;
    Str255 pname;
    FSSpec spec;
    memset(&info, 0, sizeof info);
    info.processInfoLength = sizeof info;
    info.processName = pname;
    info.processAppSpec = &spec;
    GetProcessInformation(&psn, &info);
    pname[pname[0] + 1] = 0;
    snprintf(line, sizeof line, "MacDbgTest running as '%s' (dir %ld)\r", (char *)pname + 1, (long)spec.parID);
    Write("MacDbgTest.log", "w", line);
    Write("out", "w", line);

    InitGraf(&qd.thePort);
    InitFonts();
    InitWindows();
    InitCursor();
    Rect r;
    SetRect(&r, 100, 340, 500, 440);
    WindowPtr w = NewWindow(NULL, &r, "\pMacDbgTest", true, documentProc, (WindowPtr)-1, false, 0);
    SetPort(w);

    MDB_Init(NULL);
    MDB_VAR(counter, MDB_T_I32);
    MDB_Var("label", MDB_T_STR, label, sizeof label);
    MDB_VAR(seconds, MDB_T_I32);
    MDB_VAR(shown, MDB_T_I32);
    MDB_SetCommandHandler(OnCommand);
    MDB_Checkpoint("started");
    Autotest();

    unsigned long start = TickCount();
    EventRecord ev;
    while ((stay || TickCount() - start < (unsigned long)seconds * 60) && !MDB_QuitRequested()) {
        if (WaitNextEvent(everyEvent, &ev, gShow ? 0 : 2, NULL)) {
            if (ev.what == keyDown) {
                MDB_Log("key code=%d char=%c mods=%d", (int)((ev.message >> 8) & 0xFF),
                        (char)(ev.message & 0xFF), ev.modifiers);
                if ((ev.message & 0xFF) == 'q') break;
            } else if (ev.what == mouseDown) {
                MDB_Log("click %d %d", ev.where.h, ev.where.v);
                MDB_Checkpoint("clicked");
            } else if (ev.what == updateEvt && (WindowPtr)ev.message != w) {
                BeginUpdate((WindowPtr)ev.message); /* ShowFrame draws it; unanswered it starves the others */
                EndUpdate((WindowPtr)ev.message);
            } else if (ev.what == updateEvt) {
                BeginUpdate(w);
                EraseRect(&w->portRect);
                MoveTo(10, 30);
                snprintf(line, sizeof line, "counter=%ld label=%s", counter, label);
                DrawText(line, 0, strlen(line));
                EndUpdate(w);
            }
        }
        if (gShow) ShowFrame();
        else busy_work();
        MDB_Poll();
    }
    MDB_Checkpoint("done");
    Write("MacDbgTest.log", "a", "MacDbgTest done\r");
    return 0;
}
