/* Retro68 LaunchAPPL protocol (TCP, default port 1984), compatible with
   `LaunchAPPL -e tcp` and macdbg's native client - but the app is written
   into the selected project's folder (SITE PROJECT) under the project's app
   name, so the game finds its data beside it. No LaunchAPPLServer copies per
   project, and a client that disconnects early never blocks the port.

   client: u8 cmd (1 launch, 2 upgrade) | type | creator | u32 data | u32 rsrc | data | rsrc
   server: u32 result | if 0: u32 size | contents of "out" */
#include "agent.h"
#include <string.h>
#include <stdio.h>
#include <Events.h>
#include <Memory.h>
#include <Script.h>

typedef enum { L_IDLE, L_HEADER, L_DATA, L_RSRC, L_RUN, L_RESPOND, L_CLOSING } LState;

static EndpointRef gListen = kOTInvalidEndpointRef;
static EndpointRef gConn = kOTInvalidEndpointRef;
static LState gState = L_IDLE;
static unsigned char gHdr[17];
static int gHdrLen;
static int gCmd;
static unsigned long gDataLen, gRsrcLen, gRemain;
static short gRef;
static OSErr gWriteErr;
static FSSpec gApp, gOut;
static ProcessSerialNumber gPSN;
static unsigned long gNextTry, gNextPoll, gCloseTick, gStarted;
static int gFailures;
static Handle gReply;
static long gReplyPos;
static char gStatus[80] = "off";

const char *LaunchStatus(void) { return gStatus; }

/* 1 = transferring (agent should not sleep), 2 = app running, 0 = idle */
int LaunchBusy(void)
{
    if (gState == L_HEADER || gState == L_DATA || gState == L_RSRC || gState == L_RESPOND) return 1;
    return gState == L_RUN ? 2 : 0;
}

static void SetStatus(const char *s)
{
    snprintf(gStatus, sizeof gStatus, "%s", s);
    StatusDirty();
}

static void CloseConn(void)
{
    if (gRef) { FSClose(gRef); gRef = 0; }
    NetCloseEp(&gConn);
    if (gReply) { DisposeHandle(gReply); gReply = NULL; }
    if (gState != L_RUN) gState = L_IDLE;
    char s[40];
    sprintf(s, "listening :%u", gPrefs.launchapplPort);
    if (gState == L_IDLE) SetStatus(s);
}

static void Respond(unsigned long result, Handle out)
{
    unsigned long size = out ? GetHandleSize(out) : 0;
    gReply = NewHandle(0);
    AppendHandle(gReply, (const char *)&result, 4);
    if (result == 0) {
        AppendHandle(gReply, (const char *)&size, 4);
        if (size) { HLock(out); AppendHandle(gReply, *out, size); HUnlock(out); }
    }
    gReplyPos = 0;
    gState = L_RESPOND;
}

/* Folder for uploads: the project's folder, else the agent's own. */
static OSErr TargetSpec(ConstStr255Param name, FSSpec *spec)
{
    if (gCmd == 2 || !gPrefs.projectDir[0])
        return FSMakeFSSpec(gAppVRef, gAppDirID, name, spec);
    char path[PATH_MAX_LEN + 64], cname[64];
    int isRoot;
    PToC(name, cname);
    snprintf(path, sizeof path, "%s/%s", gPrefs.projectDir, cname);
    return FsSpec(path, spec, &isRoot);
}

static void HeaderDone(void)
{
    OSType type, creator;
    Str255 name;
    OSErr err;
    gCmd = gHdr[0];
    memcpy(&type, gHdr + 1, 4);
    memcpy(&creator, gHdr + 5, 4);
    memcpy(&gDataLen, gHdr + 9, 4);
    memcpy(&gRsrcLen, gHdr + 13, 4);
    if (gCmd == 2) CToP("MacDbgAgent update", name);
    else CToP(gPrefs.projectApp[0] ? gPrefs.projectApp : "Retro68App", name);
    gWriteErr = TargetSpec(name, &gApp);
    if (gWriteErr == fnfErr) gWriteErr = noErr;
    if (!gWriteErr) {
        FSpDelete(&gApp); /* fBsyErr if that app is still running */
        gWriteErr = FSpCreate(&gApp, creator, type, smSystemScript);
    }
    if (!gWriteErr) gWriteErr = FSpOpenDF(&gApp, fsRdWrPerm, &gRef);
    if (gCmd == 1) {
        err = TargetSpec("\pout", &gOut);
        if (err == noErr || err == fnfErr) {
            FSpDelete(&gOut);
            FSpCreate(&gOut, 'ttxt', 'TEXT', smSystemScript);
        }
    }
    {
        char cname[64];
        PToC(name, cname);
        LogLine("LaunchAPPL: receiving %s (%lu KB)%s", cname, (gDataLen + gRsrcLen + 1023) / 1024,
                gWriteErr ? " - cannot write it" : "");
    }
    SetStatus("receiving");
    gRemain = gDataLen;
    gState = L_DATA;
}

