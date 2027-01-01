/* Open Transport FTP server: one control listener, up to MAX_SESSIONS
   sessions, passive data connections on a fixed port range. Every endpoint
   is synchronous + non-blocking and polled from the event loop; nothing
   here blocks on a peer (LaunchAPPLServer's blocking Snd is what hangs it). */
#include "agent.h"
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <ctype.h>
#include <Events.h>
#include <Memory.h>
#include <Errors.h>
#include <Script.h>
#include <TextUtils.h>
#include <Finder.h>

typedef enum { SEG_MEM, SEG_FILE, SEG_ZERO, SEG_VIDEO } SegKind;
typedef struct { SegKind kind; short ref; long remaining; Handle mem; long memPos; } Seg;

typedef struct {
    int used;
    EndpointRef ctrl;
    InetHost localIP;
    InetHost peerIP;
    char in[IN_SIZE];
    int inLen;
    char out[OUT_SIZE];
    int outLen;
    int closeAfterFlush;
    unsigned long lastActivity;

    int gotUser, loggedIn;
    int isUser;            /* SITE ACCESS USER: the tick does not concern it */
    int quiet;             /* only asked who uses the Mac so far: not in the log */
    char stopped[80];      /* the answer to everything, once the user stopped it */
    char cwd[PATH_MAX_LEN];
    int fork;
    long rest;
    char renameFrom[PATH_MAX_LEN];

    EndpointRef pasvEp;
    unsigned short pasvPort;
    EndpointRef dataEp;
    int dataConnected;
    int dataClosing;
    unsigned long dataCloseTick;

    int xfer; /* 0 none, 1 send, 2 receive */
    Seg segs[6];
    int segCount, segIndex;
    unsigned char buf[XFER_SIZE];
    long bufLen, bufPos;
    long xferBytes;
    unsigned long xferStart;
    char xferName[64];

    /* receive side */
    short recvRef;
    int recvMacb;          /* MacBinary decode state, 0 = plain */
    unsigned char hdr[128];
    int hdrLen;
    long mbData, mbRsrc, mbSkip, mbRemain;
    FSSpec recvSpec;
    FInfo mbFInfo;
    unsigned long mbCreated, mbModified;
} Session;

static Session gSessions[MAX_SESSIONS];
static EndpointRef gListener = kOTInvalidEndpointRef;
static unsigned short gNextPasv;
static InetHost gLocalIP;
int gTransferring;

static void Reply(Session *s, const char *text);
static void CloseData(Session *s);
static void FinishTransfer(Session *s, const char *reply);

/* ------------------------------------------------------------------ helpers */

EndpointRef NetOpenTCP(OSStatus *err)
{
    EndpointRef ep = OTOpenEndpoint(OTCreateConfiguration(kTCPName), 0, NULL, err);
    if (*err != noErr) return kOTInvalidEndpointRef;
    OTSetSynchronous(ep);
    OTSetNonBlocking(ep);
    return ep;
}

/* For listeners: the tilisten module hands over one connection at a time.
   Without it a second one arriving during OTAccept makes that fail with
   kOTLookErr. */
EndpointRef NetOpenListener(OSStatus *err)
{
    EndpointRef ep = OTOpenEndpoint(OTCreateConfiguration("tilisten,tcp"), 0, NULL, err);
    if (*err != noErr) return NetOpenTCP(err);
    OTSetSynchronous(ep);
    OTSetNonBlocking(ep);
    return ep;
}

/* A client that gave up before it was accepted leaves a T_DISCONNECT, which
   hides every later T_LISTEN until it is received. */
int NetIncoming(EndpointRef listener)
{
    for (int i = 0; i < 16; i++) {
        OTResult ev = OTLook(listener);
        if (ev == T_LISTEN) return 1;
        if (ev == 0) return 0;
        if (ev != T_DISCONNECT || OTRcvDisconnect(listener, NULL) != noErr) return -1;
    }
    return 0;
}

OSStatus NetBindPort(EndpointRef ep, unsigned short port, OTQLen qlen)
{
    InetAddress addr, ret;
    TBind req, retBind;
    OTInitInetAddress(&addr, port, 0);
    memset(&req, 0, sizeof req);
    memset(&retBind, 0, sizeof retBind);
    req.addr.len = sizeof addr;
    req.addr.buf = (UInt8 *)&addr;
    req.qlen = qlen;
    retBind.addr.maxlen = sizeof ret;
    retBind.addr.buf = (UInt8 *)&ret;
    OSStatus err = OTBind(ep, &req, &retBind);
    if (err == noErr && port != 0 && ret.fPort != port) {
        OTUnbind(ep);
        return kOTAddressBusyErr; /* OT picked another port: ours is taken */
    }
    return err;
}

void NetCloseEp(EndpointRef *ep)
{
    if (*ep == kOTInvalidEndpointRef) return;
    OTSetNonBlocking(*ep);
    OTResult state = OTGetEndpointState(*ep);
    if (state == T_DATAXFER || state == T_OUTREL || state == T_INREL)
        OTSndDisconnect(*ep, NULL);
    if (state != T_UNBND) OTUnbind(*ep);
    OTCloseProvider(*ep);
    *ep = kOTInvalidEndpointRef;
}

/* Accepts a pending connection on `listener` into a new endpoint. */
EndpointRef NetAcceptOn(EndpointRef listener, InetHost *peer, InetHost *local)
{
    TCall call;
    InetAddress caddr;
    OSStatus err;
    memset(&call, 0, sizeof call);
    call.addr.maxlen = sizeof caddr;
    call.addr.buf = (UInt8 *)&caddr;
    err = OTListen(listener, &call);
    if (err != noErr) return kOTInvalidEndpointRef;
    EndpointRef ep = OTOpenEndpoint(OTCreateConfiguration(kTCPName), 0, NULL, &err);
    if (err != noErr) { OTSndDisconnect(listener, &call); return kOTInvalidEndpointRef; }
    OTSetSynchronous(ep);
    OTSetBlocking(ep);
    OTSetBlocking(listener);
    err = OTAccept(listener, ep, &call);
    OTSetNonBlocking(listener);
    if (err != noErr) {
        /* Gone already, or still in the queue: there it would take a place for
           good, and after qlen of them nobody gets through any more. */
        if (err == kOTLookErr && OTLook(listener) == T_DISCONNECT) OTRcvDisconnect(listener, NULL);
        else OTSndDisconnect(listener, &call);
        OTCloseProvider(ep);
        return kOTInvalidEndpointRef;
    }
    OTSetNonBlocking(ep);
    if (peer) *peer = caddr.fHost;
    if (local) {
        InetAddress bound;
        TBind b;
        memset(&b, 0, sizeof b);
        b.addr.maxlen = sizeof bound;
        b.addr.buf = (UInt8 *)&bound;
        *local = 0;
        if (OTGetProtAddress(ep, &b, NULL) == noErr) *local = bound.fHost;
    }
    return ep;
}

