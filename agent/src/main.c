/* MacDbgAgent main: toolbox setup, prefs, status window, event loop. */
#include "agent.h"
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <AppleEvents.h>
#include <Devices.h>
#include <Dialogs.h>
#include <Events.h>
#include <Folders.h>
#include <Fonts.h>
#include <Menus.h>
#include <Quickdraw.h>
#include <TextEdit.h>
#include <ToolUtils.h>
#include <Windows.h>
#include <Script.h>
#include <CodeFragments.h>
#include <Power.h>
#include <Gestalt.h>
#include <MacMemory.h>

Prefs gPrefs = {.port = 2121, .pasvLow = 2122, .pasvHigh = 2129, .idleSleep = 30, .launchapplPort = 1984,
                .autostartDelay = 10, .keepAwake = 1, .stopIndexing = 1};
int gQuit;
int gQuitAlone;
short gDataVRef;
long gDataDirID;
unsigned long gQuietUntil;
short gAppVRef;
long gAppDirID;

static WindowPtr gWindow;
static int gDirty = 1;
static unsigned long gLastDraw;

enum { kAppleMenu = 128, kFileMenu = 129 };
enum { kItemUse = 1, kItemCancel = 2, kItemQuit = 4 }; /* File menu */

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
            else if (!strcmp(line, "launchappl_takeover")) gPrefs.launchapplTakeover = atoi(v);
            else if (!strcmp(line, "autostart")) gPrefs.autostart = atoi(v);
            else if (!strcmp(line, "autostart_delay")) gPrefs.autostartDelay = atol(v);
            else if (!strcmp(line, "keep_awake")) gPrefs.keepAwake = atoi(v);
            else if (!strcmp(line, "stop_indexing")) gPrefs.stopIndexing = atoi(v) != 0;
            else if (!strcmp(line, "in_use")) gPrefs.inUse = atoi(v) != 0;
            else if (!strcmp(line, "access_id")) snprintf(gPrefs.accessId, sizeof gPrefs.accessId, "%s", v);
            else if (!strcmp(line, "autostart_path")) snprintf(gPrefs.autostartPath, sizeof gPrefs.autostartPath, "%s", v);
            else if (!strcmp(line, "project_dir")) snprintf(gPrefs.projectDir, sizeof gPrefs.projectDir, "%s", v);
            else if (!strcmp(line, "project_app")) snprintf(gPrefs.projectApp, sizeof gPrefs.projectApp, "%s", v);
            else if (!strcmp(line, "project_name")) snprintf(gPrefs.projectName, sizeof gPrefs.projectName, "%s", v);
        }
        line = strtok(NULL, "\r\n");
    }
    if (gPrefs.pasvHigh < gPrefs.pasvLow) gPrefs.pasvHigh = gPrefs.pasvLow;
}

const char *AutostartPath(void)
{
    static char path[PATH_MAX_LEN + 70];
    if (gPrefs.autostartPath[0]) return gPrefs.autostartPath;
    if (!gPrefs.projectDir[0] || !gPrefs.projectApp[0]) return "";
    snprintf(path, sizeof path, "%s/%s", gPrefs.projectDir, gPrefs.projectApp);
    return path;
}

static void AutostartReply(void *ctx, const char *line)
{
    (void)ctx;
    LogLine("autostart: %s", line);
}

