/* SITE extensions: processes, screen, input, system info, Finder info. */
#include "agent.h"
#include <string.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <ctype.h>
#include <AppleEvents.h>
#include <Events.h>
#include <Gestalt.h>
#include <LowMem.h>
#include <Memory.h>
#include <Quickdraw.h>
#include <ShutDown.h>
#include <Sound.h>
#include <TextUtils.h>
#include <Resources.h>
#include <Timer.h>
#include <MixedMode.h>
#include <Patches.h>
#include <Traps.h>
#include <Script.h>
#include <DateTimeUtils.h>
#include <Aliases.h>
#include <Folders.h>
#include <Finder.h>
#include <NameRegistry.h>
#include <Power.h>

/* deferred actions (run after the reply went out) */
static int gPendingAction; /* 1 restart, 2 shutdown, 3 quit agent, 4 start update + quit, 5 sleep */
static FSSpec gUpdateSpec;
static unsigned long gPendingTick;

/* The mouse-up of a CLICK comes from a Time Manager task: it fires at
   interrupt time even while the front app (or the Menu Manager tracking a
   menu we opened) keeps the agent from running. */
static TMTask gUpTask;
static TimerUPP gUpUPP;
static volatile int gUpArmed;

static void *gUpDevice;
static OSErr Cdm1(long selector, void *arg);

static volatile int gClicksLeft;   /* further clicks after the current one */
static volatile long gClickHoldMs;
static volatile int gButtonDown;

static void PressButton(int down)
{
    if (gUpDevice) {
        Cdm1(down ? 4 : 5, gUpDevice); /* CursorDeviceButtonDown / Up */
    } else {
        *(volatile unsigned char *)0x172 = down ? 0 : 0x80; /* MBState */
        PostEvent(down ? mouseDown : mouseUp, 0);
    }
    gButtonDown = down;
}

/* Interrupt time: releases the button, then presses it again for each
   further click of a multi-click (double-click timing stays exact). */
static pascal void MouseUpTask(TMTaskPtr task)
{
    if (gButtonDown) {
        PressButton(0);
        if (gClicksLeft > 0) { PrimeTime((QElemPtr)task, 80); return; }
    } else if (gClicksLeft > 0) {
        gClicksLeft--;
        PressButton(1);
        PrimeTime((QElemPtr)task, gClickHoldMs);
        return;
    }
    gUpArmed = 0;
}

static void ArmMouseUp(long ms)
{
    if (!gUpUPP) {
        gUpUPP = NewTimerUPP(MouseUpTask);
        memset(&gUpTask, 0, sizeof gUpTask);
        gUpTask.tmAddr = gUpUPP;
        InsTime((QElemPtr)&gUpTask);
    }
    gUpArmed = 1;
    PrimeTime((QElemPtr)&gUpTask, ms);
}

void SiteShutdown(void)
{
    if (gUpUPP) RmvTime((QElemPtr)&gUpTask);
}
static char gTypeQueue[512];
static int gTypeLen, gTypePos;
static unsigned long gTypeTick;

int SiteBusy(void) { return gUpArmed || gTypePos < gTypeLen || gPendingAction; }

static void OutLine(ReplyFn reply, void *ctx, const char *fmt, ...)
{
    char text[300];
    va_list ap;
    va_start(ap, fmt);
    text[0] = ' ';
    vsnprintf(text + 1, sizeof text - 1, fmt, ap);
    va_end(ap);
    reply(ctx, text);
}

static void FourCC(OSType v, char *out)
{
    memcpy(out, &v, 4);
    out[4] = 0;
    for (int i = 0; i < 4; i++) if ((unsigned char)out[i] < 32) out[i] = '?';
}

static OSType ToFourCC(const char *s)
{
    char b[4] = {' ', ' ', ' ', ' '};
    for (int i = 0; i < 4 && s[i]; i++) b[i] = s[i];
    OSType v;
    memcpy(&v, b, 4);
    return v;
}

static long GestaltOr(OSType sel, long fallback)
{
    long v;
    return Gestalt(sel, &v) == noErr ? v : fallback;
}

/* ------------------------------------------------------------------- INFO */

static const char *CpuName(long t)
{
    switch (t) {
    case 0x101: return "601";
    case 0x103: return "603";
    case 0x104: return "604";
    case 0x106: return "603e";
    case 0x107: return "603ev";
    case 0x108: return "750 (G3)";
    case 0x109: return "604e";
    case 0x10A: return "604ev";
    case 0x10C: return "7400 (G4)";
    case 0x10D: return "7410 (G4)";
    case 0x110: return "7450 (G4)";
    case 0x111: return "7455 (G4)";
    case 0x112: return "7447 (G4)";
    case 0x120: return "750FX (G3)";
    default: return "?";
    }
}

static void Info(ReplyFn reply, void *ctx)
{
    long sysv = GestaltOr(gestaltSystemVersion, 0);
    long mach = GestaltOr(gestaltMachineType, 0);
    long cpu = GestaltOr(gestaltNativeCPUtype, 0);
    long clock = GestaltOr('pclk', 0);
    long ram = GestaltOr(gestaltPhysicalRAMSize, 0);
    long lram = GestaltOr(gestaltLogicalRAMSize, 0);
    long vm = GestaltOr(gestaltVMAttr, 0);
    long ot = GestaltOr('otvr', 0);
    Str255 machName;
    char cname[256];
    machName[0] = 0;
    GetIndString(machName, kMachineNameStrID, (short)mach);
    PToC(machName, cname);
    reply(ctx, "200-INFO");
    OutLine(reply, ctx, "agent=MacDbgAgent %s build %s", AGENT_VERSION, AGENT_BUILD);
    OutLine(reply, ctx, "project=%s dir=%s", gPrefs.projectName[0] ? gPrefs.projectName : "-",
            gPrefs.projectDir[0] ? gPrefs.projectDir : "(agent folder)");
    OutLine(reply, ctx, "system=%lx.%lx.%lx", (sysv >> 8) & 0xFF, (sysv >> 4) & 0xF, sysv & 0xF);
    { const char *mn = cname; while (*mn == ' ') mn++;
      OutLine(reply, ctx, "machine=%s (gestalt %ld)", mn, mach); }
    OutLine(reply, ctx, "cpu=%s (0x%lx)", CpuName(cpu), cpu);
    if (clock) OutLine(reply, ctx, "clock_mhz=%ld", clock / 1000000);
    OutLine(reply, ctx, "ram_mb=%ld logical_mb=%ld vm=%s", ram >> 20, lram >> 20, (vm & 1) ? "on" : "off");
    if (ot) OutLine(reply, ctx, "opentransport=%lx.%lx.%lx", (ot >> 24) & 0xFF, (ot >> 20) & 0xF, (ot >> 16) & 0xF);
    {
        GDHandle gd = GetMainDevice();
        PixMapHandle pm = (**gd).gdPMap;
        Rect r = (**pm).bounds;
        OutLine(reply, ctx, "screen=%dx%d depth=%d", r.right - r.left, r.bottom - r.top, (**pm).pixelSize);
    }
    OutLine(reply, ctx, "uptime_s=%lu", TickCount() / 60);
    OutLine(reply, ctx, "agent_free_kb=%ld agent_maxblock_kb=%ld temp_free_kb=%ld", FreeMem() >> 10,
         MaxBlock() >> 10, (long)(TempFreeMem() >> 10));
    {
        unsigned long ip = NetLocalIP();
        OutLine(reply, ctx, "ip=%lu.%lu.%lu.%lu port=%u sessions=%d", (ip >> 24) & 255, (ip >> 16) & 255,
             (ip >> 8) & 255, ip & 255, gPrefs.port, NetSessionCount());
    }
    for (short index = 1;; index++) {
        HParamBlockRec vpb;
        Str255 name;
        memset(&vpb, 0, sizeof vpb);
        vpb.volumeParam.ioNamePtr = name;
        vpb.volumeParam.ioVolIndex = index;
        if (PBHGetVInfoSync(&vpb)) break;
        PToC(name, cname);
        unsigned long long blk = (unsigned long)vpb.volumeParam.ioVAlBlkSiz;
        OutLine(reply, ctx, "volume=%s size_mb=%lu free_mb=%lu%s", cname,
             (unsigned long)((blk * vpb.volumeParam.ioVNmAlBlks) >> 20),
             (unsigned long)((blk * vpb.volumeParam.ioVFrBlk) >> 20),
             (vpb.volumeParam.ioVAtrb & 0x8080) ? " locked" : "");
    }
    reply(ctx, "200 End");
}