void NetIPString(InetHost ip, char *out)
{
    sprintf(out, "%lu.%lu.%lu.%lu", (ip >> 24) & 255, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255);
}

unsigned long NetLocalIP(void) { return gLocalIP; }

int NetSessionCount(void)
{
    int n = 0;
    for (int i = 0; i < MAX_SESSIONS; i++) n += gSessions[i].used;
    return n;
}

/* ------------------------------------------------------------------- setup */

static unsigned long gNextListenTry;
static int gListenFailures;

/* Opens the control listener; retried from NetIdle while the port is busy
   (an older agent still quitting, or a port in TIME_WAIT). */
static OSStatus OpenListener(void)
{
    OSStatus err;
    gListener = NetOpenListener(&err);
    if (err) return err;
    err = NetBindPort(gListener, gPrefs.port, 4);
    if (err) {
        NetCloseEp(&gListener);
        if (gListenFailures++ % 15 == 0) LogLine("port %u busy (%ld), retrying", gPrefs.port, (long)err);
        gNextListenTry = TickCount() + 120;
        return err;
    }
    {
        InetInterfaceInfo info;
        if (OTInetGetInterfaceInfo(&info, kDefaultInetInterface) == noErr) gLocalIP = info.fAddress;
    }
    char ip[20];
    NetIPString(gLocalIP, ip);
    LogKeep("listening on %s:%u (passive %u-%u)", ip, gPrefs.port, gPrefs.pasvLow, gPrefs.pasvHigh);
    StatusDirty();
    return noErr;
}

OSStatus NetInit(void)
{
    OSStatus err = InitOpenTransport();
    if (err) { LogLine("InitOpenTransport failed (%ld)", (long)err); return err; }
    gNextPasv = gPrefs.pasvLow;
    OpenListener();
    return noErr;
}

static void CloseSession(Session *s, const char *why)
{
    if (s->xfer) FinishTransfer(s, NULL);
    CloseData(s);
    NetCloseEp(&s->pasvEp);
    NetCloseEp(&s->ctrl);
    char ip[20];
    NetIPString(s->peerIP, ip);
    if (!s->quiet) LogLine("session %s closed (%s)", ip, why);
    s->used = 0;
    StatusDirty();
}

void NetShutdown(void)
{
    for (int i = 0; i < MAX_SESSIONS; i++)
        if (gSessions[i].used) CloseSession(&gSessions[i], "agent quits");
    NetCloseEp(&gListener);
    CloseOpenTransport();
}

/* --------------------------------------------------------- control output */

static void FlushOut(Session *s)
{
    while (s->outLen > 0) {
        OTResult n = OTSnd(s->ctrl, s->out, s->outLen, 0);
        if (n <= 0) {
            if (n == kOTLookErr) {
                OTResult ev = OTLook(s->ctrl);
                if (ev == T_DISCONNECT || ev == T_ORDREL) { s->closeAfterFlush = 1; s->outLen = 0; }
            }
            return; /* flow control: try again next idle */
        }
        memmove(s->out, s->out + n, s->outLen - n);
        s->outLen -= n;
    }
}

static void Reply(Session *s, const char *text)
{
    size_t len = strlen(text);
    if (s->outLen + len + 2 > OUT_SIZE) {
        FlushOut(s);
        if (s->outLen + len + 2 > OUT_SIZE) len = OUT_SIZE - s->outLen - 2;
    }
    memcpy(s->out + s->outLen, text, len);
    s->outLen += len;
    s->out[s->outLen++] = '\r';
    s->out[s->outLen++] = '\n';
    FlushOut(s);
}

static void ReplyFnAdapter(void *ctx, const char *text) { Reply((Session *)ctx, text); }

static void Replyf(Session *s, const char *fmt, const char *arg)
{
    char line[400];
    snprintf(line, sizeof line, fmt, arg);
    Reply(s, line);
}

/* ------------------------------------------------------------ data channel */

static void CloseData(Session *s)
{
    NetCloseEp(&s->dataEp);
    s->dataConnected = 0;
    s->dataClosing = 0;
}

static void CloseSegs(Session *s)
{
    for (int i = 0; i < s->segCount; i++) {
        if (s->segs[i].kind == SEG_FILE && s->segs[i].ref) FSClose(s->segs[i].ref);
        if (s->segs[i].kind == SEG_MEM && s->segs[i].mem) DisposeHandle(s->segs[i].mem);
        s->segs[i].ref = 0;
        s->segs[i].mem = NULL;
    }
    s->segCount = s->segIndex = 0;
}

static void FinishTransfer(Session *s, const char *reply)
{
    CloseSegs(s);
    if (s->recvRef) { FSClose(s->recvRef); s->recvRef = 0; }
    if (s->xfer == 2 && s->recvMacb && reply && reply[0] == '2') {
        CInfoPBRec pb;
        if (FsInfo(&s->recvSpec, &pb) == noErr) {
            pb.hFileInfo.ioDirID = s->recvSpec.parID;
            pb.hFileInfo.ioFDirIndex = 0;
            pb.hFileInfo.ioFlFndrInfo = s->mbFInfo;
            if (s->mbCreated) pb.hFileInfo.ioFlCrDat = s->mbCreated;
            if (s->mbModified) pb.hFileInfo.ioFlMdDat = s->mbModified;
            PBSetCatInfoSync(&pb);
        }
    }
    if (s->xferBytes || reply) {
        unsigned long ticks = TickCount() - s->xferStart;
        LogLine("%s %s %ld bytes, %lu.%lu s", s->xfer == 1 ? "sent" : "received", s->xferName,
                s->xferBytes, ticks / 60, (ticks % 60) / 6);
    }
    s->xfer = 0;
    s->recvMacb = 0;
    s->bufLen = s->bufPos = 0;
    if (reply) Reply(s, reply);
}