static void ForkDone(void)
{
    if (gRef) { FSClose(gRef); gRef = 0; }
    if (gState == L_DATA) {
        gState = L_RSRC;
        gRemain = gRsrcLen;
        if (!gWriteErr && gRsrcLen) gWriteErr = FSpOpenRF(&gApp, fsRdWrPerm, &gRef);
        if (gRsrcLen) return;
    }
    /* everything received */
    if (gWriteErr) {
        LogLine("LaunchAPPL: write failed (%d: %s)", gWriteErr, FsErr(gWriteErr));
        Respond(1, NULL);
        return;
    }
    if (gCmd == 2) {
        OSType creator;
        memcpy(&creator, gHdr + 5, 4);
        if (creator != AGENT_CREATOR) { LogLine("LaunchAPPL: upgrade refused (not MacDbgAgent)"); Respond(1, NULL); return; }
        Respond(0, NULL);
        AgentStartUpdate(gApp);
        return;
    }
    LaunchParamBlockRec lp;
    memset(&lp, 0, sizeof lp);
    lp.launchBlockID = extendedBlock;
    lp.launchEPBLength = extendedBlockLen;
    lp.launchControlFlags = launchContinue | launchNoFileFlags;
    lp.launchAppSpec = &gApp;
    OSErr err = LaunchApplication(&lp);
    if (err) {
        LogLine("LaunchAPPL: LaunchApplication failed (%d)", err);
        Respond(1, NULL);
        return;
    }
    gPSN = lp.launchProcessSN;
    {
        char cname[64];
        PToC(gApp.name, cname);
        DbgWatch(&gPSN, cname);
    }
    gStarted = TickCount();
    gNextPoll = TickCount() + 30;
    gState = L_RUN;
    SetStatus("app running");
    LogLine("LaunchAPPL: running, PSN %lu.%lu", gPSN.highLongOfPSN, gPSN.lowLongOfPSN);
}

static void Consume(const unsigned char *p, long n)
{
    while (n > 0) {
        if (gState == L_HEADER) {
            long take = 17 - gHdrLen;
            if (take > n) take = n;
            memcpy(gHdr + gHdrLen, p, take);
            gHdrLen += take; p += take; n -= take;
            if (gHdrLen == 17) {
                if (gHdr[0] != 1 && gHdr[0] != 2) { LogLine("LaunchAPPL: bad command %d", gHdr[0]); CloseConn(); return; }
                HeaderDone();
                if (gRemain == 0) ForkDone();
                if (gState == L_RSRC && gRemain == 0) ForkDone();
            }
        } else if (gState == L_DATA || gState == L_RSRC) {
            long take = (unsigned long)n < gRemain ? n : (long)gRemain;
            if (!gWriteErr && gRef) {
                long count = take;
                gWriteErr = FSWrite(gRef, &count, p);
            }
            gRemain -= take; p += take; n -= take;
            if (gRemain == 0) {
                ForkDone();
                if (gState == L_RSRC && gRemain == 0) ForkDone();
            }
        } else {
            return; /* nothing more expected from the client */
        }
    }
}

static int PeerGone(void)
{
    OTResult ev = OTLook(gConn);
    if (ev == T_DISCONNECT) { OTRcvDisconnect(gConn, NULL); return 1; }
    if (ev == T_ORDREL) { OTRcvOrderlyDisconnect(gConn); return 1; }
    return 0;
}

static void FinishRun(void)
{
    Handle out = NewHandle(0);
    short ref;
    if (FSpOpenDF(&gOut, fsRdPerm, &ref) == noErr) {
        long size = 0;
        GetEOF(ref, &size);
        if (size > 512 * 1024) size = 512 * 1024;
        SetHandleSize(out, size);
        if (MemError() == noErr) { HLock(out); FSRead(ref, &size, *out); HUnlock(out); }
        FSClose(ref);
    }
    unsigned long secs = (TickCount() - gStarted) / 60;
    LogLine("LaunchAPPL: app quit after %lu s", secs);
    if (gConn == kOTInvalidEndpointRef) { /* client left early: nothing to report to */
        DisposeHandle(out);
        gState = L_IDLE;
        CloseConn();
        return;
    }
    Respond(0, out);
    DisposeHandle(out);
}

/* launchappl_takeover=1: ask a running LaunchAPPLServer (creator R68L)
   to quit so the agent gets the port. */