/* -------------------------------------------------------------- processes */

static int FindProcess(const char *who, ProcessSerialNumber *out)
{
    unsigned long hi, lo;
    ProcessSerialNumber psn = {0, kNoProcess};
    if (sscanf(who, "%lu.%lu", &hi, &lo) == 2) {
        out->highLongOfPSN = hi;
        out->lowLongOfPSN = lo;
        return 1;
    }
    while (GetNextProcess(&psn) == noErr) {
        ProcessInfoRec info;
        Str255 name;
        char cname[64];
        memset(&info, 0, sizeof info);
        info.processInfoLength = sizeof info;
        info.processName = name;
        if (GetProcessInformation(&psn, &info) == noErr) {
            PToC(name, cname);
            if (!strcasecmp(cname, who)) { *out = psn; return 1; }
        }
    }
    return 0;
}

static void Ps(ReplyFn reply, void *ctx)
{
    ProcessSerialNumber psn = {0, kNoProcess}, front;
    GetFrontProcess(&front);
    reply(ctx, "200-PS psn type creator size_kb free_kb active_s launched_s front name");
    while (GetNextProcess(&psn) == noErr) {
        ProcessInfoRec info;
        Str255 name;
        FSSpec spec;
        char cname[64], t[5], c[5];
        Boolean same = false;
        memset(&info, 0, sizeof info);
        info.processInfoLength = sizeof info;
        info.processName = name;
        info.processAppSpec = &spec;
        if (GetProcessInformation(&psn, &info) != noErr) continue;
        SameProcess(&psn, &front, &same);
        PToC(name, cname);
        FourCC(info.processType, t);
        FourCC(info.processSignature, c);
        OutLine(reply, ctx, "%lu.%lu %s %s %ld %ld %lu %lu %s %s", psn.highLongOfPSN, psn.lowLongOfPSN, t, c,
             info.processSize >> 10, info.processFreeMem >> 10, info.processActiveTime / 60,
             info.processLaunchDate / 60, same ? "*" : "-", cname);
    }
    reply(ctx, "200 End");
}

void AgentLaunch(const char *path, ReplyFn reply, void *ctx)
{
    FSSpec spec;
    int isRoot;
    char line[128];
    OSErr err = FsSpec(path, &spec, &isRoot);
    if (isRoot || err) { snprintf(line, sizeof line, "550 %s", FsErr(isRoot ? bdNamErr : err)); reply(ctx, line); return; }
    LaunchParamBlockRec lp;
    memset(&lp, 0, sizeof lp);
    lp.launchBlockID = extendedBlock;
    lp.launchEPBLength = extendedBlockLen;
    lp.launchControlFlags = launchContinue | launchNoFileFlags;
    lp.launchAppSpec = &spec;
    err = LaunchApplication(&lp);
    if (err) {
        snprintf(line, sizeof line, "550 LaunchApplication failed (%d%s)", err,
                 err == memFullErr ? ", not enough memory" : err == procNotFound ? ", not an app" : "");
        reply(ctx, line);
        return;
    }
    LogLine("launched %s", path);
    {
        const char *leaf = strrchr(path, '/');
        DbgWatch(&lp.launchProcessSN, leaf ? leaf + 1 : path);
    }
    snprintf(line, sizeof line, "200 PSN %lu.%lu", lp.launchProcessSN.highLongOfPSN, lp.launchProcessSN.lowLongOfPSN);
    reply(ctx, line);
}

OSErr AgentQuitProcess(const ProcessSerialNumber *psn)
{
    AEAddressDesc target;
    AppleEvent ae, aeReply;
    OSErr err = AECreateDesc(typeProcessSerialNumber, psn, sizeof *psn, &target);
    if (!err) err = AECreateAppleEvent(kCoreEventClass, kAEQuitApplication, &target, kAutoGenerateReturnID,
                                       kAnyTransactionID, &ae);
    if (!err) {
        err = AESend(&ae, &aeReply, kAENoReply, kAENormalPriority, kAEDefaultTimeout, NULL, NULL);
        AEDisposeDesc(&ae);
    }
    AEDisposeDesc(&target);
    return err;
}

static void QuitApp(const char *who, ReplyFn reply, void *ctx)
{
    ProcessSerialNumber psn;
    AEAddressDesc target;
    AppleEvent ae, aeReply;
    char line[96];
    if (!FindProcess(who, &psn)) { reply(ctx, "550 No such process"); return; }
    OSErr err = AECreateDesc(typeProcessSerialNumber, &psn, sizeof psn, &target);
    if (!err) err = AECreateAppleEvent(kCoreEventClass, kAEQuitApplication, &target, kAutoGenerateReturnID,
                                       kAnyTransactionID, &ae);
    if (!err) {
        err = AESend(&ae, &aeReply, kAENoReply, kAENormalPriority, kAEDefaultTimeout, NULL, NULL);
        AEDisposeDesc(&ae);
    }
    AEDisposeDesc(&target);
    snprintf(line, sizeof line, err ? "550 AESend failed (%d)" : "200 quit sent", err);
    reply(ctx, line);
}

/* ------------------------------------------------------------------- SHOT */

static void Put16(unsigned char *p, unsigned short v) { p[0] = v >> 8; p[1] = v; }

static void Shot(const char *path, ReplyFn reply, void *ctx)
{
    FSSpec spec;
    int isRoot;
    short ref;
    char line[300], ftpPath[PATH_MAX_LEN];
    OSErr err;
    if (path[0]) {
        err = FsSpec(path, &spec, &isRoot);
        if (isRoot) err = bdNamErr;
        snprintf(ftpPath, sizeof ftpPath, "%s", path);
    } else {
        err = FSMakeFSSpec(gDataVRef, gDataDirID, "\pMacDbgShot", &spec);
        FsSpecToPath(gDataVRef, gDataDirID, "\pMacDbgShot", ftpPath);
    }
    if (err && err != fnfErr) { snprintf(line, sizeof line, "550 %s", FsErr(err)); reply(ctx, line); return; }
    FSpDelete(&spec);
    if ((err = FSpCreate(&spec, AGENT_CREATOR, 'MDSH', smSystemScript)) == noErr)
        err = FSpOpenDF(&spec, fsRdWrPerm, &ref);
    if (err) { snprintf(line, sizeof line, "550 %s", FsErr(err)); reply(ctx, line); return; }

    GDHandle gd = GetMainDevice();
    PixMapHandle pm = (**gd).gdPMap;
    Rect r = (**pm).bounds;
    short depth = (**pm).pixelSize;
    long rowBytes = (**pm).rowBytes & 0x3FFF;
    short width = r.right - r.left, height = r.bottom - r.top;
    Ptr base = GetPixBaseAddr(pm);
    short colours = 0;
    CTabHandle ct = (**pm).pmTable;
    if (depth <= 8 && ct) colours = (**ct).ctSize + 1;
    long rowOut = depth >= 8 ? (long)width * depth / 8 : ((long)width * depth + 7) / 8;

    unsigned char header[18];
    memcpy(header, "MDSH", 4);
    Put16(header + 4, 1);
    Put16(header + 6, width);
    Put16(header + 8, height);
    Put16(header + 10, depth);
    header[12] = rowOut >> 24; header[13] = rowOut >> 16; header[14] = rowOut >> 8; header[15] = rowOut;
    Put16(header + 16, colours);
    long count = sizeof header;
    err = FSWrite(ref, &count, header);
    for (short i = 0; !err && i < colours; i++) {
        unsigned char e[6];
        RGBColor c = (**ct).ctTable[i].rgb;
        Put16(e, c.red); Put16(e + 2, c.green); Put16(e + 4, c.blue);
        count = 6;
        err = FSWrite(ref, &count, e);
    }
    /* Copy rows through a buffer: the frame buffer is not a safe DMA source. */
    static unsigned char rowBuf[8192];
    for (short y = 0; !err && y < height; y++) {
        long left = rowOut, off = 0;
        while (!err && left > 0) {
            long chunk = left > (long)sizeof rowBuf ? (long)sizeof rowBuf : left;
            BlockMoveData(base + (long)y * rowBytes + off, rowBuf, chunk);
            count = chunk;
            err = FSWrite(ref, &count, rowBuf);
            left -= chunk;
            off += chunk;
        }
    }
    FSClose(ref);
    if (err) { snprintf(line, sizeof line, "550 write failed: %s", FsErr(err)); reply(ctx, line); return; }
    snprintf(line, sizeof line, "200 %dx%dx%d %s", width, height, depth, ftpPath);
    reply(ctx, line);
}