/* Writes all settings back (also used by SITE PROJECT). */
void SavePrefs(void)
{
    FSSpec spec;
    short ref;
    char text[2400];
    snprintf(text, sizeof text,
             "# MacDbgAgent Prefs - one key=value per line\r"
             "port=%u\r"
             "pasv_low=%u\r"
             "pasv_high=%u\r"
             "# empty password: no login check (trusted LAN only!)\r"
             "password=%s\r"
             "idle_sleep=%ld\r"
             "# 1 = keep the Mac out of system sleep while the agent runs (the display may sleep)\r"
             "keep_awake=%d\r"
             "# 1 = no Sherlock indexing while the agent runs\r"
             "stop_indexing=%d\r"
             "# LaunchAPPL-compatible listener (Retro68 LaunchAPPL -e tcp), 0 = off\r"
             "launchappl_port=%u\r"
             "# 1 = quit a running LaunchAPPLServer that holds the port\r"
             "launchappl_takeover=%d\r"
             "# 1 = launch the project app (or autostart_path) when the Mac boots\r"
             "autostart=%d\r"
             "autostart_delay=%ld\r"
             "autostart_path=%s\r"
             "# selected project (set by macdbg project_select / SITE PROJECT)\r"
             "project_name=%s\r"
             "project_dir=%s\r"
             "project_app=%s\r"
             "# 1 = the user's tick in the window: no session gets on this Mac\r"
             "in_use=%d\r"
             "access_id=%s\r",
             gPrefs.port, gPrefs.pasvLow, gPrefs.pasvHigh, gPrefs.password, gPrefs.idleSleep, gPrefs.keepAwake,
             gPrefs.stopIndexing,
             gPrefs.launchapplPort, gPrefs.launchapplTakeover, gPrefs.autostart, gPrefs.autostartDelay,
             gPrefs.autostartPath, gPrefs.projectName, gPrefs.projectDir, gPrefs.projectApp,
             gPrefs.inUse, gPrefs.accessId);
    OSErr err = FSMakeFSSpec(gDataVRef, gDataDirID, "\pMacDbgAgent Prefs", &spec);
    if (err == fnfErr) err = FSpCreate(&spec, 'ttxt', 'TEXT', smSystemScript);
    if (err && err != fnfErr) return;
    if (FSpOpenDF(&spec, fsRdWrPerm, &ref) != noErr) return;
    long count = strlen(text);
    SetEOF(ref, 0);
    FSWrite(ref, &count, text);
    FSClose(ref);
    FlushVol(NULL, gDataVRef); /* settings must survive a power cycle */
}

/* SITE PREF key value: changes one setting and saves the prefs. */
int SetPref(const char *key, const char *value)
{
    static const char *keys[] = {"pasv_low", "pasv_high", "password", "idle_sleep", "launchappl_port",
                                 "launchappl_takeover", "autostart", "autostart_delay", "autostart_path", "keep_awake",
                                 "stop_indexing", NULL};
    char line[320];
    for (int i = 0; keys[i]; i++) {
        if (strcmp(keys[i], key)) continue;
        snprintf(line, sizeof line, "%s=%s", key, value);
        ParsePrefs(line);
        SavePrefs();
        return 1;
    }
    return 0;
}

static void NewAccessId(void)
{
    unsigned long secs;
    GetDateTime(&secs);
    snprintf(gPrefs.accessId, sizeof gPrefs.accessId, "%08lx", secs ^ (TickCount() << 12));
}

static void LoadPrefs(void)
{
    FSSpec spec;
    short ref;
    OSErr err = FSMakeFSSpec(gDataVRef, gDataDirID, "\pMacDbgAgent Prefs", &spec);
    int moved = 0;
    if (err == fnfErr && (gDataVRef != gAppVRef || gDataDirID != gAppDirID) &&
        FSMakeFSSpec(gAppVRef, gAppDirID, "\pMacDbgAgent Prefs", &spec) == noErr) {
        err = noErr; /* prefs of agent <= 0.2 beside the agent: read, then move */
        moved = 1;
    }
    if (err == fnfErr) {
        NewAccessId();
        SavePrefs();
        LogLine("wrote default prefs");
        return;
    }
    if (err || FSpOpenDF(&spec, fsRdPerm, &ref)) return;
    char text[3000];
    long count = sizeof text - 1;
    FSRead(ref, &count, text);
    FSClose(ref);
    text[count] = 0;
    int complete = strstr(text, "stop_indexing=") != NULL;
    ParsePrefs(text);
    /* prefs of older agents lack the new keys: write them so they can be edited */
    if (!gPrefs.accessId[0]) { NewAccessId(); complete = 0; }
    if (!complete || moved) SavePrefs();
    if (moved) LogLine("prefs moved to the Preferences folder");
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
    snprintf(line, sizeof line, "Project: %s  %s  LaunchAPPL: %s  %s",
             gPrefs.projectName[0] ? gPrefs.projectName : "-",
             gPrefs.projectDir[0] ? gPrefs.projectDir : "(agent folder)", LaunchStatus(), DbgStatus());
    CToP(line, p);
    MoveTo(6, 27);
    DrawString(p);
    int rows = (gWindow->portRect.bottom - AccessPanelHeight() - 37) / 11;
    int first = LogCount() - rows;
    if (first < 0) first = 0;
    for (int i = first, y = 43; i < LogCount(); i++, y += 11) {
        CToP(LogGet(i), p);
        MoveTo(6, y);
        DrawString(p);
    }
    AccessPanelDraw();
    SetPort(old);
    gDirty = 0;
    gLastDraw = TickCount();
}