static int OpenPasv(Session *s)
{
    OSStatus err;
    NetCloseEp(&s->pasvEp);
    CloseData(s);
    int span = gPrefs.pasvHigh - gPrefs.pasvLow + 1;
    for (int tries = 0; tries < span; tries++) {
        unsigned short port = gNextPasv;
        gNextPasv = (gNextPasv >= gPrefs.pasvHigh) ? gPrefs.pasvLow : gNextPasv + 1;
        s->pasvEp = NetOpenListener(&err);
        if (err) return 0;
        if (NetBindPort(s->pasvEp, port, 1) == noErr) { s->pasvPort = port; return 1; }
        NetCloseEp(&s->pasvEp);
    }
    return 0;
}

/* Fills s->buf from the current segment chain. Returns 0 when all done. */
static int FillBuf(Session *s)
{
    s->bufLen = s->bufPos = 0;
    while (s->segIndex < s->segCount && s->bufLen < XFER_SIZE) {
        Seg *g = &s->segs[s->segIndex];
        long want = XFER_SIZE - s->bufLen;
        if (g->kind == SEG_VIDEO) {
            long n = VideoTake(s->buf + s->bufLen, want);
            if (n == 0) break; /* nothing yet, more to come */
            if (n < 0) s->segIndex++;
            else s->bufLen += n;
            continue;
        }
        if (want > g->remaining) want = g->remaining;
        if (want > 0) {
            if (g->kind == SEG_FILE) {
                long count = want;
                OSErr err = FSRead(g->ref, &count, s->buf + s->bufLen);
                if (err && err != eofErr) { g->remaining = 0; count = 0; }
                if (count == 0) g->remaining = 0;
                want = count;
            } else if (g->kind == SEG_ZERO) {
                memset(s->buf + s->bufLen, 0, want);
            } else {
                BlockMoveData(*g->mem + g->memPos, s->buf + s->bufLen, want);
                g->memPos += want;
            }
            s->bufLen += want;
            g->remaining -= want;
        }
        if (g->remaining <= 0) s->segIndex++;
    }
    return s->bufLen > 0;
}

static void PumpSend(Session *s)
{
    int rounds = 0;
    while (rounds++ < 8) {
        if (s->bufPos >= s->bufLen && !FillBuf(s)) {
            if (s->segIndex < s->segCount) return; /* a recording that goes on */
            OTSndOrderlyDisconnect(s->dataEp);
            s->dataClosing = 1;
            s->dataCloseTick = TickCount();
            FinishTransfer(s, "226 Transfer complete");
            return;
        }
        OTResult n = OTSnd(s->dataEp, s->buf + s->bufPos, s->bufLen - s->bufPos, 0);
        if (n == kOTFlowErr) return;
        if (n < 0) {
            if (n == kOTLookErr) {
                OTResult ev = OTLook(s->dataEp);
                if (ev == T_DISCONNECT) OTRcvDisconnect(s->dataEp, NULL);
                if (ev == T_ORDREL) OTRcvOrderlyDisconnect(s->dataEp);
            }
            CloseData(s);
            FinishTransfer(s, "426 Connection closed; transfer aborted");
            return;
        }
        s->bufPos += n;
        s->xferBytes += n;
    }
}

static unsigned long Pad128(unsigned long n) { return (128 - n % 128) % 128; }

static unsigned short Crc16(const unsigned char *p, int n)
{
    unsigned short crc = 0;
    while (n--) {
        crc ^= (unsigned short)(*p++) << 8;
        for (int i = 0; i < 8; i++) crc = (crc & 0x8000) ? (crc << 1) ^ 0x1021 : crc << 1;
    }
    return crc;
}

static void Put32(unsigned char *p, unsigned long v)
{
    p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v;
}

static unsigned long Get32(const unsigned char *p)
{
    return ((unsigned long)p[0] << 24) | ((unsigned long)p[1] << 16) | ((unsigned long)p[2] << 8) | p[3];
}