/* ------------------------------------------------------------------ input */

/* Cursor Device Manager (_CursorDeviceDispatch, 0xAADB): the way to move
   the pointer and press the button on OS 8/9 with ADB or USB mice. It has
   no PowerPC entry points, so it is called through Mixed Mode. */
typedef void *CDevPtr;
static CDevPtr gCursorDevice;
static int gCursorChecked;

static UniversalProcPtr CdmTrap(void) { return (UniversalProcPtr)NGetTrapAddress(0xAADB, ToolTrap); }

static OSErr Cdm1(long selector, void *arg)
{
    ProcInfoType info = kD0DispatchedPascalStackBased | RESULT_SIZE(SIZE_CODE(sizeof(OSErr)))
        | DISPATCHED_STACK_ROUTINE_SELECTOR_SIZE(kFourByteCode)
        | DISPATCHED_STACK_ROUTINE_PARAMETER(1, SIZE_CODE(sizeof(void *)));
    return (OSErr)CallUniversalProc(CdmTrap(), info, selector, arg);
}

static OSErr CdmMoveTo(CDevPtr dev, long x, long y)
{
    ProcInfoType info = kD0DispatchedPascalStackBased | RESULT_SIZE(SIZE_CODE(sizeof(OSErr)))
        | DISPATCHED_STACK_ROUTINE_SELECTOR_SIZE(kFourByteCode)
        | DISPATCHED_STACK_ROUTINE_PARAMETER(1, SIZE_CODE(sizeof(void *)))
        | DISPATCHED_STACK_ROUTINE_PARAMETER(2, SIZE_CODE(sizeof(long)))
        | DISPATCHED_STACK_ROUTINE_PARAMETER(3, SIZE_CODE(sizeof(long)));
    return (OSErr)CallUniversalProc(CdmTrap(), info, 1L, dev, x, y);
}

static CDevPtr CursorDevice(void)
{
    if (!gCursorChecked) {
        CDevPtr dev = NULL;
        gCursorChecked = 1;
        if (Cdm1(0xB, &dev) == noErr && dev) gCursorDevice = dev; /* first device */
        LogLine("cursor device manager: %s", gCursorDevice ? "yes" : "no (low-memory fallback)");
    }
    return gCursorDevice;
}

static void MoveMouse(short x, short y)
{
    Point pt;
    CDevPtr dev = CursorDevice();
    if (dev && CdmMoveTo(dev, x, y) == noErr) return;
    pt.h = x;
    pt.v = y;
    LMSetMouseTemp(pt);
    LMSetRawMouseLocation(pt);
    LMSetMouseLocation(pt);
    *(volatile unsigned char *)0x8CE = *(volatile unsigned char *)0x8CF; /* CrsrNew = CrsrCouple */
}

/* Character for a virtual key code with the current keyboard layout. */
static unsigned char CharFor(short code, short mods)
{
    static UInt32 state;
    Ptr kchr = (Ptr)GetScriptManagerVariable(smKCHRCache);
    if (!kchr) return 0;
    return KeyTranslate(kchr, (code & 0x7F) | (mods & 0xFF00), &state) & 0xFF;
}

static void PostKey(EventKind kind, short code, unsigned char ch, short mods)
{
    if (!ch) ch = CharFor(code, mods);
    EvQElPtr qel = NULL;
    if (PPostEvent(kind, ((unsigned long)code << 8) | ch, &qel) == noErr && qel) qel->evtQModifiers = mods;
}

void AgentKey(short code, unsigned char ch)
{
    PostKey(keyDown, code, ch, 0);
    PostKey(keyUp, code, ch, 0);
}

static void SetKeyMapBit(short code, int down)
{
    unsigned char *km = (unsigned char *)0x174; /* KeyMap */
    if (code < 0 || code > 127) return;
    if (down) km[code >> 3] |= 1 << (code & 7);
    else km[code >> 3] &= ~(1 << (code & 7));
}

/* US layout virtual key codes for typing plain text. */
static short KeyCodeFor(unsigned char c, short *mods)
{
    static const char *row = "asdfhgzxcv\0bqweryt123465=97-80]ou[ip\rlj'k;\\,/nm.\t `";
    *mods = 0;
    if (c >= 'A' && c <= 'Z') { *mods = shiftKey; c = c - 'A' + 'a'; }
    for (int i = 0; i < 51; i++) if ((unsigned char)row[i] == c && row[i]) return i;
    return 0x7F;
}

void SiteIdle(void)
{
    unsigned long now = TickCount();
    if (gTypePos < gTypeLen && now >= gTypeTick) {
        short mods;
        unsigned char c = gTypeQueue[gTypePos++];
        short code = KeyCodeFor(c, &mods);
        PostKey(keyDown, code, c, mods);
        PostKey(keyUp, code, c, mods);
        gTypeTick = now + 2;
    }
    if (gPendingAction && now >= gPendingTick) {
        int action = gPendingAction;
        gPendingAction = 0;
        if (action == 3) { gQuit = gQuitAlone = 1; return; }
        if (action == 5) {
            /* What Special > Sleep does: ask the Finder ('fndr'/'slep', the
               AppleScript "tell application \"Finder\" to sleep"). Calling
               _Sleep (A08A) with kSleepDemand directly returned at once on an
               iBook G3 (OS 9.2.2) without sleeping. */
            OSType finder = 'MACS';
            AEAddressDesc target;
            AppleEvent ae, aeReply;
            OSErr err = AECreateDesc(typeApplSignature, &finder, sizeof finder, &target);
            if (!err) err = AECreateAppleEvent('fndr', 'slep', &target, kAutoGenerateReturnID,
                                               kAnyTransactionID, &ae);
            if (!err) {
                err = AESend(&ae, &aeReply, kAENoReply, kAENormalPriority, kAEDefaultTimeout, NULL, NULL);
                AEDisposeDesc(&ae);
            }
            AEDisposeDesc(&target);
            LogLine("sleep: Finder asked (%d)", err);
            return;
        }
        if (action == 4) {
            /* No WaitNextEvent between launch and quit: the new copy only runs
               after this process is gone, so it can bind the port. */
            LaunchParamBlockRec lp;
            memset(&lp, 0, sizeof lp);
            lp.launchBlockID = extendedBlock;
            lp.launchEPBLength = extendedBlockLen;
            lp.launchControlFlags = launchContinue | launchNoFileFlags;
            lp.launchAppSpec = &gUpdateSpec;
            LaunchApplication(&lp);
            gQuit = gQuitAlone = 1;
            return;
        }
        for (short index = 1;; index++) { /* flush every volume first */
            HParamBlockRec vpb;
            memset(&vpb, 0, sizeof vpb);
            vpb.volumeParam.ioVolIndex = index;
            if (PBHGetVInfoSync(&vpb)) break;
            FlushVol(NULL, vpb.volumeParam.ioVRefNum);
        }
        if (action == 1) ShutDwnStart();
        else ShutDwnPower();
    }
}

