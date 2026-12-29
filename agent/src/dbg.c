/* Debug side of the agent:
   - the shared debug area (client/mdbshared.h) that apps linked with the
     macdbg client library write logs, checkpoints, variables, memory
     samples and profiles into; SITE DBG ... reads and controls it,
   - crash detection: an app that attached and vanished without
     MDB_Shutdown is reported as crashed,
   - memory watch of the app the agent launched (Process Manager view),
   - input recorder: a Time Manager task samples mouse, button and KeyMap
     at 100 Hz (works while the game hogs the CPU); SITE REC ... */
#include "agent.h"
#include "../../client/mdbshared.h"
#include <Gestalt.h>
#include <Memory.h>
#include <Timer.h>
#include <Events.h>
#include <Script.h>
#include <ctype.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static MdbShared *gShared;
static ProcessSerialNumber gWatch;
static int gWatching;
static char gWatchName[32];
static unsigned long gNextSample;
static char gStatus[48] = "";

const char *DbgStatus(void) { return gStatus; }

/* ------------------------------------------------------------ shared area */

int DbgInit(void)
{
    long value = 0;
    if (Gestalt(MDB_GESTALT, &value) == noErr && value) {
        MdbShared *old = (MdbShared *)value;
        if (old->magic == MDB_MAGIC && old->version == MDB_VERSION && old->headerSize == sizeof(MdbShared)) {
            gShared = old; /* survived an agent restart/update */
            LogLine("debug area reused (%ld bytes)", (long)sizeof(MdbShared));
            return 0;
        }
    }
    gShared = (MdbShared *)NewPtrSysClear(sizeof(MdbShared));
    if (!gShared) { LogLine("debug area: no system heap memory"); return 1; }
    gShared->magic = MDB_MAGIC;
    gShared->version = MDB_VERSION;
    gShared->headerSize = sizeof(MdbShared);
    OSErr err = value ? ReplaceGestaltValue(MDB_GESTALT, (long)gShared)
                      : NewGestaltValue(MDB_GESTALT, (long)gShared);
    if (err) {
        LogLine("debug area: Gestalt registration failed (%d)", err);
        DisposePtr((Ptr)gShared);
        gShared = NULL;
        return 1;
    }
    LogLine("debug area ready (%ld bytes)", (long)sizeof(MdbShared));
    return 1;
}

void DbgWatch(const ProcessSerialNumber *psn, const char *name)
{
    gWatch = *psn;
    gWatching = 1;
    LogKeep("launched: %s", name);
    snprintf(gWatchName, sizeof gWatchName, "%s", name);
    gNextSample = 0;
}

static int Alive(const ProcessSerialNumber *psn, ProcessInfoRec *info)
{
    memset(info, 0, sizeof *info);
    info->processInfoLength = sizeof *info;
    return GetProcessInformation((ProcessSerialNumber *)psn, info) == noErr;
}

static void AddMem(unsigned char source, long partition, long freeMem, long maxBlock)
{
    MdbMemSample *m = &gShared->mem[gShared->memCount % MDB_MEM_COUNT];
    m->tick = TickCount();
    m->source = source;
    m->partition = partition;
    m->freeMem = freeMem;
    m->maxBlock = maxBlock;
    gShared->memCount++;
}

void DbgIdle(void)
{
    ProcessInfoRec info;
    unsigned long now = TickCount();
    if (!gShared) return;
    /* attached app gone without MDB_Shutdown -> crashed */
    if (gShared->appState == MDB_APP_RUNNING && !Alive(&gShared->appPSN, &info)) {
        gShared->appState = MDB_APP_CRASHED;
        gShared->appEndTick = now;
        LogKeep("CRASH: %s vanished without clean exit", gShared->appName);
        snprintf(gStatus, sizeof gStatus, "crashed: %.24s", gShared->appName);
        StatusDirty();
    }
    if (gWatching && now >= gNextSample) {
        gNextSample = now + 60;
        if (Alive(&gWatch, &info)) {
            AddMem(MDB_MEM_AGENT, info.processSize, info.processFreeMem, 0);
            snprintf(gStatus, sizeof gStatus, "watch %.20s %ldK free", gWatchName, info.processFreeMem >> 10);
        } else {
            gWatching = 0;
            LogKeep("ended: %s", gWatchName);
            snprintf(gStatus, sizeof gStatus, "%.24s ended", gWatchName);
        }
        StatusDirty();
    }
}