/* Writes received bytes to the file (plain or MacBinary decoding). */
static OSErr Sink(Session *s, const unsigned char *p, long n)
{
    OSErr err = noErr;
    while (n > 0) {
        if (!s->recvMacb) {
            long count = n;
            return FSWrite(s->recvRef, &count, p);
        }
        switch (s->recvMacb) {
        case 1: { /* header */
            long take = 128 - s->hdrLen;
            if (take > n) take = n;
            memcpy(s->hdr + s->hdrLen, p, take);
            s->hdrLen += take; p += take; n -= take;
            if (s->hdrLen < 128) return noErr;
            if (s->hdr[0] != 0 || s->hdr[74] != 0 || s->hdr[1] == 0 || s->hdr[1] > 63)
                return paramErr;
            if (s->hdr[122] >= 129 && Crc16(s->hdr, 124) != ((s->hdr[124] << 8) | s->hdr[125]))
                return paramErr;
            s->mbData = Get32(s->hdr + 83);
            s->mbRsrc = Get32(s->hdr + 87);
            s->mbCreated = Get32(s->hdr + 91);
            s->mbModified = Get32(s->hdr + 95);
            memset(&s->mbFInfo, 0, sizeof s->mbFInfo);
            memcpy(&s->mbFInfo.fdType, s->hdr + 65, 4);
            memcpy(&s->mbFInfo.fdCreator, s->hdr + 69, 4);
            s->mbFInfo.fdFlags = ((s->hdr[73] << 8) | s->hdr[101]) & ~(kHasBeenInited | kIsOnDesk);
            FSpDelete(&s->recvSpec);
            err = FSpCreate(&s->recvSpec, s->mbFInfo.fdCreator, s->mbFInfo.fdType, smSystemScript);
            if (err) return err;
            err = FSpOpenDF(&s->recvSpec, fsRdWrPerm, &s->recvRef);
            if (err) return err;
            {
                unsigned long secondary = (s->hdr[122] >= 129) ? ((s->hdr[120] << 8) | s->hdr[121]) : 0;
                s->mbSkip = secondary + Pad128(secondary);
            }
            s->mbRemain = s->mbData;
            s->recvMacb = 2;
            break;
        }
        case 2: /* secondary header skip, then data fork */
            if (s->mbSkip) {
                long take = n < s->mbSkip ? n : s->mbSkip;
                s->mbSkip -= take; p += take; n -= take;
                break;
            }
            if (s->mbRemain) {
                long take = n < s->mbRemain ? n : s->mbRemain;
                long count = take;
                err = FSWrite(s->recvRef, &count, p);
                if (err) return err;
                s->mbRemain -= take; p += take; n -= take;
            }
            if (!s->mbRemain) {
                FSClose(s->recvRef);
                s->recvRef = 0;
                s->mbSkip = Pad128(s->mbData);
                s->mbRemain = s->mbRsrc;
                if (s->mbRsrc) {
                    err = FSpOpenRF(&s->recvSpec, fsRdWrPerm, &s->recvRef);
                    if (err) return err;
                }
                s->recvMacb = 3;
            }
            break;
        case 3: /* data padding, then resource fork */
            if (s->mbSkip) {
                long take = n < s->mbSkip ? n : s->mbSkip;
                s->mbSkip -= take; p += take; n -= take;
                break;
            }
            if (s->mbRemain) {
                long take = n < s->mbRemain ? n : s->mbRemain;
                long count = take;
                err = FSWrite(s->recvRef, &count, p);
                if (err) return err;
                s->mbRemain -= take; p += take; n -= take;
            }
            if (!s->mbRemain) {
                if (s->recvRef) { FSClose(s->recvRef); s->recvRef = 0; }
                s->recvMacb = 4;
            }
            break;
        default: /* trailing padding */
            return noErr;
        }
    }
    return err;
}

static void PumpRecv(Session *s)
{
    int rounds = 0;
    while (rounds++ < 8) {
        OTFlags flags = 0;
        OTResult n = OTRcv(s->dataEp, s->buf, XFER_SIZE, &flags);
        if (n > 0) {
            s->xferBytes += n;
            OSErr err = Sink(s, s->buf, n);
            if (err) {
                char line[96];
                sprintf(line, "451 Write failed: %s (%d)", FsErr(err), err);
                CloseData(s);
                FinishTransfer(s, line);
                return;
            }
            continue;
        }
        if (n == kOTNoDataErr) return;
        if (n == kOTLookErr) {
            OTResult ev = OTLook(s->dataEp);
            if (ev == T_ORDREL) {
                OTRcvOrderlyDisconnect(s->dataEp);
                OTSndOrderlyDisconnect(s->dataEp);
                if (s->recvMacb && s->recvMacb < 4 && !(s->recvMacb == 3 && s->mbRemain == 0)) {
                    CloseData(s);
                    FinishTransfer(s, "451 MacBinary stream ended early");
                    return;
                }
                CloseData(s);
                FinishTransfer(s, "226 Transfer complete");
                return;
            }
            if (ev == T_DISCONNECT) {
                OTRcvDisconnect(s->dataEp, NULL);
                CloseData(s);
                FinishTransfer(s, "426 Connection closed; transfer aborted");
                return;
            }
            return;
        }
        CloseData(s);
        FinishTransfer(s, "426 Receive error");
        return;
    }
}

static void DataIdle(Session *s)
{
    if (s->pasvEp != kOTInvalidEndpointRef && !s->dataConnected && NetIncoming(s->pasvEp) == 1) {
        s->dataEp = NetAcceptOn(s->pasvEp, NULL, NULL);
        if (s->dataEp != kOTInvalidEndpointRef) {
            s->dataConnected = 1;
            NetCloseEp(&s->pasvEp);
        }
    }
    if (s->dataClosing) {
        OTResult ev = OTLook(s->dataEp);
        if (ev == T_ORDREL) { OTRcvOrderlyDisconnect(s->dataEp); CloseData(s); }
        else if (ev == T_DISCONNECT) { OTRcvDisconnect(s->dataEp, NULL); CloseData(s); }
        else if (TickCount() - s->dataCloseTick > 600) CloseData(s);
        return;
    }
    if (!s->dataConnected || !s->xfer) return;
    if (s->xfer == 1) PumpSend(s);
    else PumpRecv(s);
}

/* ---------------------------------------------------------------- commands */

static int NeedData(Session *s)
{
    if (s->pasvEp == kOTInvalidEndpointRef && !s->dataConnected) {
        Reply(s, "425 Use PASV first");
        return 0;
    }
    return 1;
}

static void StartSend(Session *s, const char *name)
{
    s->xfer = 1;
    s->xferBytes = 0;
    s->xferStart = TickCount();
    snprintf(s->xferName, sizeof s->xferName, "%s", name);
    s->bufLen = s->bufPos = 0;
    Reply(s, "150 Opening BINARY mode data connection");
}

static void CmdList(Session *s, const char *arg, int style)
{
    char path[PATH_MAX_LEN];
    while (*arg == '-') { while (*arg && *arg != ' ') arg++; while (*arg == ' ') arg++; }
    FsJoin(s->cwd, arg, path);
    if (!NeedData(s)) return;
    Handle h = NewHandle(0);
    if (!h) { Reply(s, "451 Out of memory"); return; }
    OSErr err = FsListing(path, style, h);
    if (err) { DisposeHandle(h); Replyf(s, "550 %s", FsErr(err)); return; }
    s->segs[0].kind = SEG_MEM;
    s->segs[0].mem = h;
    s->segs[0].memPos = 0;
    s->segs[0].remaining = GetHandleSize(h);
    s->segCount = 1;
    s->segIndex = 0;
    StartSend(s, "listing");
}