/* ------------------------------------------------------------- Finder info */

static void GetInfo(const char *path, ReplyFn reply, void *ctx)
{
    FSSpec spec;
    CInfoPBRec pb;
    int isRoot;
    char t[5], c[5], cd[20], md[20], line[96];
    OSErr err = FsSpec(path, &spec, &isRoot);
    if (!isRoot && !err) err = FsInfo(&spec, &pb);
    if (isRoot || err) { snprintf(line, sizeof line, "550 %s", FsErr(isRoot ? bdNamErr : err)); reply(ctx, line); return; }
    reply(ctx, "200-GETINFO");
    if (pb.hFileInfo.ioFlAttrib & ioDirMask) {
        MacDateString(pb.dirInfo.ioDrCrDat, 1, cd);
        MacDateString(pb.dirInfo.ioDrMdDat, 1, md);
        OutLine(reply, ctx, "kind=folder items=%d dirid=%ld created=%s modified=%s", pb.dirInfo.ioDrNmFls,
             pb.dirInfo.ioDrDirID, cd, md);
    } else {
        FourCC(pb.hFileInfo.ioFlFndrInfo.fdType, t);
        FourCC(pb.hFileInfo.ioFlFndrInfo.fdCreator, c);
        MacDateString(pb.hFileInfo.ioFlCrDat, 1, cd);
        MacDateString(pb.hFileInfo.ioFlMdDat, 1, md);
        OutLine(reply, ctx, "kind=file type=%s creator=%s flags=0x%04x", t, c,
             (unsigned short)pb.hFileInfo.ioFlFndrInfo.fdFlags);
        OutLine(reply, ctx, "data=%ld rsrc=%ld locked=%s", pb.hFileInfo.ioFlLgLen, pb.hFileInfo.ioFlRLgLen,
             (pb.hFileInfo.ioFlAttrib & 1) ? "yes" : "no");
        OutLine(reply, ctx, "created=%s modified=%s", cd, md);
    }
    reply(ctx, "200 End");
}

static void SetType(const char *args, ReplyFn reply, void *ctx)
{
    /* path may contain spaces: TYPE and CREATOR are the last two words */
    char buf[PATH_MAX_LEN + 16];
    char line[96];
    snprintf(buf, sizeof buf, "%s", args);
    char *creator = strrchr(buf, ' ');
    if (!creator) { reply(ctx, "501 SETTYPE path TYPE CREA"); return; }
    *creator++ = 0;
    char *type = strrchr(buf, ' ');
    if (!type) { reply(ctx, "501 SETTYPE path TYPE CREA"); return; }
    *type++ = 0;
    FSSpec spec;
    FInfo fi;
    int isRoot;
    OSErr err = FsSpec(buf, &spec, &isRoot);
    if (!isRoot && !err) err = FSpGetFInfo(&spec, &fi);
    if (!isRoot && !err) {
        fi.fdType = ToFourCC(type);
        fi.fdCreator = ToFourCC(creator);
        err = FSpSetFInfo(&spec, &fi);
    }
    snprintf(line, sizeof line, (isRoot || err) ? "550 %s" : "200 OK", FsErr(isRoot ? bdNamErr : err));
    reply(ctx, line);
}

/* ------------------------------------------------------------------ aliases */

/* An alias file as the Finder makes it ("Make Alias"), usually on the desktop:
   'alis' 0 from NewAlias, Finder flag kIsAlias, type/creator by the target
   (application -> 'adrp' + its creator, folder 'fdrp', volume 'disk', other
   files the target's own). The target's icon family is copied in as the
   alias's custom icon: an application copied by FTP is not yet in the
   desktop database, so the Finder would show a generic alias icon until it
   has seen the application once (found deploying RA2 PPC to a G4). */
static const OSType kIconTypes[] = {'ICN#', 'icl8', 'icl4', 'ics#', 'ics8', 'ics4'};
#define ICON_TYPES (sizeof kIconTypes / sizeof kIconTypes[0])

/* Resource ID of the icon family the Finder shows for a file of `type` owned
   by the current resource file's bundle: BNDL -> FREF of that type -> local
   icon ID -> 'ICN#' resource ID. 0 = none. */
static short BundleIconID(OSType type)
{
    Handle bndl = Get1IndResource('BNDL', 1);
    short localIcon = -1, result = 0;
    if (!bndl) return 0;
    for (int pass = 0; pass < 2 && (pass == 0 || localIcon >= 0); pass++) {
        unsigned char *b = (unsigned char *)*bndl, *end = b + GetHandleSize(bndl);
        unsigned char *q = b + 6;
        if (q + 2 > end) break;
        int types = ((q[0] << 8) | q[1]) + 1;
        q += 2;
        for (int t = 0; t < types && q + 6 <= end; t++) {
            OSType rt;
            memcpy(&rt, q, 4);
            int n = ((q[4] << 8) | q[5]) + 1;
            q += 6;
            for (int k = 0; k < n && q + 4 <= end; k++, q += 4) {
                short local = (short)((q[0] << 8) | q[1]), id = (short)((q[2] << 8) | q[3]);
                if (pass == 0 && rt == 'FREF' && localIcon < 0) {
                    Handle fref = Get1Resource('FREF', id);
                    if (fref && GetHandleSize(fref) >= 6) {
                        OSType ft;
                        memcpy(&ft, *fref, 4);
                        if (ft == type) localIcon = (short)(((unsigned char)(*fref)[4] << 8) | (unsigned char)(*fref)[5]);
                    }
                } else if (pass == 1 && rt == 'ICN#' && local == localIcon) {
                    result = id;
                }
            }
        }
    }
    return result;
}

/* Copies of the target's icon family (custom icon, else the bundle's icon
   for its type); returns how many were found. */
static int TargetIcons(const FSSpec *target, OSType type, int customIcon, Handle icons[ICON_TYPES])
{
    short saved = CurResFile(), ref, id;
    int found = 0;
    memset(icons, 0, sizeof(Handle) * ICON_TYPES);
    SetResLoad(true);
    ref = FSpOpenResFile(target, fsRdPerm);
    if (ref == -1) return 0;
    UseResFile(ref);
    id = customIcon ? kCustomIconResource : BundleIconID(type);
    if (id) {
        for (unsigned i = 0; i < ICON_TYPES; i++) {
            Handle h = Get1Resource(kIconTypes[i], id);
            if (h && HandToHand(&h) == noErr) { icons[i] = h; found++; }
        }
    }
    CloseResFile(ref);
    UseResFile(saved);
    return found;
}

/* SITE ALIAS target[<TAB>alias]: alias = name on the desktop (default: the
   target's name), or a path: an existing folder takes the alias under the
   target's name, else the full path of the alias file. An alias already
   there is replaced; any other file is not. */
