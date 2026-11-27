/* MacDbgAgent main: toolbox setup, prefs, status window, event loop. */
#include "agent.h"
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <AppleEvents.h>
#include <Devices.h>
#include <Dialogs.h>
#include <Events.h>
#include <Fonts.h>
#include <Menus.h>
#include <Quickdraw.h>
#include <TextEdit.h>
#include <ToolUtils.h>
#include <Windows.h>
#include <Script.h>

Prefs gPrefs = {2121, 2122, 2129, "", 30};
int gQuit;
unsigned long gQuietUntil;
short gAppVRef;
long gAppDirID;

static WindowPtr gWindow;
static int gDirty = 1;
static unsigned long gLastDraw;

enum { kAppleMenu = 128, kFileMenu = 129 };

void UIInvalidate(void) { gDirty = 1; }

/* ------------------------------------------------------------------ prefs */

static void ParsePrefs(char *text)
{
    char *line = strtok(text, "\r\n");
    while (line) {
        char *eq = strchr(line, '=');
        if (eq && line[0] != '#') {
            *eq = 0;
            const char *v = eq + 1;
            if (!strcmp(line, "port")) gPrefs.port = atoi(v);
            else if (!strcmp(line, "pasv_low")) gPrefs.pasvLow = atoi(v);
            else if (!strcmp(line, "pasv_high")) gPrefs.pasvHigh = atoi(v);
            else if (!strcmp(line, "password")) snprintf(gPrefs.password, sizeof gPrefs.password, "%s", v);
            else if (!strcmp(line, "idle_sleep")) gPrefs.idleSleep = atol(v);
        }
        line = strtok(NULL, "\r\n");
    }
    if (gPrefs.pasvHigh < gPrefs.pasvLow) gPrefs.pasvHigh = gPrefs.pasvLow;
}

static void LoadPrefs(void)
{
    FSSpec spec;
    short ref;
    static const char defaults[] =
        "# MacDbgAgent Prefs - one key=value per line\r"
        "port=2121\r"
        "pasv_low=2122\r"
        "pasv_high=2129\r"
        "# empty password: no login check (trusted LAN only!)\r"
        "password=\r"
        "idle_sleep=30\r";
    OSErr err = FSMakeFSSpec(gAppVRef, gAppDirID, "\pMacDbgAgent Prefs", &spec);
    if (err == fnfErr) {
        if (FSpCreate(&spec, 'ttxt', 'TEXT', smSystemScript) == noErr && FSpOpenDF(&spec, fsRdWrPerm, &ref) == noErr) {
            long count = sizeof defaults - 1;
            FSWrite(ref, &count, defaults);
            FSClose(ref);
        }
        LogLine("wrote default prefs");
        return;
    }
    if (err || FSpOpenDF(&spec, fsRdPerm, &ref)) return;
    char text[2048];
    long count = sizeof text - 1;
    FSRead(ref, &count, text);
    FSClose(ref);
    text[count] = 0;
    ParsePrefs(text);
}

/* ------------------------------------------------------------- window/UI */

static void Draw(void)
{
    char line[160];
    Str255 p;
    GrafPtr old;
    GetPort(&old);
    SetPort(gWindow);
    EraseRect(&gWindow->portRect);
    TextFont(kFontIDMonaco);
    TextSize(9);
    unsigned long ip = NetLocalIP();
    snprintf(line, sizeof line, "MacDbgAgent %s  %lu.%lu.%lu.%lu:%u  sessions %d%s%s", AGENT_VERSION,
             (ip >> 24) & 255, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255, gPrefs.port, NetSessionCount(),
             gTransferring ? "  [transfer]" : "", TickCount() < gQuietUntil ? "  [quiet]" : "");
    CToP(line, p);
    MoveTo(6, 14);
    TextFace(bold);
    DrawString(p);
    TextFace(normal);
    int rows = (gWindow->portRect.bottom - 24) / 11;
    int first = LogCount() - rows;
    if (first < 0) first = 0;
    for (int i = first, y = 30; i < LogCount(); i++, y += 11) {
        CToP(LogGet(i), p);
        MoveTo(6, y);
        DrawString(p);
    }
    SetPort(old);
    gDirty = 0;
    gLastDraw = TickCount();
}

static void SetupMenus(void)
{
    MenuHandle apple = NewMenu(kAppleMenu, "\p\024");
    AppendMenu(apple, "\pAbout MacDbgAgent\311;(-");
    AppendResMenu(apple, 'DRVR');
    InsertMenu(apple, 0);
    MenuHandle file = NewMenu(kFileMenu, "\pFile");
    AppendMenu(file, "\pQuit/Q");
    InsertMenu(file, 0);
    DrawMenuBar();
}