static OSErr ResolveFile(Session *s, const char *arg, FSSpec *spec, CInfoPBRec *pb, char *path)
{
    int isRoot;
    FsJoin(s->cwd, arg, path);
    OSErr err = FsSpec(path, spec, &isRoot);
    if (isRoot) return notAFileErr;
    if (err) return err;
    err = FsInfo(spec, pb);
    if (err) return err;
    if (pb->hFileInfo.ioFlAttrib & ioDirMask) return notAFileErr;
    return noErr;
}

static void BuildMacBinaryHeader(const FSSpec *spec, const CInfoPBRec *pb, Handle h)
{
    unsigned char m[128];
    memset(m, 0, sizeof m);
    m[1] = spec->name[0] > 63 ? 63 : spec->name[0];
    memcpy(m + 2, spec->name + 1, m[1]);
    memcpy(m + 65, &pb->hFileInfo.ioFlFndrInfo.fdType, 4);
    memcpy(m + 69, &pb->hFileInfo.ioFlFndrInfo.fdCreator, 4);
    m[73] = pb->hFileInfo.ioFlFndrInfo.fdFlags >> 8;
    memcpy(m + 75, &pb->hFileInfo.ioFlFndrInfo.fdLocation, 4);
    Put32(m + 83, pb->hFileInfo.ioFlLgLen);
    Put32(m + 87, pb->hFileInfo.ioFlRLgLen);
    Put32(m + 91, pb->hFileInfo.ioFlCrDat);
    Put32(m + 95, pb->hFileInfo.ioFlMdDat);
    m[101] = pb->hFileInfo.ioFlFndrInfo.fdFlags & 0xFF;
    m[122] = 129;
    m[123] = 129;
    unsigned short crc = Crc16(m, 124);
    m[124] = crc >> 8;
    m[125] = crc & 0xFF;
    AppendHandle(h, (const char *)m, 128);
}

static void CmdRetr(Session *s, const char *arg)
{
    FSSpec spec;
    CInfoPBRec pb;
    char path[PATH_MAX_LEN];
    OSErr err = ResolveFile(s, arg, &spec, &pb, path);
    long rest = s->rest;
    s->rest = 0;
    if (err) { Replyf(s, "550 %s", FsErr(err)); return; }
    if (!NeedData(s)) return;
    s->segCount = s->segIndex = 0;
    if (s->fork == FORK_MACB) {
        Handle h = NewHandle(0);
        BuildMacBinaryHeader(&spec, &pb, h);
        s->segs[0] = (Seg){SEG_MEM, 0, 128, h, 0};
        s->segCount = 1;
        if (pb.hFileInfo.ioFlLgLen) {
            short ref;
            if ((err = FSpOpenDF(&spec, fsRdPerm, &ref)) != noErr) goto fail;
            s->segs[s->segCount++] = (Seg){SEG_FILE, ref, pb.hFileInfo.ioFlLgLen, NULL, 0};
            s->segs[s->segCount++] = (Seg){SEG_ZERO, 0, (long)Pad128(pb.hFileInfo.ioFlLgLen), NULL, 0};
        }
        if (pb.hFileInfo.ioFlRLgLen) {
            short ref;
            if ((err = FSpOpenRF(&spec, fsRdPerm, &ref)) != noErr) goto fail;
            s->segs[s->segCount++] = (Seg){SEG_FILE, ref, pb.hFileInfo.ioFlRLgLen, NULL, 0};
            s->segs[s->segCount++] = (Seg){SEG_ZERO, 0, (long)Pad128(pb.hFileInfo.ioFlRLgLen), NULL, 0};
        }
    } else {
        short ref;
        long len = s->fork == FORK_RSRC ? pb.hFileInfo.ioFlRLgLen : pb.hFileInfo.ioFlLgLen;
        err = s->fork == FORK_RSRC ? FSpOpenRF(&spec, fsRdPerm, &ref) : FSpOpenDF(&spec, fsRdPerm, &ref);
        if (err) goto fail;
        if (rest > len) rest = len;
        SetFPos(ref, fsFromStart, rest);
        s->segs[0] = (Seg){SEG_FILE, ref, len - rest, NULL, 0};
        s->segCount = 1;
    }
    {
        char name[64];
        PToC(spec.name, name);
        StartSend(s, name);
    }
    return;
fail:
    CloseSegs(s);
    Replyf(s, "550 %s", FsErr(err));
}

/* SITE VIDEO STREAM: the recording as a download that ends with it */
static void CmdVideoStream(Session *s)
{
    if (!VideoReady()) { Reply(s, "550 no recording"); return; }
    if (!NeedData(s)) return;
    s->segs[0] = (Seg){SEG_VIDEO, 0, 1, NULL, 0};
    s->segCount = 1;
    s->segIndex = 0;
    StartSend(s, "recording");
}

static int IsTextName(ConstStr255Param name)
{
    static const char *ext[] = {".txt", ".log", ".cfg", ".ini", ".c", ".h", ".csv", ".md", ".r", NULL};
    char c[256];
    PToC(name, c);
    for (char *p = c; *p; p++) *p = tolower((unsigned char)*p);
    size_t n = strlen(c);
    for (int i = 0; ext[i]; i++) {
        size_t l = strlen(ext[i]);
        if (n > l && strcmp(c + n - l, ext[i]) == 0) return 1;
    }
    return 0;
}