static int TakeOver(void)
{
    ProcessSerialNumber psn = {0, kNoProcess};
    while (GetNextProcess(&psn) == noErr) {
        ProcessInfoRec info;
        memset(&info, 0, sizeof info);
        info.processInfoLength = sizeof info;
        if (GetProcessInformation(&psn, &info) == noErr && info.processSignature == 'R68L') {
            LogLine("LaunchAPPL: asking LaunchAPPLServer to quit (takeover)");
            return AgentQuitProcess(&psn) == noErr;
        }
    }
    return 0;
}

void LaunchIdle(void)
{
    if (!gPrefs.launchapplPort) { if (strcmp(gStatus, "off")) SetStatus("off"); return; }
    if (gListen == kOTInvalidEndpointRef) {
        if (TickCount() < gNextTry) return;
        OSStatus err;
        gListen = NetOpenListener(&err);
        if (!err) err = NetBindPort(gListen, gPrefs.launchapplPort, 1);
        if (err) {
            NetCloseEp(&gListen);
            gNextTry = TickCount() + 600;
            if (gPrefs.launchapplTakeover && TakeOver()) gNextTry = TickCount() + 180;
            if (gFailures++ % 30 == 0) LogLine("LaunchAPPL port %u busy (LaunchAPPLServer running?)", gPrefs.launchapplPort);
            SetStatus("port busy");
            return;
        }
        char s[40];
        sprintf(s, "listening :%u", gPrefs.launchapplPort);
        SetStatus(s);
        LogLine("LaunchAPPL listener on port %u", gPrefs.launchapplPort);
    }
    int waits = NetIncoming(gListen);
    if (waits < 0) { NetCloseEp(&gListen); return; } /* opened again next time */
    if (waits) {
        if (gConn != kOTInvalidEndpointRef || gState == L_RUN || AccessUserHas()) {
            TCall call;
            memset(&call, 0, sizeof call);
            if (OTListen(gListen, &call) == noErr) OTSndDisconnect(gListen, &call);
            LogLine("LaunchAPPL: %s, refused a connection", AccessUserHas() ? "in use by the user" : "busy");
        } else {
            gConn = NetAcceptOn(gListen, NULL, NULL);
            if (gConn != kOTInvalidEndpointRef) {
                gState = L_HEADER;
                gHdrLen = 0;
                gWriteErr = noErr;
            }
        }
    }
    if (gState == L_RUN) {
        if (gConn != kOTInvalidEndpointRef && PeerGone()) {
            LogLine("LaunchAPPL: client left; app keeps running");
            NetCloseEp(&gConn);
        }
        if (TickCount() >= gNextPoll) {
            ProcessInfoRec info;
            memset(&info, 0, sizeof info);
            info.processInfoLength = sizeof info;
            gNextPoll = TickCount() + 30;
            if (GetProcessInformation(&gPSN, &info) != noErr) FinishRun();
        }
        return;
    }
    if (gConn == kOTInvalidEndpointRef) return;
    if (AccessUserHas() && (gState == L_HEADER || gState == L_DATA || gState == L_RSRC)) {
        LogLine("LaunchAPPL: in use by the user, upload dropped");
        gState = L_IDLE;
        CloseConn();
        return;
    }
    if (gState == L_HEADER || gState == L_DATA || gState == L_RSRC) {
        static unsigned char buf[16384];
        for (int rounds = 0; rounds < 8 && (gState == L_HEADER || gState == L_DATA || gState == L_RSRC); rounds++) {
            OTFlags flags = 0;
            OTResult n = OTRcv(gConn, buf, sizeof buf, &flags);
            if (n > 0) { Consume(buf, n); continue; }
            if (n == kOTLookErr && PeerGone()) { LogLine("LaunchAPPL: client left during upload"); CloseConn(); }
            break;
        }
    }
    if (gState == L_RESPOND && gReply) {
        long size = GetHandleSize(gReply);
        while (gReplyPos < size) {
            HLock(gReply);
            OTResult n = OTSnd(gConn, *gReply + gReplyPos, size - gReplyPos, 0);
            HUnlock(gReply);
            if (n <= 0) {
                if (n != kOTFlowErr && PeerGone()) { CloseConn(); return; }
                return;
            }
            gReplyPos += n;
        }
        OTSndOrderlyDisconnect(gConn);
        DisposeHandle(gReply);
        gReply = NULL;
        gState = L_CLOSING;
        gCloseTick = TickCount();
    }
    if (gState == L_CLOSING) {
        if (PeerGone() || TickCount() - gCloseTick > 600) { gState = L_IDLE; CloseConn(); }
    }
}

void LaunchShutdown(void)
{
    if (gRef) { FSClose(gRef); gRef = 0; }
    NetCloseEp(&gConn);
    NetCloseEp(&gListen);
}
