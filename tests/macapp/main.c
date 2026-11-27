/* MacDbgTest: target app for macdbg's end-to-end tests.
   - writes MacDbgTest.log and "out" beside itself (LaunchAPPL / log tests)
   - with the agent: logs every key and click, checkpoints, variables
     `counter` and `label`, commands "add N", "fib N", "hang" (busy loop), "crash" (exit without
     clean shutdown), "quit"; profiling via -finstrument-functions
   - quits after `seconds` (default 4, command "stay" keeps it running) */
#include <Events.h>
#include <Files.h>
#include <Processes.h>
#include <Quickdraw.h>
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
    MDB_SetCommandHandler(OnCommand);
    MDB_Checkpoint("started");

    unsigned long start = TickCount();
    EventRecord ev;
    while ((stay || TickCount() - start < (unsigned long)seconds * 60) && !MDB_QuitRequested()) {
        if (WaitNextEvent(everyEvent, &ev, 2, NULL)) {
            if (ev.what == keyDown) {
                MDB_Log("key code=%d char=%c mods=%d", (int)((ev.message >> 8) & 0xFF),
                        (char)(ev.message & 0xFF), ev.modifiers);
                if ((ev.message & 0xFF) == 'q') break;
            } else if (ev.what == mouseDown) {
                MDB_Log("click %d %d", ev.where.h, ev.where.v);
                MDB_Checkpoint("clicked");
            } else if (ev.what == updateEvt) {
                BeginUpdate(w);
                EraseRect(&w->portRect);
                MoveTo(10, 30);
                snprintf(line, sizeof line, "counter=%ld label=%s", counter, label);
                DrawText(line, 0, strlen(line));
                EndUpdate(w);
            }
        }
        busy_work();
        MDB_Poll();
    }
    MDB_Checkpoint("done");
    Write("MacDbgTest.log", "a", "MacDbgTest done\r");
    return 0;
}
