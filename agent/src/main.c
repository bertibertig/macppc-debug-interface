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

Prefs gPrefs = {2121, 2122, 2129, "", 30, 1984, "", "", ""};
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
            else if (!strcmp(line, "launchappl_port")) gPrefs.launchapplPort = atoi(v);
            else if (!strcmp(line, "project_dir")) snprintf(gPrefs.projectDir, sizeof gPrefs.projectDir, "%s", v);
            else if (!strcmp(line, "project_app")) snprintf(gPrefs.projectApp, sizeof gPrefs.projectApp, "%s", v);
            else if (!strcmp(line, "project_name")) snprintf(gPrefs.projectName, sizeof gPrefs.projectName, "%s", v);
        }
        line = strtok(NULL, "\r\n");
    }
    if (gPrefs.pasvHigh < gPrefs.pasvLow) gPrefs.pasvHigh = gPrefs.pasvLow;
}

/* Writes all settings back (also used by SITE PROJECT). */
void SavePrefs(void)
{
    FSSpec spec;
    short ref;
    char text[1400];
    snprintf(text, sizeof text,
             "# MacDbgAgent Prefs - one key=value per line\r"
             "port=%u\r"
             "pasv_low=%u\r"
             "pasv_high=%u\r"
             "# empty password: no login check (trusted LAN only!)\r"
             "password=%s\r"
             "idle_sleep=%ld\r"
             "# LaunchAPPL-compatible listener (Retro68 LaunchAPPL -e tcp), 0 = off\r"
             "launchappl_port=%u\r"
             "# selected project (set by macdbg project_select / SITE PROJECT)\r"
             "project_name=%s\r"
             "project_dir=%s\r"
             "project_app=%s\r",
             gPrefs.port, gPrefs.pasvLow, gPrefs.pasvHigh, gPrefs.password, gPrefs.idleSleep,
             gPrefs.launchapplPort, gPrefs.projectName, gPrefs.projectDir, gPrefs.projectApp);
    OSErr err = FSMakeFSSpec(gAppVRef, gAppDirID, "\pMacDbgAgent Prefs", &spec);
    if (err == fnfErr) err = FSpCreate(&spec, 'ttxt', 'TEXT', smSystemScript);
    if (err && err != fnfErr) return;
    if (FSpOpenDF(&spec, fsRdWrPerm, &ref) != noErr) return;
    long count = strlen(text);
    SetEOF(ref, 0);
    FSWrite(ref, &count, text);
    FSClose(ref);
}

static void LoadPrefs(void)
{
    FSSpec spec;
    short ref;
    OSErr err = FSMakeFSSpec(gAppVRef, gAppDirID, "\pMacDbgAgent Prefs", &spec);
    if (err == fnfErr) {
        SavePrefs();
        LogLine("wrote default prefs");
        return;
    }
    if (err || FSpOpenDF(&spec, fsRdPerm, &ref)) return;
    char text[2048];
    long count = sizeof text - 1;
    FSRead(ref, &count, text);
    FSClose(ref);
    text[count] = 0;
    int complete = strstr(text, "launchappl_port=") != NULL;
    ParsePrefs(text);
    /* prefs from 0.1 lack the new keys: write them so they can be edited */
    if (!complete) SavePrefs();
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
    snprintf(line, sizeof line, "MacDbgAgent %s (%s)  %lu.%lu.%lu.%lu:%u  sessions %d%s%s", AGENT_VERSION, AGENT_BUILD,
             (ip >> 24) & 255, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255, gPrefs.port, NetSessionCount(),
             gTransferring ? "  [transfer]" : "", TickCount() < gQuietUntil ? "  [quiet]" : "");
    CToP(line, p);
    MoveTo(6, 14);
    TextFace(bold);
    DrawString(p);
    TextFace(normal);
    snprintf(line, sizeof line, "Project: %s  %s  LaunchAPPL: %s",
             gPrefs.projectName[0] ? gPrefs.projectName : "-",
             gPrefs.projectDir[0] ? gPrefs.projectDir : "(agent folder)", LaunchStatus());
    CToP(line, p);
    MoveTo(6, 27);
    DrawString(p);
    int rows = (gWindow->portRect.bottom - 37) / 11;
    int first = LogCount() - rows;
    if (first < 0) first = 0;
    for (int i = first, y = 43; i < LogCount(); i++, y += 11) {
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
    if (gTransferring || SiteBusy() || LaunchBusy() == 1) return 0;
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
        LaunchIdle();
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
    LaunchShutdown();
    NetShutdown();
    return 0;
}