/* ---------------------------------------------------------------- recorder */

typedef struct {
    unsigned long tick;
    unsigned char type; /* 1 move, 2 down, 3 up, 4 keydown, 5 keyup */
    unsigned char code;
    short h, v;
} RecEvent;

#define REC_MAX 8192
static RecEvent *gRec;
static volatile long gRecCount;
static volatile int gRecOn;
static TMTask gRecTask;
static TimerUPP gRecUPP;
static unsigned char gRecKeys[16];
static unsigned char gRecButton;
static short gRecH, gRecV;
static int gRecMoveWait;

static void RecAdd(unsigned char type, unsigned char code, short h, short v)
{
    if (gRecCount >= REC_MAX) return;
    RecEvent *e = &gRec[gRecCount];
    e->tick = *(volatile unsigned long *)0x16A; /* Ticks */
    e->type = type;
    e->code = code;
    e->h = h;
    e->v = v;
    gRecCount++;
}

/* Key taps shorter than one sample never show in KeyMap; their keyDown
   events still pass through the OS event queue (EventQueue, 0x14A). */
static unsigned char gRecSeenDown[128];
static struct { unsigned long when, message; } gRecDone[8];
static int gRecDoneNext;

static void RecScanQueue(volatile unsigned char *keys, int record)
{
    QHdrPtr queue = (QHdrPtr)0x14A;
    EvQElPtr el = (EvQElPtr)queue->qHead;
    for (int guard = 0; el && guard < 64; guard++, el = (EvQElPtr)el->qLink) {
        if (el->evtQWhat != keyDown) continue;
        int code = (el->evtQMessage >> 8) & 0x7F, done = 0;
        for (int i = 0; i < 8; i++)
            if (gRecDone[i].when == el->evtQWhen && gRecDone[i].message == (unsigned long)el->evtQMessage) done = 1;
        if (done) continue;
        gRecDone[gRecDoneNext].when = el->evtQWhen;
        gRecDone[gRecDoneNext].message = el->evtQMessage;
        gRecDoneNext = (gRecDoneNext + 1) & 7;
        if (!record) continue; /* already queued when recording started */
        if (gRecSeenDown[code] || (keys[code >> 3] & (1 << (code & 7)))) {
            gRecSeenDown[code] = 0; /* KeyMap already showed it */
            continue;
        }
        RecAdd(4, code, 0, 0);
        RecAdd(5, code, 0, 0);
    }
}

/* Interrupt time: compare with the last sample, store changes. */
static pascal void RecTask(TMTaskPtr task)
{
    if (!gRecOn) return;
    Point pt = *(volatile Point *)0x830;               /* Mouse */
    unsigned char button = *(volatile unsigned char *)0x172 & 0x80 ? 0 : 1; /* MBState */
    volatile unsigned char *keys = (volatile unsigned char *)0x174; /* KeyMap */
    if (button != gRecButton) {
        RecAdd(button ? 2 : 3, 0, pt.h, pt.v);
        gRecButton = button;
        gRecH = pt.h;
        gRecV = pt.v;
    } else if ((pt.h != gRecH || pt.v != gRecV) && --gRecMoveWait <= 0) {
        RecAdd(1, 0, pt.h, pt.v); /* moves at most every 100 ms */
        gRecH = pt.h;
        gRecV = pt.v;
        gRecMoveWait = 10;
    }
    for (int i = 0; i < 16; i++) {
        unsigned char diff = keys[i] ^ gRecKeys[i];
        if (!diff) continue;
        for (int bit = 0; bit < 8; bit++) {
            if (!(diff & (1 << bit))) continue;
            int down = (keys[i] & (1 << bit)) != 0;
            RecAdd(down ? 4 : 5, i * 8 + bit, 0, 0);
            if (down) gRecSeenDown[i * 8 + bit] = 1;
        }
        gRecKeys[i] = keys[i];
    }
    RecScanQueue(keys, 1);
    PrimeTime((QElemPtr)task, 10); /* 100 Hz: short key taps last ~40 ms */
}