void AccessMenu(int ticked, int claims)
{
    MenuHandle file = GetMenuHandle(kFileMenu);
    CheckItem(file, kItemUse, ticked != 0);
    if (claims) EnableItem(file, kItemCancel);
    else DisableItem(file, kItemCancel);
}

static void SetupMenus(void)
{
    MenuHandle apple = NewMenu(kAppleMenu, "\p\024");
    AppendMenu(apple, "\pAbout MacDbgAgent\311;(-");
    AppendResMenu(apple, 'DRVR');
    InsertMenu(apple, 0);
    MenuHandle file = NewMenu(kFileMenu, "\pFile");
    AppendMenu(file, "\pI Am Using This Mac/U;Cancel Reservation;(-;Quit/Q");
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
    } else if (menu == kFileMenu) {
        if (item == kItemUse) AccessToggle();
        else if (item == kItemCancel) AccessCancel();
        else if (item == kItemQuit) gQuit = gQuitAlone = 1;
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
        case inContent:
            if (w != FrontWindow()) SelectWindow(w);
            else if (w == gWindow) {
                GrafPtr old;
                Point where = ev->where;
                GetPort(&old);
                SetPort(w);
                GlobalToLocal(&where);
                AccessClick(where);
                SetPort(old);
            }
            break;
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

/* Sleep queue entry that refuses idle sleep (kSleepRequest; a sleep chosen in
   the Special menu is a kSleepDemand and still happens). UpdateSystemActivity
   alone did not stop Energy Saver on a Power Mac G4 Sawtooth (2026-12-07).
   Record and handler live in the system heap as 68k code, installed once per
   boot and found again through Gestalt 'MDks', so an agent that crashes or is
   force-quit leaves no pointer into a freed application heap behind; the
   agent only switches the flag at offset 12 (on while running with
   keep_awake=1, off when it quits). */
#define KEEP_AWAKE_GESTALT 'MDks'
static Ptr gSleepBlock;

static void SleepGuardSet(int on)
{
    static const unsigned short code[] = {
        0x0C80, 0x0000, 0x0001, /* cmpi.l #kSleepRequest,d0 */
        0x660A,                 /* bne.s  allow             */
        0x4A68, 0x000C,         /* tst.w  12(a0)  enabled?  */
        0x6704,                 /* beq.s  allow             */
        0x7001,                 /* moveq  #1,d0   deny      */
        0x4E75,                 /* rts                      */
        0x7000,                 /* allow: moveq #0,d0       */
        0x4E75,                 /* rts                      */
    };
    long resp;
    if (!gSleepBlock) {
        if (!on) return;
        if (Gestalt(KEEP_AWAKE_GESTALT, &resp) == noErr && resp) {
            gSleepBlock = (Ptr)resp;
        } else {
            if (Gestalt(gestaltPowerMgrAttr, &resp) != noErr || !(resp & (1L << gestaltPMgrExists))) {
                LogLine("keep awake: no Power Manager, no sleep queue entry");
                return;
            }
            Ptr block = NewPtrSysClear(16 + sizeof code);
            if (!block) return;
            BlockMove(code, block + 16, sizeof code); /* BlockMove flushes the code cache */
            SleepQRecPtr rec = (SleepQRecPtr)block;
            rec->sleepQType = sleepQType;
            rec->sleepQProc = (SleepQUPP)(block + 16); /* plain 68k code, no routine descriptor */
            *(short *)(block + 12) = 1;
            SleepQInstall(rec);
            if (NewGestaltValue(KEEP_AWAKE_GESTALT, (long)block) != noErr)
                ReplaceGestaltValue(KEEP_AWAKE_GESTALT, (long)block);
            gSleepBlock = block;
            LogLine("keep awake: sleep queue entry installed");
        }
    }
    *(short *)(gSleepBlock + 12) = on ? 1 : 0;
}

/* Keep the Mac out of system sleep while the agent runs, but let the display
   sleep: the sleep queue entry above, plus UpdateSystemActivity(OverallAct)
   from PowerMgrLib (looked up at run time; not on every Mac), else
   IdleUpdate, which can also delay the display dimming. Every 30 s, well
   below the shortest Energy Saver sleep time. */
static void KeepAwakeIdle(void)
{
    typedef OSErr (*UpdateSystemActivityFn)(UInt8 activity);
    static int loaded;
    static UpdateSystemActivityFn update;
    static unsigned long next;
    if (TickCount() < next) return;
    SleepGuardSet(gPrefs.keepAwake); /* follows SITE PREF keep_awake at once-ish */
    if (!gPrefs.keepAwake) return;
    next = TickCount() + 30 * 60;
    if (!loaded) {
        CFragConnectionID conn;
        Ptr main;
        Str255 errName;
        CFragSymbolClass cls;
        loaded = 1;
        if (GetSharedLibrary("\pPowerMgrLib", kPowerPCCFragArch, kReferenceCFrag, &conn, &main, errName) ||
            FindSymbol(conn, "\pUpdateSystemActivity", (Ptr *)&update, &cls))
            update = NULL;
        LogLine("keep awake: %s", update ? "UpdateSystemActivity" : "IdleUpdate");
    }
    if (update) update(OverallAct);
    else IdleUpdate();
}

static long SleepTicks(void)
{
    long video = VideoSleep();
    if (SiteBusy() || LaunchBusy() == 1 || DbgBusy()) return 0;
    if (video >= 0) return video; /* a recording's stream is a transfer too, but one that mostly waits */
    if (gTransferring) return 0;
    if (TickCount() < gQuietUntil) return 120;
    if (NetSessionCount()) return 3;
    return gPrefs.idleSleep > 0 ? gPrefs.idleSleep : 30;
}

/* An older agent still running (another copy in Startup Items, e.g. a
   leftover "MacDbgAgent.old" after a power-off)? Wait a few seconds - an
   agent that just started us as its update quits by itself - then leave
   the field to the older one. Returns 1 when this copy should quit. */
static int OtherAgentRunning(void)
{
    ProcessSerialNumber me = {0, kCurrentProcess}, psn;
    GetCurrentProcess(&me);
    unsigned long until = TickCount() + 6 * 60;
    for (;;) {
        int older = 0;
        psn.highLongOfPSN = 0;
        psn.lowLongOfPSN = kNoProcess;
        while (GetNextProcess(&psn) == noErr) {
            ProcessInfoRec info;
            Boolean same;
            memset(&info, 0, sizeof info);
            info.processInfoLength = sizeof info;
            if (SameProcess(&psn, &me, &same) == noErr && same) continue;
            if (GetProcessInformation(&psn, &info) == noErr && info.processSignature == 'MDbA' &&
                (psn.highLongOfPSN < me.highLongOfPSN ||
                 (psn.highLongOfPSN == me.highLongOfPSN && psn.lowLongOfPSN < me.lowLongOfPSN)))
                older = 1;
        }
        if (!older) return 0;
        if (TickCount() > until) return 1;
        EventRecord ev;
        WaitNextEvent(0, &ev, 30, NULL);
    }
}

/* Agent <= 0.2 kept its prefs, profile dumps and screenshots beside itself,
   in Startup Items, where the Finder opens them at boot. Move the prefs to the
   Preferences folder (unless one is there already), delete the rest. */
static void MoveLegacyFiles(void)
{
    static const unsigned char *names[] = {"\pMacDbgAgent Prefs", "\pMacDbgProfile", "\pMacDbgShot"};
    FSSpec spec, dest, folder;
    if (gDataVRef == gAppVRef && gDataDirID == gAppDirID) return;
    for (int i = 0; i < 3; i++) {
        if (FSMakeFSSpec(gAppVRef, gAppDirID, names[i], &spec) != noErr) continue;
        if (i == 0 && gDataVRef == gAppVRef && FSMakeFSSpec(gDataVRef, gDataDirID, names[i], &dest) == fnfErr &&
            FSMakeFSSpec(gDataVRef, gDataDirID, "\p", &folder) == noErr && FSpCatMove(&spec, &folder) == noErr)
            continue;
        FSpDelete(&spec);
    }
}

/* After an update the previous copy lingers as "MacDbgAgent.old". */
static void DeleteOldCopy(void)
{
    ProcessSerialNumber me = {0, kCurrentProcess};
    ProcessInfoRec info;
    FSSpec self, old;
    memset(&info, 0, sizeof info);
    info.processInfoLength = sizeof info;
    info.processAppSpec = &self;
    if (GetProcessInformation(&me, &info) != noErr) return;
    if (EqualString(self.name, "\pMacDbgAgent.old", false, true)) return;
    if (FSMakeFSSpec(self.vRefNum, self.parID, "\pMacDbgAgent.old", &old) == noErr && FSpDelete(&old) == noErr)
        LogLine("removed MacDbgAgent.old");
    MoveLegacyFiles(); /* again: busy at startup if SimpleText had them open */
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

    if (OtherAgentRunning()) return 0; /* before any window or port */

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
        gDataVRef = gAppVRef;
        gDataDirID = gAppDirID;
        FindFolder(kOnSystemDisk, kPreferencesFolderType, kCreateFolder, &gDataVRef, &gDataDirID);
        MoveLegacyFiles(); /* now, before the Finder opens them as Startup Items */
    }

    SetupMenus();
    Rect r;
    SetRect(&r, 40, 60, 560, 350);
    gWindow = NewCWindow(NULL, &r, "\pMacDbgAgent", true, noGrowDocProc, (WindowPtr)-1, false, 0);

    LoadPrefs();
    AccessPanelInit(gWindow);
    LogFileStart();
    LogKeep("MacDbgAgent %s starting", AGENT_VERSION);
    if (AccessUserHas()) LogLine("in use by the user: sessions are kept off");
    unsigned long autostartAt = 0, cleanupAt = TickCount() + 10 * 60;
    if (DbgInit() && gPrefs.autostart) { /* boot, not an agent restart/update */
        autostartAt = TickCount() + (unsigned long)gPrefs.autostartDelay * 60;
        LogLine("autostart of %s in %ld s", AutostartPath(), gPrefs.autostartDelay);
    }
    VideoInit();
    if (NetInit() != noErr) LogLine("network unavailable: check TCP/IP control panel, then restart the agent");

    while (!gQuit) {
        EventRecord ev;
        if (WaitNextEvent(everyEvent, &ev, SleepTicks(), NULL)) HandleEvent(&ev);
        NetIdle();
        LaunchIdle();
        SiteIdle();
        DbgIdle();
        VideoIdle();
        AccessIdle();
        IndexingIdle();
        KeepAwakeIdle();
        if (cleanupAt && TickCount() >= cleanupAt) {
            cleanupAt = 0;
            DeleteOldCopy();
        }
        if (autostartAt && TickCount() >= autostartAt) {
            autostartAt = 0;
            if (gPrefs.autostart && AutostartPath()[0]) AgentLaunch(AutostartPath(), AutostartReply, NULL);
        }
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
    LogKeep("agent quits");
    SleepGuardSet(0);
    SiteShutdown();
    DbgShutdown();
    VideoShutdown();
    LaunchShutdown();
    NetShutdown();
    if (gQuitAlone) IndexingRestore(); /* last: may let an updated agent start */
    return 0;
}