static void CmdStor(Session *s, const char *arg, int append)
{
    FSSpec spec;
    int isRoot;
    char path[PATH_MAX_LEN];
    long rest = s->rest;
    s->rest = 0;
    FsJoin(s->cwd, arg, path);
    OSErr err = FsSpec(path, &spec, &isRoot);
    if (isRoot || (err && err != fnfErr)) { Replyf(s, "553 %s", isRoot ? "Bad name" : FsErr(err)); return; }
    if (!NeedData(s)) return;
    s->recvSpec = spec;
    s->recvRef = 0;
    s->recvMacb = 0;
    if (s->fork == FORK_MACB) {
        s->recvMacb = 1;
        s->hdrLen = 0;
    } else {
        if (err == fnfErr) {
            int text = IsTextName(spec.name);
            err = FSpCreate(&spec, text ? 'ttxt' : '????', text ? 'TEXT' : '????', smSystemScript);
            if (err) { Replyf(s, "553 %s", FsErr(err)); return; }
        }
        err = s->fork == FORK_RSRC ? FSpOpenRF(&spec, fsRdWrPerm, &s->recvRef)
                                   : FSpOpenDF(&spec, fsRdWrPerm, &s->recvRef);
        if (err) { Replyf(s, "553 %s", FsErr(err)); s->recvRef = 0; return; }
        if (append) {
            SetFPos(s->recvRef, fsFromLEOF, 0);
        } else {
            SetEOF(s->recvRef, rest);
            SetFPos(s->recvRef, fsFromStart, rest);
        }
    }
    s->xfer = 2;
    s->xferBytes = 0;
    s->xferStart = TickCount();
    PToC(spec.name, s->xferName);
    Reply(s, "150 Ready to receive");
}

static void CmdSize(Session *s, const char *arg, int mdtm)
{
    FSSpec spec;
    CInfoPBRec pb;
    char path[PATH_MAX_LEN], line[64];
    OSErr err = ResolveFile(s, arg, &spec, &pb, path);
    if (err) { Replyf(s, "550 %s", FsErr(err)); return; }
    if (mdtm) {
        char date[20];
        MacDateString(pb.hFileInfo.ioFlMdDat, 1, date);
        sprintf(line, "213 %s", date);
    } else {
        long d = pb.hFileInfo.ioFlLgLen, r = pb.hFileInfo.ioFlRLgLen;
        long size = s->fork == FORK_RSRC ? r : s->fork == FORK_MACB
            ? (long)(128 + d + Pad128(d) + r + Pad128(r)) : d;
        sprintf(line, "213 %ld", size);
    }
    Reply(s, line);
}

static void CmdPath(Session *s, const char *verb, const char *arg)
{
    FSSpec spec;
    int isRoot;
    char path[PATH_MAX_LEN];
    FsJoin(s->cwd, arg, path);
    OSErr err = FsSpec(path, &spec, &isRoot);
    if (isRoot) { Reply(s, "550 Not allowed on /"); return; }
    if (!strcmp(verb, "MKD") || !strcmp(verb, "XMKD")) {
        long newID;
        if (err == fnfErr) err = FSpDirCreate(&spec, smSystemScript, &newID);
        else if (!err) err = dupFNErr;
        if (err) { Replyf(s, "550 %s", FsErr(err)); return; }
        char line[300];
        snprintf(line, sizeof line, "257 \"%s\" created", path);
        Reply(s, line);
        return;
    }
    if (err) { Replyf(s, "550 %s", FsErr(err)); return; }
    if (!strcmp(verb, "DELE") || !strcmp(verb, "RMD") || !strcmp(verb, "XRMD")) {
        err = FSpDelete(&spec);
        if (err) Replyf(s, "550 %s", FsErr(err));
        else Reply(s, "250 Deleted");
    } else if (!strcmp(verb, "RNFR")) {
        strcpy(s->renameFrom, path);
        Reply(s, "350 Ready for RNTO");
    }
}

static void CmdRnto(Session *s, const char *arg)
{
    FSSpec from, to, folder;
    int isRoot;
    char path[PATH_MAX_LEN];
    OSErr err;
    if (!s->renameFrom[0]) { Reply(s, "503 RNFR first"); return; }
    err = FsSpec(s->renameFrom, &from, &isRoot);
    s->renameFrom[0] = 0;
    if (err || isRoot) { Replyf(s, "550 %s", FsErr(err ? err : bdNamErr)); return; }
    FsJoin(s->cwd, arg, path);
    err = FsSpec(path, &to, &isRoot);
    if (isRoot || (err && err != fnfErr)) { Replyf(s, "550 %s", FsErr(err ? err : bdNamErr)); return; }
    if (err == noErr) { Reply(s, "550 Target exists"); return; }
    if (from.vRefNum != to.vRefNum) { Reply(s, "550 Cannot move across volumes"); return; }
    if (from.parID != to.parID) {
        err = FSMakeFSSpec(to.vRefNum, to.parID, "\p", &folder);
        if (!err) err = FSpCatMove(&from, &folder);
        if (err) { Replyf(s, "550 %s", FsErr(err)); return; }
        from.parID = to.parID;
    }
    if (!EqualString(from.name, to.name, true, true)) err = FSpRename(&from, to.name);
    if (err) Replyf(s, "550 %s", FsErr(err));
    else Reply(s, "250 Renamed");
}

static void CmdCwd(Session *s, const char *arg)
{
    FSSpec spec;
    int isRoot, isDir;
    long dirID;
    char path[PATH_MAX_LEN];
    FsJoin(s->cwd, arg, path);
    OSErr err = FsSpec(path, &spec, &isRoot);
    if (!isRoot) {
        if (!err) err = FsDirID(&spec, &dirID, &isDir);
        if (!err && !isDir) err = dirNFErr;
        if (err) { Replyf(s, "550 %s", FsErr(err)); return; }
    }
    strcpy(s->cwd, path);
    Reply(s, "250 OK");
}