static int RecStart(void)
{
    if (!gRec) gRec = (RecEvent *)NewPtrClear(sizeof(RecEvent) * REC_MAX);
    if (!gRec) return 0;
    gRecCount = 0;
    memset(gRecSeenDown, 0, sizeof gRecSeenDown);
    memset(gRecDone, 0, sizeof gRecDone);
    RecScanQueue((volatile unsigned char *)0x174, 0);
    for (int k = 0; k < 16; k++) gRecKeys[k] = ((volatile unsigned char *)0x174)[k];
    gRecButton = *(volatile unsigned char *)0x172 & 0x80 ? 0 : 1;
    gRecH = (*(volatile Point *)0x830).h;
    gRecV = (*(volatile Point *)0x830).v;
    if (!gRecUPP) {
        gRecUPP = NewTimerUPP(RecTask);
        memset(&gRecTask, 0, sizeof gRecTask);
        gRecTask.tmAddr = gRecUPP;
        InsTime((QElemPtr)&gRecTask);
    }
    gRecOn = 1;
    RecAdd(1, 0, gRecH, gRecV); /* start position */
    PrimeTime((QElemPtr)&gRecTask, 10);
    return 1;
}

int DbgBusy(void) { return 0; }

void DbgShutdown(void)
{
    gRecOn = 0;
    if (gRecUPP) RmvTime((QElemPtr)&gRecTask);
}

/* ------------------------------------------------------------ SITE DBG/REC */

static void DLine(ReplyFn reply, void *ctx, const char *fmt, ...)
{
    char text[600];
    va_list ap;
    va_start(ap, fmt);
    text[0] = ' ';
    vsnprintf(text + 1, sizeof text - 1, fmt, ap);
    va_end(ap);
    reply(ctx, text);
}

static const char *StateName(long s)
{
    switch (s) {
    case MDB_APP_RUNNING: return "running";
    case MDB_APP_EXITED: return "exited";
    case MDB_APP_CRASHED: return "crashed";
    }
    return "none";
}

static const char *TypeName(short t)
{
    static const char *names[] = {"?", "i8", "i16", "i32", "u8", "u16", "u32", "f32", "f64", "str"};
    return t >= 1 && t <= 9 ? names[t] : "?";
}

static void VarValue(const MdbVar *v, char *out, size_t size)
{
    switch (v->type) {
    case MDB_T_I8: snprintf(out, size, "%d", *(signed char *)v->addr); break;
    case MDB_T_I16: snprintf(out, size, "%d", *(short *)v->addr); break;
    case MDB_T_I32: snprintf(out, size, "%ld", *(long *)v->addr); break;
    case MDB_T_U8: snprintf(out, size, "%u", *(unsigned char *)v->addr); break;
    case MDB_T_U16: snprintf(out, size, "%u", *(unsigned short *)v->addr); break;
    case MDB_T_U32: snprintf(out, size, "%lu", *(unsigned long *)v->addr); break;
    case MDB_T_F32: snprintf(out, size, "%g", (double)*(float *)v->addr); break;
    case MDB_T_F64: snprintf(out, size, "%g", *(double *)v->addr); break;
    case MDB_T_STR: snprintf(out, size, "%.*s", v->size, (char *)v->addr); break;
    default: snprintf(out, size, "?");
    }
}

static int SetVar(const MdbVar *v, const char *text)
{
    char *end;
    if (v->type == MDB_T_STR) {
        snprintf((char *)v->addr, v->size, "%s", text);
        return 1;
    }
    if (v->type == MDB_T_F32 || v->type == MDB_T_F64) {
        double d = strtod(text, &end);
        if (end == text) return 0;
        if (v->type == MDB_T_F32) *(float *)v->addr = d;
        else *(double *)v->addr = d;
        return 1;
    }
    long n = strtol(text, &end, 0);
    if (end == text) return 0;
    switch (v->type) {
    case MDB_T_I8: case MDB_T_U8: *(unsigned char *)v->addr = n; break;
    case MDB_T_I16: case MDB_T_U16: *(unsigned short *)v->addr = n; break;
    default: *(unsigned long *)v->addr = n;
    }
    return 1;
}