static void MakeAlias(const char *args, const char *cwd, ReplyFn reply, void *ctx)
{
    char buf[PATH_MAX_LEN * 2 + 2], tpath[PATH_MAX_LEN], apath[PATH_MAX_LEN], line[PATH_MAX_LEN + 64], t[5], c[5];
    FSSpec target, spec;
    CInfoPBRec pb;
    FInfo fi;
    OSType type, creator;
    int isRoot, isDir = 0, customIcon = 0, nIcons = 0;
    long dirID;
    short vRef, ref, saved = CurResFile();
    AliasHandle alias = NULL;
    Handle icons[ICON_TYPES] = {0};
    OSErr err;

    snprintf(buf, sizeof buf, "%s", args);
    char *dest = strchr(buf, '\t');
    if (dest) *dest++ = 0; else dest = "";
    if (!buf[0]) { reply(ctx, "501 ALIAS target[<TAB>alias]"); return; }
    FsJoin(cwd, buf, tpath);
    err = FsSpec(tpath, &target, &isRoot);
    if (!err && isRoot) err = bdNamErr;
    if (!err && target.parID == fsRtParID) {
        isDir = 1;
        type = 'disk'; creator = 'MACS';
    } else if (!err && !(err = FsInfo(&target, &pb))) {
        if (pb.hFileInfo.ioFlAttrib & ioDirMask) {
            isDir = 1;
            type = 'fdrp'; creator = 'MACS';
        } else {
            type = pb.hFileInfo.ioFlFndrInfo.fdType;
            creator = pb.hFileInfo.ioFlFndrInfo.fdCreator;
            customIcon = (pb.hFileInfo.ioFlFndrInfo.fdFlags & kHasCustomIcon) != 0;
            if (pb.hFileInfo.ioFlFndrInfo.fdFlags & kIsAlias) {
                reply(ctx, "550 target is an alias itself");
                return;
            }
        }
    }
    if (err) { snprintf(line, sizeof line, "550 target: %s", FsErr(err)); reply(ctx, line); return; }

    /* where the alias goes */
    if (!dest[0] || !strchr(dest, '/')) {
        err = FindFolder(kOnSystemDisk, kDesktopFolderType, kCreateFolder, &vRef, &dirID);
        if (!err) {
            Str255 name;
            if (dest[0]) { if (strlen(dest) > 31) err = bdNamErr; else CToP(dest, name); }
            else memcpy(name, target.name, target.name[0] + 1);
            if (!err) {
                err = FSMakeFSSpec(vRef, dirID, name, &spec);
                if (err == fnfErr) err = noErr;
            }
        }
    } else {
        int destRoot, destIsDir = 0;
        long destDir;
        FsJoin(cwd, dest, apath);
        err = FsSpec(apath, &spec, &destRoot);
        if (!err && !destRoot && !FsDirID(&spec, &destDir, &destIsDir) && destIsDir) {
            err = FSMakeFSSpec(spec.vRefNum, destDir, target.name, &spec);
        } else if (destRoot) err = bdNamErr;
        if (err == fnfErr) err = noErr;
    }
    if (err) { snprintf(line, sizeof line, "550 alias: %s", FsErr(err)); reply(ctx, line); return; }
    if (FSpGetFInfo(&spec, &fi) == noErr) {
        if (!(fi.fdFlags & kIsAlias)) { reply(ctx, "550 a file that is no alias has that name"); return; }
        if ((err = FSpDelete(&spec)) != noErr) {
            snprintf(line, sizeof line, "550 old alias: %s", FsErr(err)); reply(ctx, line); return;
        }
    } else {
        CInfoPBRec dpb;
        FSSpec probe = spec;
        if (FsInfo(&probe, &dpb) == noErr) { reply(ctx, "550 a folder has that name"); return; }
    }

    if (type == 'APPL' || type == 'APPC' || type == 'APPD') type = 'adrp';
    if (!isDir) nIcons = TargetIcons(&target, pb.hFileInfo.ioFlFndrInfo.fdType, customIcon, icons);
    err = NewAlias(NULL, &target, &alias);
    if (!err) {
        FSpCreateResFile(&spec, creator, type, smSystemScript);
        err = ResError();
    }
    if (!err) {
        ref = FSpOpenResFile(&spec, fsRdWrPerm);
        err = ref == -1 ? ResError() : noErr;
        if (!err) {
            UseResFile(ref);
            AddResource((Handle)alias, 'alis', 0, "\p");
            err = ResError();
            if (!err) alias = NULL; /* now owned by the resource file */
            for (unsigned i = 0; !err && i < ICON_TYPES; i++)
                if (icons[i]) {
                    AddResource(icons[i], kIconTypes[i], kCustomIconResource, "\p");
                    if (ResError() == noErr) icons[i] = NULL;
                }
            CloseResFile(ref);
            UseResFile(saved);
        }
    }
    if (!err && !(err = FSpGetFInfo(&spec, &fi))) {
        fi.fdFlags = (fi.fdFlags | kIsAlias | (nIcons ? kHasCustomIcon : 0)) & ~kHasBeenInited;
        err = FSpSetFInfo(&spec, &fi);
    }
    if (alias) DisposeHandle((Handle)alias);
    for (unsigned i = 0; i < ICON_TYPES; i++) if (icons[i]) DisposeHandle(icons[i]);
    if (err) {
        FSpDelete(&spec);
        snprintf(line, sizeof line, "550 %s", FsErr(err));
        reply(ctx, line);
        return;
    }
    /* a newer modification date makes the Finder look at the folder again */
    {
        CInfoPBRec dpb;
        Str255 none;
        memset(&dpb, 0, sizeof dpb);
        dpb.dirInfo.ioNamePtr = none;
        dpb.dirInfo.ioVRefNum = spec.vRefNum;
        dpb.dirInfo.ioDrDirID = spec.parID;
        dpb.dirInfo.ioFDirIndex = -1;
        if (PBGetCatInfoSync(&dpb) == noErr) {
            unsigned long now;
            GetDateTime(&now);
            dpb.dirInfo.ioDrMdDat = now;
            dpb.dirInfo.ioDrDirID = spec.parID;
            dpb.dirInfo.ioNamePtr = NULL; /* the folder by its ID alone */
            PBSetCatInfoSync(&dpb);
        }
    }
    if (FsSpecToPath(spec.vRefNum, spec.parID, spec.name, apath)) PToC(spec.name, apath);
    FourCC(type, t);
    FourCC(creator, c);
    reply(ctx, "200-ALIAS");
    OutLine(reply, ctx, "alias=%s", apath);
    OutLine(reply, ctx, "target=%s type=%s creator=%s icon=%s", tpath, t, c, nIcons ? "custom" : "finder");
    reply(ctx, "200 End");
}

/* ------------------------------------------------------------- self-update */

OSErr AgentStartUpdate(FSSpec newSpec)
{
    /* The running file comes from the Process Manager, not from its name: after
       a crash the catalog can be older than the last update, so the agent may
       be running as "MacDbgAgent.old". */
    ProcessSerialNumber me = {0, kCurrentProcess};
    ProcessInfoRec info;
    FSSpec self, other, folder;
    Str255 canonical;
    OSErr err;
    memset(&info, 0, sizeof info);
    info.processInfoLength = sizeof info;
    info.processAppSpec = &self;
    err = GetProcessInformation(&me, &info);
    if (err) return err;
    if (EqualString(self.name, "\pMacDbgAgent.old", false, true)) memcpy(canonical, "\pMacDbgAgent", 12);
    else memcpy(canonical, self.name, self.name[0] + 1);
    if (newSpec.vRefNum != self.vRefNum || newSpec.parID != self.parID) {
        /* a leftover from an interrupted update would block the move */
        if (FSMakeFSSpec(self.vRefNum, self.parID, newSpec.name, &other) == noErr) FSpDelete(&other);
        err = FSMakeFSSpec(self.vRefNum, self.parID, "\p", &folder);
        if (!err) err = FSpCatMove(&newSpec, &folder);
        newSpec.vRefNum = self.vRefNum;
        newSpec.parID = self.parID;
        if (err) return err;
    }
    if (!EqualString(self.name, "\pMacDbgAgent.old", false, true)) {
        if (FSMakeFSSpec(self.vRefNum, self.parID, "\pMacDbgAgent.old", &other) == noErr) FSpDelete(&other);
        err = FSpRename(&self, "\pMacDbgAgent.old");
        if (err) return err;
    }
    /* a stale file under the canonical name (not running) */
    if (FSMakeFSSpec(self.vRefNum, self.parID, canonical, &other) == noErr) FSpDelete(&other);
    err = FSpRename(&newSpec, canonical);
    if (!err) err = FSMakeFSSpec(self.vRefNum, self.parID, canonical, &gUpdateSpec);
    FlushVol(NULL, self.vRefNum); /* survive a hard power-off right after */
    if (err) return err;
    LogLine("updating: restarting as new version");
    gPendingAction = 4;
    gPendingTick = TickCount() + 30;
    return noErr;
}

/* ------------------------------------------------------------- dispatcher */