static void Command(Session *s, char *line)
{
    char *arg = line;
    while (*arg && *arg != ' ') { *arg = toupper((unsigned char)*arg); arg++; }
    if (*arg) *arg++ = 0;
    const char *verb = line;
    s->lastActivity = TickCount();

    if (!strcmp(verb, "USER")) {
        s->gotUser = 1;
        if (!gPrefs.password[0]) { s->loggedIn = 1; Reply(s, "230 Logged in"); }
        else Reply(s, "331 Password required");
        return;
    }
    if (!strcmp(verb, "PASS")) {
        if (!gPrefs.password[0] || !strcmp(arg, gPrefs.password)) { s->loggedIn = 1; Reply(s, "230 Logged in"); }
        else { LogLine("bad password"); Reply(s, "530 Login incorrect"); }
        return;
    }
    if (!strcmp(verb, "QUIT")) { Reply(s, "221 Bye"); s->closeAfterFlush = 1; return; }
    if (!strcmp(verb, "NOOP")) { Reply(s, "200 OK"); return; }
    if (!strcmp(verb, "SYST")) { Reply(s, "215 UNIX Type: L8 (MacDbgAgent)"); return; }
    if (!strcmp(verb, "FEAT")) {
        Reply(s, "211-Features:\r\n MLSD\r\n SIZE\r\n MDTM\r\n REST STREAM\r\n PASV\r\n SITE FORK\r\n211 End");
        return;
    }
    if (!s->loggedIn) { Reply(s, "530 Please login with USER and PASS"); return; }
    if (!strcmp(verb, "SITE") && !strncasecmp(arg, "ACCESS", 6) && (!arg[6] || arg[6] == ' ')) {
        char *rest = arg + 6;
        while (*rest == ' ') rest++;
        if (!strcmp(rest, "USER")) { s->isUser = 1; s->stopped[0] = 0; Reply(s, "200 OK"); }
        else AccessCommand(rest, ReplyFnAdapter, s);
        return;
    }
    if (s->quiet) {
        char ip[20];
        s->quiet = 0;
        NetIPString(s->peerIP, ip);
        LogLine("session from %s", ip);
    }
    if (!s->isUser && s->stopped[0]) { Reply(s, s->stopped); return; }
    if (!s->isUser && AccessUserHas()) { Reply(s, "450 MACDBG-IN-USE the user has ticked this Mac"); return; }
    if (s->xfer && strcmp(verb, "ABOR") && strcmp(verb, "STAT")) { Reply(s, "425 Transfer in progress"); return; }

    if (!strcmp(verb, "PWD") || !strcmp(verb, "XPWD")) {
        char line2[300];
        snprintf(line2, sizeof line2, "257 \"%s\"", s->cwd);
        Reply(s, line2);
    } else if (!strcmp(verb, "CWD") || !strcmp(verb, "XCWD")) {
        CmdCwd(s, arg);
    } else if (!strcmp(verb, "CDUP") || !strcmp(verb, "XCUP")) {
        CmdCwd(s, "..");
    } else if (!strcmp(verb, "TYPE") || !strcmp(verb, "MODE") || !strcmp(verb, "STRU") || !strcmp(verb, "OPTS")
               || !strcmp(verb, "ALLO")) {
        Reply(s, "200 OK");
    } else if (!strcmp(verb, "PASV")) {
        if (!OpenPasv(s)) { Reply(s, "425 No passive port free"); return; }
        InetHost ip = s->localIP ? s->localIP : gLocalIP;
        char line2[80];
        sprintf(line2, "227 Entering Passive Mode (%lu,%lu,%lu,%lu,%u,%u)", (ip >> 24) & 255, (ip >> 16) & 255,
                (ip >> 8) & 255, ip & 255, s->pasvPort >> 8, s->pasvPort & 255);
        Reply(s, line2);
    } else if (!strcmp(verb, "EPSV")) {
        if (!OpenPasv(s)) { Reply(s, "425 No passive port free"); return; }
        char line2[80];
        sprintf(line2, "229 Entering Extended Passive Mode (|||%u|)", s->pasvPort);
        Reply(s, line2);
    } else if (!strcmp(verb, "PORT") || !strcmp(verb, "EPRT")) {
        Reply(s, "502 Active mode not supported; use PASV");
    } else if (!strcmp(verb, "REST")) {
        s->rest = atol(arg);
        Reply(s, "350 Restart position set");
    } else if (!strcmp(verb, "LIST")) {
        CmdList(s, arg, 0);
    } else if (!strcmp(verb, "MLSD")) {
        CmdList(s, arg, 1);
    } else if (!strcmp(verb, "NLST")) {
        CmdList(s, arg, 2);
    } else if (!strcmp(verb, "RETR")) {
        CmdRetr(s, arg);
    } else if (!strcmp(verb, "STOR")) {
        CmdStor(s, arg, 0);
    } else if (!strcmp(verb, "APPE")) {
        CmdStor(s, arg, 1);
    } else if (!strcmp(verb, "SIZE")) {
        CmdSize(s, arg, 0);
    } else if (!strcmp(verb, "MDTM")) {
        CmdSize(s, arg, 1);
    } else if (!strcmp(verb, "DELE") || !strcmp(verb, "MKD") || !strcmp(verb, "XMKD") || !strcmp(verb, "RMD")
               || !strcmp(verb, "XRMD") || !strcmp(verb, "RNFR")) {
        CmdPath(s, verb, arg);
    } else if (!strcmp(verb, "RNTO")) {
        CmdRnto(s, arg);
    } else if (!strcmp(verb, "ABOR")) {
        if (s->xfer) { CloseData(s); FinishTransfer(s, "426 Transfer aborted"); }
        Reply(s, "226 Abort OK");
    } else if (!strcmp(verb, "STAT")) {
        char line2[120];
        sprintf(line2, "211 MacDbgAgent %s, %d session(s), transfer %s", AGENT_VERSION, NetSessionCount(),
                s->xfer ? "active" : "idle");
        Reply(s, line2);
    } else if (!strcmp(verb, "SITE") && !strcasecmp(arg, "VIDEO STREAM")) {
        CmdVideoStream(s);
    } else if (!strcmp(verb, "SITE")) {
        if (!strncasecmp(arg, "VIDEO START", 11)) VideoByUser(s->isUser);
        SiteCommand(arg, s->cwd, ReplyFnAdapter, s, &s->fork);
    } else if (!strcmp(verb, "HELP")) {
        Reply(s, "214 Standard FTP plus SITE commands; try SITE HELP");
    } else {
        Replyf(s, "502 %s not implemented", verb);
    }
}

void NetStopSessions(const char *why)
{
    for (int i = 0; i < MAX_SESSIONS; i++) {
        Session *s = &gSessions[i];
        if (!s->used || s->isUser) continue;
        snprintf(s->stopped, sizeof s->stopped, "%s", why);
        if (s->xfer) {
            CloseData(s);
            FinishTransfer(s, s->stopped);
        }
    }
}

/* --------------------------------------------------------------- polling */