static const MdbVar *FindVar(const char *name)
{
    for (int i = 0; i < gShared->varCount && i < MDB_VAR_COUNT; i++)
        if (!strcmp(gShared->vars[i].name, name)) return &gShared->vars[i];
    return NULL;
}

/* Profile as text file in the agent folder; the host fetches it by RETR. */
static OSErr WriteProfile(char *path)
{
    Handle h = NewHandle(0);
    char line[160];
    unsigned long funcs = 0, edges = 0;
    if (!h) return memFullErr;
    /* newlib's printf here has no %llu: 64-bit values as hex hi:lo */
#define W(v) (unsigned long)((v) >> 32), (unsigned long)(v)
    snprintf(line, sizeof line, "# MacDbgProfile app=%s anchor=%lx dropped=%lu ticks=%lu tb0=%lx:%08lx us0=%lx:%08lx "
             "tb1=%lx:%08lx us1=%lx:%08lx\n",
             gShared->appName, (unsigned long)gShared->anchor, gShared->profDropped,
             TickCount() - gShared->profStartTick, W(gShared->profTb0), W(gShared->profUs0), W(gShared->profTb1),
             W(gShared->profUs1));
    AppendHandle(h, line, strlen(line));
    for (unsigned long i = 0; gShared->profFuncs && i < MDB_PROF_FUNCS; i++) {
        MdbProfFunc *f = &gShared->profFuncs[i];
        if (!f->fn) continue;
        snprintf(line, sizeof line, "F %lx %lu %lx:%08lx %lx:%08lx\n", (unsigned long)f->fn, f->calls, W(f->incl),
                 W(f->self));
        AppendHandle(h, line, strlen(line));
        funcs++;
    }
    for (unsigned long i = 0; gShared->profEdges && i < MDB_PROF_EDGES; i++) {
        MdbProfEdge *e = &gShared->profEdges[i];
        if (!e->callee) continue;
        snprintf(line, sizeof line, "E %lx %lx %lu %lx:%08lx\n", (unsigned long)e->caller, (unsigned long)e->callee,
                 e->calls, W(e->incl));
        AppendHandle(h, line, strlen(line));
        edges++;
    }
    FSSpec spec;
    short ref;
    OSErr err = FSMakeFSSpec(gDataVRef, gDataDirID, "\pMacDbgProfile", &spec);
    if (err == fnfErr) err = FSpCreate(&spec, 'ttxt', 'TEXT', smSystemScript);
    if (!err || err == dupFNErr) err = FSpOpenDF(&spec, fsRdWrPerm, &ref);
    if (!err) {
        long count = GetHandleSize(h);
        HLock(h);
        SetEOF(ref, 0);
        err = FSWrite(ref, &count, *h);
        FSClose(ref);
    }
    DisposeHandle(h);
    if (!err) err = FsSpecToPath(gDataVRef, gDataDirID, "\pMacDbgProfile", path);
    LogLine("profile written: %lu functions, %lu edges", funcs, edges);
    return err;
}