static const char *kHelp[] = {
    "FORK DATA|RSRC|MACB      fork used by RETR/STOR/SIZE (MACB = MacBinary II)",
    "GETINFO path             Finder info, fork sizes, dates",
    "SETTYPE path TYPE CREA   set Finder type and creator",
    "PS                       processes (psn type creator size free active launched front name)",
    "LAUNCH path              launch an application, returns PSN",
    "QUITAPP psn|name         send the quit Apple event",
    "FRONT psn|name           bring a process to the front",
    "SHOT [path]              dump the main screen (MDSH format), returns its path",
    "MOUSE x y                move the pointer",
    "CLICK x y [ticks] [n]    click n times (button held for ticks, default 6)",
    "KEY code [char] [mods]   key down+up event (mods: cmd 256 shift 512 option 2048 ctrl 4096)",
    "KEYDOWN code / KEYUP code  hold/release (event + KeyMap)",
    "TYPE text                type text (US key codes)",
    "ALIAS target[<TAB>alias] make a Finder alias (default: on the desktop)",
    "INFO                     system information",
    "FLUSH                    flush all volumes",
    "QUIET seconds            wake up rarely (measurements)",
    "INDEXING [STOP|OFF|ON]   Sherlock's indexing: end it now, keep it off (default), allow it",
    "RESTART YES / SHUTDOWN YES",
    "UPDATE path              replace this agent with the app at path and restart it",
    "PROJECT [dir<TAB>app<TAB>name]  show/select the project folder for LaunchAPPL uploads",
    "DBG STATE|LOG|CP|MEM|VARS|GET|SET|CMD|RESULT|PROF|CLEAR  debug area of apps using the client lib",
    "BUTTON DOWN|UP  hold/release the mouse button (drags)",
    "REC START|STOP|DUMP [from]  record mouse/button/keys at 100 Hz",
    "VIDEO START [..]|STOP|STATE|STREAM|FREE  record screen and sound (docs/PROTOCOL.md)",
    "PREF key value  change a setting (MacDbgAgent Prefs)",
    "AUTOSTART [ON [path]|OFF|NOW]  launch the project app when the Mac boots",
    "TIME [SET YYYY-MM-DD HH:MM:SS]  read/set the clock (local time, 1904-2040, no control panel limit)",
    "BOOTDEV [SET device]     read/set the Open Firmware boot-device (startup disk, e.g. hd:9,\\\\:tbxi)",
    "BLESS [/Vol/Folder]      show/set the blessed System Folder of a volume (several systems on one volume)",
    "SLEEP YES                put the Mac to sleep (Wake-on-LAN tests)",
    "ACCESS                   who uses this Mac: the user's tick, reservations (docs/PROTOCOL.md)",
    "LOG [OLD] / VERSION / BEEP / EXIT",
    NULL};

static ReplyFn gLogReply;
static void LogOldLine(void *ctx, const char *text) { OutLine(gLogReply, ctx, "%s", text); }