static void DoMenu(long choice)
{
    short menu = choice >> 16, item = choice & 0xFFFF;
    if (menu == kAppleMenu) {
        if (item == 1) {
            LogLine("MacDbgAgent %s - FTP + debug agent for macdbg", AGENT_VERSION);
            LogLine("github.com/bertibertig/macppc-debug-interface");
        } else {
            Str255 name;
            GetMenuItemText(GetMenuHandle(kAppleMenu), item, name);
            OpenDeskAcc(name);
        }
    } else if (menu == kFileMenu && item == 1) {
        gQuit = 1;
    }
    HiliteMenu(0);
}

static pascal OSErr QuitHandler(const AppleEvent *e, AppleEvent *r, long refcon)
{
    gQuit = 1;
    return noErr;
}

static pascal OSErr NoopHandler(const AppleEvent *e, AppleEvent *r, long refcon) { return noErr; }

static void HandleEvent(EventRecord *ev)
{
    WindowPtr w;
    switch (ev->what) {
    case mouseDown:
        switch (FindWindow(ev->where, &w)) {
        case inMenuBar: DoMenu(MenuSelect(ev->where)); break;
        case inSysWindow: SystemClick(ev, w); break;
        case inDrag: {
            Rect bounds = qd.screenBits.bounds;
            DragWindow(w, ev->where, &bounds);
            break;
        }
        case inContent: if (w != FrontWindow()) SelectWindow(w); break;
        }
        break;
    case keyDown:
        if (ev->modifiers & cmdKey) DoMenu(MenuKey(ev->message & charCodeMask));
        break;
    case updateEvt:
        w = (WindowPtr)ev->message;
        BeginUpdate(w);
        if (w == gWindow) Draw();
        EndUpdate(w);
        break;
    case kHighLevelEvent:
        AEProcessAppleEvent(ev);
        break;
    }
}

static long SleepTicks(void)
{
    if (gTransferring || SiteBusy()) return 0;
    if (TickCount() < gQuietUntil) return 120;
    if (NetSessionCount()) return 3;
    return gPrefs.idleSleep > 0 ? gPrefs.idleSleep : 30;
}

int main(void)
{
    InitGraf(&qd.thePort);
    InitFonts();
    InitWindows();
    InitMenus();
    TEInit();
    InitDialogs(NULL);
    InitCursor();
    MaxApplZone();
    for (int i = 0; i < 8; i++) MoreMasters();

    AEInstallEventHandler(kCoreEventClass, kAEQuitApplication, NewAEEventHandlerUPP(QuitHandler), 0, false);
    AEInstallEventHandler(kCoreEventClass, kAEOpenApplication, NewAEEventHandlerUPP(NoopHandler), 0, false);
    AEInstallEventHandler(kCoreEventClass, kAEOpenDocuments, NewAEEventHandlerUPP(NoopHandler), 0, false);
    AEInstallEventHandler(kCoreEventClass, kAEPrintDocuments, NewAEEventHandlerUPP(NoopHandler), 0, false);

    {
        ProcessSerialNumber self = {0, kCurrentProcess};
        ProcessInfoRec info;
        FSSpec spec;
        memset(&info, 0, sizeof info);
        info.processInfoLength = sizeof info;
        info.processAppSpec = &spec;
        if (GetProcessInformation(&self, &info) == noErr) {
            gAppVRef = spec.vRefNum;
            gAppDirID = spec.parID;
        }
    }

    SetupMenus();
    Rect r;
    SetRect(&r, 40, 60, 520, 300);
    gWindow = NewCWindow(NULL, &r, "\pMacDbgAgent", true, noGrowDocProc, (WindowPtr)-1, false, 0);

    LoadPrefs();
    LogLine("MacDbgAgent %s starting", AGENT_VERSION);
    if (NetInit() != noErr) LogLine("network unavailable: check TCP/IP control panel, then restart the agent");

    while (!gQuit) {
        EventRecord ev;
        if (WaitNextEvent(everyEvent, &ev, SleepTicks(), NULL)) HandleEvent(&ev);
        NetIdle();
        SiteIdle();
        if (gDirty && TickCount() - gLastDraw > 20) {
            GrafPtr old;
            GetPort(&old);
            SetPort(gWindow);
            InvalRect(&gWindow->portRect);
            SetPort(old);
            gDirty = 0;
            gLastDraw = TickCount();
        }
    }
    SiteShutdown();
    NetShutdown();
    return 0;
}