/* Runs complete buffered command lines; returns 0 while a transfer holds
   the session (later commands wait until it is done). */
static int ProcessLines(Session *s)
{
    char *nl;
    while (s->used && !s->closeAfterFlush && !s->xfer && (nl = memchr(s->in, '\n', s->inLen)) != NULL) {
        int lineLen = nl - s->in;
        char line[IN_SIZE];
        memcpy(line, s->in, lineLen);
        line[lineLen] = 0;
        if (lineLen && line[lineLen - 1] == '\r') line[lineLen - 1] = 0;
        memmove(s->in, nl + 1, s->inLen - lineLen - 1);
        s->inLen -= lineLen + 1;
        if (line[0]) Command(s, line);
    }
    return s->used && !s->xfer;
}

static void ReadControl(Session *s)
{
    if (!ProcessLines(s)) return;
    for (;;) {
        OTFlags flags = 0;
        if (s->inLen >= IN_SIZE - 1) s->inLen = 0; /* overlong line: drop */
        OTResult n = OTRcv(s->ctrl, s->in + s->inLen, IN_SIZE - 1 - s->inLen, &flags);
        if (n > 0) {
            s->inLen += n;
            if (!ProcessLines(s)) return;
            continue;
        }
        if (n == kOTLookErr) {
            OTResult ev = OTLook(s->ctrl);
            if (ev == T_DISCONNECT) { OTRcvDisconnect(s->ctrl, NULL); CloseSession(s, "disconnect"); }
            else if (ev == T_ORDREL) { OTRcvOrderlyDisconnect(s->ctrl); OTSndOrderlyDisconnect(s->ctrl); CloseSession(s, "closed by client"); }
        }
        return;
    }
}

/* After a restart the kept log tells a frozen Mac (these lines stop) from one
   whose network was dead (they go on): after 5, 10, 20, 40 ... minutes. */
static unsigned long gContact, gSilentMin = 5;

static void CheckContact(void)
{
    if (!gContact) gContact = TickCount();
    if (TickCount() - gContact < gSilentMin * 3600) return;
    LogKeep("still running, no connection for %lu min", gSilentMin);
    gSilentMin *= 2;
}

static void Reopen(const char *why)
{
    LogKeep("network: %s, opening port %u again", why, gPrefs.port);
    NetCloseEp(&gListener);
    gNextListenTry = 0;
}

/* Every 5 s: can we still be reached? Open Transport closes listeners behind
   our back when TCP/IP is set up anew (another address, cable, sleep). */
static void CheckListener(void)
{
    static unsigned long next, stuckSince;
    static int lost;
    InetInterfaceInfo info;
    unsigned long ip;
    OTResult state;
    if (gListener == kOTInvalidEndpointRef || TickCount() < next) return;
    next = TickCount() + 300;
    ip = OTInetGetInterfaceInfo(&info, kDefaultInetInterface) == noErr ? info.fAddress : 0;
    if ((ip == 0) != lost) {
        lost = ip == 0;
        LogKeep(lost ? "network: no address any more" : "network: address is back");
        if (!lost) { Reopen("back"); return; }
    }
    if (ip && ip != gLocalIP) { Reopen("other address"); return; }
    state = OTGetEndpointState(gListener);
    if (state == T_INCON) {             /* a connection neither accepted nor refused */
        if (!stuckSince) stuckSince = TickCount();
        else if (TickCount() - stuckSince > 15 * 60) { stuckSince = 0; Reopen("listener stuck"); }
        return;
    }
    stuckSince = 0;
    if (state != T_IDLE) Reopen("listener closed");
}

/* A free session; else the one that has been silent longest (its client may
   have vanished without a word), if for a minute at least. */
static Session *FreeSession(void)
{
    Session *old = NULL;
    for (int i = 0; i < MAX_SESSIONS; i++) {
        Session *s = &gSessions[i];
        if (!s->used) return s;
        if (!s->xfer && TickCount() - s->lastActivity > 60 * 60 &&
            (!old || (long)(s->lastActivity - old->lastActivity) < 0)) old = s;
    }
    if (old) CloseSession(old, "silent, place needed");
    return old;
}

void NetIdle(void)
{
    int busy = 0, waits = 0;
    if (gListener == kOTInvalidEndpointRef && TickCount() >= gNextListenTry) OpenListener();
    CheckListener();
    CheckContact();
    if (gListener != kOTInvalidEndpointRef && (waits = NetIncoming(gListener)) < 0) Reopen("listener failed");
    if (waits > 0) {
        Session *s = FreeSession();
        if (!s) {
            TCall call;
            memset(&call, 0, sizeof call);
            if (OTListen(gListener, &call) == noErr) OTSndDisconnect(gListener, &call);
            LogLine("refused connection: %d sessions busy", MAX_SESSIONS);
        } else {
            memset(s, 0, sizeof *s);
            s->ctrl = s->pasvEp = s->dataEp = kOTInvalidEndpointRef;
            s->ctrl = NetAcceptOn(gListener, &s->peerIP, &s->localIP);
            if (s->ctrl != kOTInvalidEndpointRef) {
                char ip[20];
                s->used = 1;
                strcpy(s->cwd, "/");
                s->lastActivity = gContact = TickCount();
                gSilentMin = 5;
                NetIPString(s->peerIP, ip);
                s->quiet = 1; /* logged with its first real command */
                Reply(s, "220 MacDbgAgent " AGENT_VERSION " ready");
                StatusDirty();
            }
        }
    }
    for (int i = 0; i < MAX_SESSIONS; i++) {
        Session *s = &gSessions[i];
        if (!s->used) continue;
        if (s->outLen) FlushOut(s);
        if (s->closeAfterFlush && !s->outLen) { CloseSession(s, "quit"); continue; }
        DataIdle(s);
        if (!s->used) continue;
        if (s->ctrl != kOTInvalidEndpointRef) ReadControl(s);
        if (!s->used) continue;
        if (s->xfer) busy = 1;
        if (!s->xfer && TickCount() - s->lastActivity > 60UL * 60 * 30)
            CloseSession(s, "idle 30 min");
    }
    gTransferring = busy;
}