void SiteCommand(const char *args, const char *cwd, ReplyFn reply, void *ctx, int *forkMode)
{
    char verb[16], rest[PATH_MAX_LEN + 64], path[PATH_MAX_LEN], line[160];
    int i = 0;
    while (*args == ' ') args++;
    while (*args && *args != ' ' && i < 15) verb[i++] = toupper((unsigned char)*args++);
    verb[i] = 0;
    while (*args == ' ') args++;
    snprintf(rest, sizeof rest, "%s", args);
    LogLine("SITE %s %.40s", verb, rest);

    if (!strcmp(verb, "HELP")) {
        reply(ctx, "214-MacDbgAgent SITE commands:");
        for (int k = 0; kHelp[k]; k++) OutLine(reply, ctx, "%s", kHelp[k]);
        reply(ctx, "214 End");
    } else if (!strcmp(verb, "VERSION")) {
        snprintf(line, sizeof line, "200 MacDbgAgent %s build %s PPC OpenTransport", AGENT_VERSION, AGENT_BUILD);
        reply(ctx, line);
    } else if (!strcmp(verb, "FORK")) {
        for (char *p = rest; *p; p++) *p = toupper((unsigned char)*p);
        if (!strcmp(rest, "DATA")) *forkMode = FORK_DATA;
        else if (!strcmp(rest, "RSRC")) *forkMode = FORK_RSRC;
        else if (!strcmp(rest, "MACB")) *forkMode = FORK_MACB;
        else { reply(ctx, "501 FORK DATA|RSRC|MACB"); return; }
        snprintf(line, sizeof line, "200 FORK %s", rest);
        reply(ctx, line);
    } else if (!strcmp(verb, "INFO")) {
        Info(reply, ctx);
    } else if (!strcmp(verb, "PS")) {
        Ps(reply, ctx);
    } else if (!strcmp(verb, "LAUNCH")) {
        FsJoin(cwd, rest, path);
        AgentLaunch(path, reply, ctx);
    } else if (!strcmp(verb, "QUITAPP")) {
        QuitApp(rest, reply, ctx);
    } else if (!strcmp(verb, "FRONT")) {
        ProcessSerialNumber psn;
        if (!FindProcess(rest, &psn)) reply(ctx, "550 No such process");
        else reply(ctx, SetFrontProcess(&psn) ? "550 SetFrontProcess failed" : "200 OK");
    } else if (!strcmp(verb, "SHOT")) {
        if (rest[0]) FsJoin(cwd, rest, path); else path[0] = 0;
        Shot(path, reply, ctx);
    } else if (!strcmp(verb, "MOUSE")) {
        int x, y;
        if (sscanf(rest, "%d %d", &x, &y) != 2) { reply(ctx, "501 MOUSE x y"); return; }
        MoveMouse(x, y);
        reply(ctx, "200 OK");
    } else if (!strcmp(verb, "CLICK")) {
        int x, y, ticks = 6, count = 1;
        if (sscanf(rest, "%d %d %d %d", &x, &y, &ticks, &count) < 2) { reply(ctx, "501 CLICK x y [ticks] [count]"); return; }
        if (gUpArmed) { reply(ctx, "450 previous click still running"); return; }
        MoveMouse(x, y);
        {   /* the button event takes the position the OS has applied (VBL), not ours */
            unsigned long until = TickCount() + 4;
            Point now;
            do { now = *(volatile Point *)0x830; } while ((now.h != x || now.v != y) && TickCount() < until);
        }
        gUpDevice = CursorDevice();
        gClickHoldMs = (ticks > 0 ? ticks : 1) * 1000L / 60;
        gClicksLeft = count > 1 ? (count > 5 ? 4 : count - 1) : 0;
        PressButton(1);
        ArmMouseUp(gClickHoldMs);
        reply(ctx, "200 OK");
    } else if (!strcmp(verb, "KEY")) {
        int code = 0, ch = 0, mods = 0;
        if (sscanf(rest, "%d %d %d", &code, &ch, &mods) < 1) { reply(ctx, "501 KEY code [char] [mods]"); return; }
        PostKey(keyDown, code, ch, mods);
        PostKey(keyUp, code, ch, mods);
        reply(ctx, "200 OK");
    } else if (!strcmp(verb, "KEYDOWN") || !strcmp(verb, "KEYUP")) {
        int code = 0, ch = 0, mods = 0, down = !strcmp(verb, "KEYDOWN");
        sscanf(rest, "%d %d %d", &code, &ch, &mods);
        SetKeyMapBit(code, down);
        /* modifier keys only change the KeyMap, like real hardware */
        if (code < 54 || code > 63) PostKey(down ? keyDown : keyUp, code, ch, mods);
        reply(ctx, "200 OK");
    } else if (!strcmp(verb, "TYPE")) {
        int n = strlen(rest);
        if (gTypeLen - gTypePos + n > (int)sizeof gTypeQueue) { reply(ctx, "452 Type queue full"); return; }
        memmove(gTypeQueue, gTypeQueue + gTypePos, gTypeLen - gTypePos);
        gTypeLen -= gTypePos;
        gTypePos = 0;
        memcpy(gTypeQueue + gTypeLen, rest, n);
        gTypeLen += n;
        reply(ctx, "200 OK");
    } else if (!strcmp(verb, "GETINFO")) {
        FsJoin(cwd, rest, path);
        GetInfo(path, reply, ctx);
    } else if (!strcmp(verb, "ALIAS")) {
        MakeAlias(rest, cwd, reply, ctx);
    } else if (!strcmp(verb, "SETTYPE")) {
        char joined[PATH_MAX_LEN + 16];
        char *last2 = strrchr(rest, ' ');
        if (last2) { *last2 = 0; char *last1 = strrchr(rest, ' '); *last2 = ' ';
                     if (last1) { *last1 = 0; FsJoin(cwd, rest, path); *last1 = ' ';
                                  snprintf(joined, sizeof joined, "%s%s", path, last1); SetType(joined, reply, ctx); return; } }
        reply(ctx, "501 SETTYPE path TYPE CREA");
    } else if (!strcmp(verb, "FLUSH")) {
        int n = 0;
        for (short index = 1;; index++) {
            HParamBlockRec vpb;
            memset(&vpb, 0, sizeof vpb);
            vpb.volumeParam.ioVolIndex = index;
            if (PBHGetVInfoSync(&vpb)) break;
            if (FlushVol(NULL, vpb.volumeParam.ioVRefNum) == noErr) n++;
        }
        snprintf(line, sizeof line, "200 flushed %d volume(s)", n);
        reply(ctx, line);
    } else if (!strcmp(verb, "TIME")) {
        /* The Date & Time control panel refuses recent years (Y2K-era limit), but the
           clock itself is an unsigned 32-bit count of seconds since 1904 and
           runs until 2040-02-06: SetDateTime takes those dates fine. */
        unsigned long secs;
        DateTimeRec d;
        if (!strncasecmp(rest, "SET", 3)) {
            int y, mo, da, h, mi, se;
            if (sscanf(rest + 3, " %d-%d-%d %d:%d:%d", &y, &mo, &da, &h, &mi, &se) != 6 ||
                y < 1904 || y > 2040 || mo < 1 || mo > 12 || da < 1 || da > 31 ||
                h < 0 || h > 23 || mi < 0 || mi > 59 || se < 0 || se > 59) {
                reply(ctx, "501 TIME SET YYYY-MM-DD HH:MM:SS (1904-2040)");
                return;
            }
            memset(&d, 0, sizeof d);
            d.year = y; d.month = mo; d.day = da; d.hour = h; d.minute = mi; d.second = se;
            DateToSeconds(&d, &secs);
            OSErr err = SetDateTime(secs);
            if (err) { snprintf(line, sizeof line, "550 SetDateTime error %d", err); reply(ctx, line); return; }
        }
        GetDateTime(&secs);
        SecondsToDate(secs, &d);
        snprintf(line, sizeof line, "200 %04d-%02d-%02d %02d:%02d:%02d secs=%lu", d.year, d.month, d.day,
                 d.hour, d.minute, d.second, secs);
        reply(ctx, line);
    } else if (!strcmp(verb, "BOOTDEV")) {
        /* The startup disk is the Open Firmware variable boot-device, which the
           Name Registry shows as a property of Devices:device-tree:options; the
           Startup Disk control panel sets it the same way. RegistryPropertySet
           alone changes only the copy in memory (checked on an iBook G3: the
           Mac booted the old disk); RegistryPropertySetMod with
           kRegPropertyValueIsSavedToNVRAM writes it to NVRAM. "hd:10,\\:tbxi" boots partition 10 of the internal disk (OS X
           calls it disk0s10). Refused in Classic: its device tree is not the
           Mac's (use nvram boot-device in OS X there). */
        long bbox = 0;
        if (Gestalt('bbox', &bbox) == noErr && (bbox & 1)) {
            reply(ctx, "550 running in Classic: set the startup disk from OS X (nvram boot-device)");
            return;
        }
        RegEntryID options;
        char value[256];
        RegPropertyValueSize size = 0;
        RegistryEntryIDInit(&options);
        OSStatus err = RegistryCStrEntryLookup(NULL, "Devices:device-tree:options", &options);
        if (!err && !strncasecmp(rest, "SET", 3)) {
            const char *dev = rest + 3;
            while (*dev == ' ') dev++;
            if (!*dev || strlen(dev) >= sizeof value - 1 || strchr(dev, ' ')) {
                RegistryEntryIDDispose(&options);
                reply(ctx, "501 BOOTDEV SET device (no spaces), e.g. hd:9,\\\\:tbxi");
                return;
            }
            err = RegistryPropertySet(&options, "boot-device", dev, strlen(dev) + 1);
            if (!err) {
                /* Set alone only changes the copy in memory; marking the property
                   non-volatile (again) is what writes it through to NVRAM. */
                RegPropertyModifiers mods = 0;
                RegistryPropertyGetMod(&options, "boot-device", &mods);
                err = RegistryPropertySetMod(&options, "boot-device", mods | kRegPropertyValueIsSavedToNVRAM);
                LogLine("boot-device modifiers 0x%lx -> NVRAM (%ld)", (unsigned long)mods, (long)err);
            }
            if (err) {
                RegistryEntryIDDispose(&options);
                snprintf(line, sizeof line, "550 RegistryPropertySet error %ld", (long)err);
                reply(ctx, line);
                return;
            }
            LogLine("boot-device set to %s", dev);
        }
        if (!err) err = RegistryPropertyGetSize(&options, "boot-device", &size);
        if (!err && size >= sizeof value) err = -1;
        if (!err) err = RegistryPropertyGet(&options, "boot-device", value, &size);
        RegistryEntryIDDispose(&options);
        if (err) {
            snprintf(line, sizeof line, "550 boot-device not readable (%ld)", (long)err);
        } else {
            value[size] = 0;
            snprintf(line, sizeof line, "200 %s", value);
        }
        reply(ctx, line);
    } else if (!strcmp(verb, "BLESS")) {
        /* The blessed folder of a volume (Finder info word 0, mirrored in word
           3 like bless(8) does for OS 9 folders) is the System Folder that
           volume boots; Open Firmware looks there for the tbxi file. With 8.6
           and 9.x on one volume, blessing the other folder (and restarting)
           switches systems - what System Picker does. Without a path: the
           blessed folder of the startup volume. */
        long bbox = 0;
        if (Gestalt('bbox', &bbox) == noErr && (bbox & 1)) {
            reply(ctx, "550 running in Classic: bless from OS X (bless -folder9)");
            return;
        }
        HParamBlockRec vpb;
        short vRef = 0;
        long dirID = 0;
        if (rest[0]) {
            FSSpec spec, sys;
            int isRoot, isDir = 0;
            FInfo fi;
            FsJoin(cwd, rest, path);
            if (FsSpec(path, &spec, &isRoot) || isRoot || FsDirID(&spec, &dirID, &isDir) || !isDir) {
                reply(ctx, "550 not a folder");
                return;
            }
            if (FSMakeFSSpec(spec.vRefNum, dirID, "\pSystem", &sys) || FSpGetFInfo(&sys, &fi) ||
                fi.fdType != 'zsys') {
                reply(ctx, "550 no System file (type zsys) in that folder");
                return;
            }
            vRef = spec.vRefNum;
        } else {
            FindFolder(kOnSystemDisk, kSystemFolderType, kDontCreateFolder, &vRef, &dirID);
            dirID = 0; /* only show */
        }
        memset(&vpb, 0, sizeof vpb);
        vpb.volumeParam.ioVRefNum = vRef;
        OSErr err = PBHGetVInfoSync(&vpb);
        if (!err && dirID) {
            vpb.volumeParam.ioVFndrInfo[0] = dirID;
            vpb.volumeParam.ioVFndrInfo[3] = dirID;
            vpb.volumeParam.ioNamePtr = NULL;
            err = PBSetVInfoSync(&vpb);
            if (!err) err = FlushVol(NULL, vRef);
            if (!err) err = PBHGetVInfoSync(&vpb);
            if (!err) LogLine("blessed folder %ld on volume %d", dirID, vRef);
        }
        if (err) {
            snprintf(line, sizeof line, "550 volume info error %d", err);
        } else {
            char blessed[PATH_MAX_LEN];
            long b = vpb.volumeParam.ioVFndrInfo[0];
            if (!b || FsSpecToPath(vRef, b, "\p", blessed)) strcpy(blessed, "(none)");
            snprintf(line, sizeof line, "200 %s dirID=%ld", blessed, b);
        }
        reply(ctx, line);
    } else if (!strcmp(verb, "SLEEP")) {
        if (strcmp(rest, "YES")) { reply(ctx, "501 SLEEP YES"); return; }
        long bbox = 0;
        if (Gestalt('bbox', &bbox) == noErr && (bbox & 1)) {
            reply(ctx, "550 running in Classic: sleep from OS X");
            return;
        }
        gPendingAction = 5; /* after the reply went out */
        gPendingTick = TickCount() + 60;
        reply(ctx, "200 sleeping in 1 s");
    } else if (!strcmp(verb, "QUIET")) {
        long secs = atol(rest);
        gQuietUntil = TickCount() + (unsigned long)(secs > 0 ? secs : 0) * 60;
        snprintf(line, sizeof line, "200 quiet for %ld s", secs);
        reply(ctx, line);
    } else if (!strcmp(verb, "INDEXING")) {
        IndexingCommand(rest, reply, ctx);
    } else if (!strcmp(verb, "RESTART") || !strcmp(verb, "SHUTDOWN")) {
        if (strcmp(rest, "YES")) { reply(ctx, "501 add YES to confirm"); return; }
        gPendingAction = !strcmp(verb, "RESTART") ? 1 : 2;
        gPendingTick = TickCount() + 60;
        reply(ctx, "200 in 1 s");
    } else if (!strcmp(verb, "EXIT")) {
        gPendingAction = 3;
        gPendingTick = TickCount() + 30;
        reply(ctx, "200 agent quits");
    } else if (!strcmp(verb, "UPDATE")) {
        FSSpec newSpec;
        int isRoot;
        FsJoin(cwd, rest, path);
        OSErr err = FsSpec(path, &newSpec, &isRoot);
        if (isRoot) err = bdNamErr;
        if (!err) err = AgentStartUpdate(newSpec);
        if (err) { snprintf(line, sizeof line, "550 update failed: %s (%d)", FsErr(err), err); reply(ctx, line); return; }
        reply(ctx, "200 restarting with the new agent (old copy: MacDbgAgent.old)");
    } else if (!strcmp(verb, "BUTTON")) {
        /* BUTTON DOWN|UP: hold/release for drags (MOUSE moves in between) */
        int down = !strcasecmp(rest, "DOWN");
        if (!down && strcasecmp(rest, "UP")) { reply(ctx, "501 BUTTON DOWN|UP"); return; }
        gUpDevice = CursorDevice();
        PressButton(down);
        reply(ctx, "200 OK");
    } else if (!strcmp(verb, "DBG") || !strcmp(verb, "REC")) {
        DbgCommand(verb, rest, reply, ctx);
    } else if (!strcmp(verb, "VIDEO")) {
        VideoCommand(rest, reply, ctx);
    } else if (!strcmp(verb, "AUTOSTART")) {
        /* AUTOSTART [ON [path]|OFF|NOW]: launch an app when the Mac boots
           (path default: project_dir/project_app) */
        if (!strncasecmp(rest, "ON", 2) && (!rest[2] || rest[2] == ' ')) {
            SetPref("autostart_path", rest[2] ? rest + 3 : "");
            SetPref("autostart", "1");
        } else if (!strcasecmp(rest, "OFF")) {
            SetPref("autostart", "0");
        } else if (!strcasecmp(rest, "NOW")) {
            if (!AutostartPath()[0]) { reply(ctx, "550 no autostart path and no project app"); return; }
            AgentLaunch(AutostartPath(), reply, ctx);
            return;
        } else if (rest[0]) {
            reply(ctx, "501 AUTOSTART [ON [path]|OFF|NOW]");
            return;
        }
        snprintf(line, sizeof line, "200 autostart=%s delay=%ld path=%s", gPrefs.autostart ? "on" : "off",
                 gPrefs.autostartDelay, AutostartPath()[0] ? AutostartPath() : "-");
        reply(ctx, line);
    } else if (!strcmp(verb, "PREF")) {
        char key[32] = "", *value = strchr(rest, ' ');
        snprintf(key, sizeof key, "%.*s", value ? (int)(value - rest) : (int)strlen(rest), rest);
        if (!value || !SetPref(key, value + 1)) {
            reply(ctx, "501 PREF pasv_low|pasv_high|password|idle_sleep|launchappl_port|launchappl_takeover|autostart|autostart_delay|autostart_path|keep_awake|stop_indexing value");
        } else {
            snprintf(line, sizeof line, "200 %s set (port changes need a restart)", key);
            reply(ctx, line);
        }
    } else if (!strcmp(verb, "PROJECT")) {
        /* PROJECT                      -> show
           PROJECT dir|- [app] [name]   -> select (dir "-" = agent folder) */
        if (rest[0]) {
            char dir[PATH_MAX_LEN] = "", app[64] = "", name[64] = "";
            char *p = rest, *tok[3] = {dir, app, name};
            size_t sizes[3] = {sizeof dir, sizeof app, sizeof name};
            for (int k = 0; k < 3 && *p; k++) { /* fields separated by TAB (paths have spaces) */
                char *tab = strchr(p, '\t');
                size_t n = tab ? (size_t)(tab - p) : strlen(p);
                if (n >= sizes[k]) n = sizes[k] - 1;
                memcpy(tok[k], p, n);
                tok[k][n] = 0;
                p = tab ? tab + 1 : p + strlen(p);
            }
            if (strcmp(dir, "-")) {
                FSSpec spec;
                int isRoot, isDir;
                long dirID;
                FsJoin(cwd, dir, path);
                OSErr err = FsSpec(path, &spec, &isRoot);
                if (!err && !isRoot) err = FsDirID(&spec, &dirID, &isDir);
                if (!err && !isRoot && !isDir) err = dirNFErr;
                if (err || isRoot) { snprintf(line, sizeof line, "550 %s", FsErr(isRoot ? bdNamErr : err)); reply(ctx, line); return; }
                strcpy(gPrefs.projectDir, path);
            } else {
                gPrefs.projectDir[0] = 0;
            }
            snprintf(gPrefs.projectApp, sizeof gPrefs.projectApp, "%s", app);
            snprintf(gPrefs.projectName, sizeof gPrefs.projectName, "%s", name);
            SavePrefs();
            LogLine("project %s: %s", name[0] ? name : "-", gPrefs.projectDir[0] ? gPrefs.projectDir : "(agent folder)");
            StatusDirty();
        }
        reply(ctx, "200-PROJECT");
        OutLine(reply, ctx, "name=%s", gPrefs.projectName);
        OutLine(reply, ctx, "dir=%s", gPrefs.projectDir[0] ? gPrefs.projectDir : "(agent folder)");
        OutLine(reply, ctx, "app=%s", gPrefs.projectApp[0] ? gPrefs.projectApp : "Retro68App");
        OutLine(reply, ctx, "launchappl_port=%u %s", gPrefs.launchapplPort, LaunchStatus());
        reply(ctx, "200 End");
    } else if (!strcmp(verb, "LOG")) {
        reply(ctx, "200-LOG");
        if (!strcmp(rest, "OLD") || !strcmp(rest, "old")) {
            gLogReply = reply;
            if (!LogOld(LogOldLine, ctx)) OutLine(reply, ctx, "(no log of an earlier run)");
        } else
            for (int k = 0; k < LogCount(); k++) OutLine(reply, ctx, "%s", LogGet(k));
        reply(ctx, "200 End");
    } else if (!strcmp(verb, "BEEP")) {
        SysBeep(10);
        reply(ctx, "200 OK");
    } else {
        snprintf(line, sizeof line, "502 SITE %s unknown (SITE HELP)", verb);
        reply(ctx, line);
    }
}