void DbgCommand(const char *verb, const char *args, ReplyFn reply, void *ctx)
{
    char line[700], sub[16], rest[400];
    int i = 0;
    while (*args == ' ') args++;
    while (*args && *args != ' ' && i < 15) sub[i++] = toupper((unsigned char)*args++);
    sub[i] = 0;
    while (*args == ' ') args++;
    snprintf(rest, sizeof rest, "%s", args);

    if (!strcmp(verb, "REC")) {
        if (!strcmp(sub, "START")) {
            reply(ctx, RecStart() ? "200 recording" : "550 no memory");
        } else if (!strcmp(sub, "STOP")) {
            gRecOn = 0;
            snprintf(line, sizeof line, "200 stopped, %ld events", gRecCount);
            reply(ctx, line);
        } else if (!strcmp(sub, "DUMP")) {
            long from = atol(rest);
            snprintf(line, sizeof line, "200-REC count=%ld recording=%d", gRecCount, gRecOn);
            reply(ctx, line);
            for (long k = from; k < gRecCount && k < from + 400; k++)
                DLine(reply, ctx, "%lu %d %d %d %d", gRec[k].tick, gRec[k].type, gRec[k].code, gRec[k].h, gRec[k].v);
            reply(ctx, "200 End");
        } else {
            reply(ctx, "501 REC START|STOP|DUMP [from]");
        }
        return;
    }

    /* DBG */
    if (!gShared) { reply(ctx, "550 debug area unavailable"); return; }
    if (!strcmp(sub, "STATE") || !sub[0]) {
        snprintf(line, sizeof line,
                 "200 app=%s psn=%lu.%lu state=%s attached=%lu log=%lu checkpoints=%lu mem=%lu vars=%d "
                 "prof=%s cmd=%lu/%lu ticks=%lu started=%lu ended=%lu",
                 gShared->appName[0] ? gShared->appName : "-", gShared->appPSN.highLongOfPSN,
                 gShared->appPSN.lowLongOfPSN, StateName(gShared->appState), gShared->attachCount,
                 gShared->logHead, gShared->cpCount, gShared->memCount, gShared->varCount,
                 gShared->profOn ? "on" : "off", gShared->cmdDone, gShared->cmdSeq, TickCount(),
                 gShared->appStartTick, gShared->appEndTick);
        reply(ctx, line);
    } else if (!strcmp(sub, "LOG")) {
        /* DBG LOG from: complete lines from byte offset `from` */
        unsigned long head = gShared->logHead, from = strtoul(rest, NULL, 10), lost = 0;
        if (from > head) from = 0;
        if (head - from > MDB_LOG_SIZE) { lost = head - MDB_LOG_SIZE - from; from = head - MDB_LOG_SIZE; }
        unsigned long end = from, budget = 12000;
        char text[512];
        int n = 0;
        snprintf(line, sizeof line, "200-LOG from=%lu lost=%lu", from, lost);
        reply(ctx, line);
        while (end < head && budget > 0) {
            char c = gShared->log[end % MDB_LOG_SIZE];
            end++;
            if (c == '\n' || n == (int)sizeof text - 2) {
                text[n] = 0;
                DLine(reply, ctx, "%s", text);
                budget = budget > (unsigned long)n ? budget - n : 0;
                n = 0;
                from = end;
            } else if (c != '\r') {
                text[n++] = c;
            }
        }
        snprintf(line, sizeof line, "200 next=%lu", from);
        reply(ctx, line);
    } else if (!strcmp(sub, "CP")) {
        unsigned long from = strtoul(rest, NULL, 10), count = gShared->cpCount;
        if (count > MDB_CP_COUNT && from < count - MDB_CP_COUNT) from = count - MDB_CP_COUNT;
        reply(ctx, "200-CP seq tick name");
        for (unsigned long k = from; k < count; k++)
            DLine(reply, ctx, "%lu %lu %s", k, gShared->cp[k % MDB_CP_COUNT].tick, gShared->cp[k % MDB_CP_COUNT].name);
        snprintf(line, sizeof line, "200 next=%lu", count);
        reply(ctx, line);
    } else if (!strcmp(sub, "MEM")) {
        unsigned long from = strtoul(rest, NULL, 10), count = gShared->memCount;
        if (count > MDB_MEM_COUNT && from < count - MDB_MEM_COUNT) from = count - MDB_MEM_COUNT;
        reply(ctx, "200-MEM tick source partition free maxblock");
        for (unsigned long k = from; k < count && k < from + 400; k++) {
            MdbMemSample *m = &gShared->mem[k % MDB_MEM_COUNT];
            DLine(reply, ctx, "%lu %s %ld %ld %ld", m->tick, m->source == MDB_MEM_APP ? "app" : "agent",
                 m->partition, m->freeMem, m->maxBlock);
        }
        snprintf(line, sizeof line, "200 next=%lu", count < from + 400 ? count : from + 400);
        reply(ctx, line);
    } else if (!strcmp(sub, "VARS")) {
        char value[256];
        reply(ctx, "200-VARS name type value");
        for (int k = 0; gShared->appState == MDB_APP_RUNNING && k < gShared->varCount && k < MDB_VAR_COUNT; k++) {
            VarValue(&gShared->vars[k], value, sizeof value);
            DLine(reply, ctx, "%s %s %s", gShared->vars[k].name, TypeName(gShared->vars[k].type), value);
        }
        reply(ctx, "200 End");
    } else if (!strcmp(sub, "GET") || !strcmp(sub, "SET")) {
        char name[32], value[256];
        const char *space = strchr(rest, ' ');
        snprintf(name, sizeof name, "%.*s", space ? (int)(space - rest) : (int)strlen(rest), rest);
        const MdbVar *v = FindVar(name);
        if (!v || gShared->appState != MDB_APP_RUNNING) { reply(ctx, "550 no such variable (app running?)"); return; }
        if (sub[0] == 'S' && (!space || !SetVar(v, space + 1))) { reply(ctx, "501 DBG SET name value"); return; }
        VarValue(v, value, sizeof value);
        snprintf(line, sizeof line, "200 %s=%s", name, value);
        reply(ctx, line);
    } else if (!strcmp(sub, "CMD")) {
        if (gShared->appState != MDB_APP_RUNNING) { reply(ctx, "550 no app attached"); return; }
        if (gShared->cmdDone != gShared->cmdSeq) { reply(ctx, "450 previous command still pending"); return; }
        snprintf(gShared->cmd, MDB_CMD_SIZE, "%s", rest);
        gShared->reply[0] = 0;
        gShared->cmdSeq++;
        snprintf(line, sizeof line, "200 SEQ %lu", gShared->cmdSeq);
        reply(ctx, line);
    } else if (!strcmp(sub, "RESULT")) {
        unsigned long seq = strtoul(rest, NULL, 10);
        if (gShared->cmdDone < seq) { reply(ctx, "200 PENDING"); return; }
        snprintf(line, sizeof line, "200-RESULT %lu %ld", seq, gShared->cmdResult);
        reply(ctx, line);
        char *p = gShared->reply;
        while (*p) {
            char *nl = strchr(p, '\n');
            int len = nl ? (int)(nl - p) : (int)strlen(p);
            DLine(reply, ctx, "%.*s", len, p);
            p += len + (nl ? 1 : 0);
        }
        reply(ctx, "200 End");
    } else if (!strcmp(sub, "PROF")) {
        for (char *p = rest; *p; p++) *p = toupper((unsigned char)*p);
        if (!strcmp(rest, "ON")) {
            if (!gShared->profFuncs) gShared->profFuncs = (MdbProfFunc *)NewPtrSysClear(sizeof(MdbProfFunc) * MDB_PROF_FUNCS);
            if (!gShared->profEdges) gShared->profEdges = (MdbProfEdge *)NewPtrSysClear(sizeof(MdbProfEdge) * MDB_PROF_EDGES);
            if (!gShared->profFuncs || !gShared->profEdges) { reply(ctx, "550 no system heap for the profile"); return; }
            gShared->profReset = 1;
            gShared->profStartTick = TickCount();
            gShared->profOn = 1;
            reply(ctx, "200 profiling (app needs -finstrument-functions + MDB_Poll)");
        } else if (!strcmp(rest, "OFF")) {
            gShared->profOn = 0;
            reply(ctx, "200 profiling off");
        } else if (!strcmp(rest, "DUMP")) {
            char path[PATH_MAX_LEN];
            OSErr err = WriteProfile(path);
            if (err) snprintf(line, sizeof line, "550 profile not written (%d)", err);
            else snprintf(line, sizeof line, "200 %s", path);
            reply(ctx, line);
        } else {
            reply(ctx, "501 DBG PROF ON|OFF|DUMP");
        }
    } else if (!strcmp(sub, "CLEAR")) {
        gShared->logHead = 0;
        gShared->cpCount = 0;
        gShared->memCount = 0;
        reply(ctx, "200 cleared");
    } else {
        reply(ctx, "501 DBG STATE|LOG from|CP from|MEM from|VARS|GET n|SET n v|CMD text|RESULT seq|PROF ON/OFF/DUMP|CLEAR");
    }
}
