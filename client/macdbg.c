/* macdbg client library - see macdbg.h. Must not be compiled with
   -finstrument-functions itself (every function is marked anyway). */
#include "macdbg.h"
#include "mdbrec.h"
#include <Gestalt.h>
#include <Memory.h>
#include <Processes.h>
#include <Timer.h>
#include <Events.h>
#include <Quickdraw.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NOINST __attribute__((no_instrument_function))

static MdbShared *g;
static MdrShared *gRec;
static MDB_CommandFn gHandler;
static int gQuit;
static unsigned long gNextMem;

NOINST static unsigned long long Timebase(void)
{
    unsigned long hi, lo, hi2;
    do {
        __asm__ volatile("mftbu %0" : "=r"(hi));
        __asm__ volatile("mftb %0" : "=r"(lo));
        __asm__ volatile("mftbu %0" : "=r"(hi2));
    } while (hi != hi2);
    return ((unsigned long long)hi << 32) | lo;
}

NOINST static unsigned long long Micros(void)
{
    UnsignedWide w;
    Microseconds(&w);
    return ((unsigned long long)w.hi << 32) | w.lo;
}

NOINST int MDB_Attached(void) { return g != NULL; }

NOINST static void Append(const char *text, unsigned long len)
{
    unsigned long head = g->logHead;
    for (unsigned long i = 0; i < len; i++) g->log[(head + i) % MDB_LOG_SIZE] = text[i];
    g->logHead = head + len; /* publish whole lines only */
}

NOINST void MDB_Log(const char *fmt, ...)
{
    char text[480];
    int n;
    va_list ap;
    if (!g) return;
    n = snprintf(text, sizeof text, "%lu ", TickCount());
    va_start(ap, fmt);
    n += vsnprintf(text + n, sizeof text - n - 1, fmt, ap);
    va_end(ap);
    if (n > (int)sizeof text - 2) n = sizeof text - 2;
    for (int i = 0; i < n; i++) if (text[i] == '\n' || text[i] == '\r') text[i] = ' ';
    text[n++] = '\n';
    Append(text, n);
}

NOINST void MDB_Checkpoint(const char *name)
{
    if (!g) return;
    MdbCheckpoint *cp = &g->cp[g->cpCount % MDB_CP_COUNT];
    cp->tick = TickCount();
    snprintf(cp->name, sizeof cp->name, "%s", name);
    g->cpCount++;
    MDB_Log("checkpoint %s", name);
}

NOINST void MDB_AssertFail(const char *expr, const char *file, int line)
{
    const char *base = strrchr(file, '/');
    char name[28];
    MDB_Log("ASSERT failed: %s at %s:%d", expr, base ? base + 1 : file, line);
    snprintf(name, sizeof name, "assert:%s:%d", base ? base + 1 : file, line);
    MDB_Checkpoint(name);
}

NOINST void MDB_Var(const char *name, int type, void *addr, int size)
{
    if (!g || g->varCount >= MDB_VAR_COUNT) return;
    for (int i = 0; i < g->varCount; i++) {
        if (!strcmp(g->vars[i].name, name)) { /* re-register */
            g->vars[i].type = type; g->vars[i].size = size; g->vars[i].addr = addr;
            return;
        }
    }
    MdbVar *v = &g->vars[g->varCount];
    snprintf(v->name, sizeof v->name, "%s", name);
    v->type = type;
    v->size = size;
    v->addr = addr;
    g->varCount++;
}

NOINST void MDB_SetCommandHandler(MDB_CommandFn fn) { gHandler = fn; }
NOINST int MDB_QuitRequested(void) { return gQuit; }

NOINST static void SampleMemory(void)
{
    THz zone = ApplicationZone();
    MdbMemSample *m = &g->mem[g->memCount % MDB_MEM_COUNT];
    m->tick = TickCount();
    m->source = MDB_MEM_APP;
    m->partition = (long)((Ptr)zone->bkLim - (Ptr)zone);
    m->freeMem = FreeMem();
    m->maxBlock = MaxBlock();
    g->memCount++;
}

NOINST static int BuiltIn(const char *cmd, char *reply, int size)
{
    if (!strcmp(cmd, "ping")) { snprintf(reply, size, "pong %s", g->appName); return 0; }
    if (!strcmp(cmd, "quit")) { gQuit = 1; snprintf(reply, size, "quit requested"); return 0; }
    if (!strcmp(cmd, "mem")) {
        THz zone = ApplicationZone();
        snprintf(reply, size, "heap=%ld free=%ld maxblock=%ld stack=%ld",
                 (long)((Ptr)zone->bkLim - (Ptr)zone), FreeMem(), MaxBlock(), StackSpace());
        return 0;
    }
    return -1;
}

static void ProfReset(void);

NOINST void MDB_Poll(void)
{
    if (!g) return;
    if (g->cmdSeq != g->cmdDone) {
        unsigned long seq = g->cmdSeq;
        char cmd[MDB_CMD_SIZE];
        snprintf(cmd, sizeof cmd, "%s", g->cmd);
        g->reply[0] = 0;
        int result = BuiltIn(cmd, g->reply, MDB_REPLY_SIZE);
        if (result == -1) {
            result = gHandler ? gHandler(cmd, g->reply, MDB_REPLY_SIZE) : -1;
            if (result == -1 && !g->reply[0]) snprintf(g->reply, MDB_REPLY_SIZE, "unknown command");
        }
        g->cmdResult = result;
        g->cmdDone = seq;
        MDB_Log("command '%s' -> %d", cmd, result);
    }
    unsigned long now = TickCount();
    if (now >= gNextMem) {
        gNextMem = now + 60;
        SampleMemory();
    }
    if (g->profReset) ProfReset();
    if (g->profOn) {
        g->profTb1 = Timebase();
        g->profUs1 = Micros();
    }
}

NOINST void MDB_Shutdown(void)
{
    if (!g || g->appState != MDB_APP_RUNNING) return;
    MDB_Log("clean exit");
    g->appState = MDB_APP_EXITED;
    g->appEndTick = TickCount();
    g->varCount = 0; /* addresses die with the app */
    g->profOn = 0;
}

NOINST int MDB_Init(const char *appName)
{
    long value = 0;
    if (Gestalt(MDR_GESTALT, &value) == noErr && value) {
        MdrShared *r = (MdrShared *)value;
        if (r->magic == MDR_MAGIC && r->version == MDR_VERSION && r->headerSize == sizeof(MdrShared)) gRec = r;
    }
    value = 0;
    if (Gestalt(MDB_GESTALT, &value) != noErr || !value) return 0;
    MdbShared *s = (MdbShared *)value;
    if (s->magic != MDB_MAGIC || s->version != MDB_VERSION || s->headerSize != sizeof(MdbShared)) return 0;
    g = s;
    ProcessSerialNumber psn = {0, kCurrentProcess};
    GetCurrentProcess(&psn);
    g->appPSN = psn;
    if (appName) {
        snprintf(g->appName, sizeof g->appName, "%s", appName);
    } else {
        ProcessInfoRec info;
        Str255 name;
        memset(&info, 0, sizeof info);
        info.processInfoLength = sizeof info;
        info.processName = name;
        GetProcessInformation(&psn, &info);
        snprintf(g->appName, sizeof g->appName, "%.*s", name[0], (char *)name + 1);
    }
    g->varCount = 0;
    g->cmdDone = g->cmdSeq; /* drop commands meant for an earlier run */
    g->appStartTick = TickCount();
    g->appEndTick = 0;
    g->anchor = (void *)MDB_Init;
    g->attachCount++;
    g->appState = MDB_APP_RUNNING;
    atexit(MDB_Shutdown);
    MDB_Log("attached %s (macdbg client)", g->appName);
    SampleMemory();
    return 1;
}

/* ----------------------------------------------------------------- recording */

NOINST void MDB_Frame(const void *pixels, long rowBytes, int width, int height, int depth)
{
    MdrShared *r = gRec;
    if (!r || !r->on) return;
    unsigned long now = TickCount();
    if (now - r->agentTick > MDR_STALE_TICKS) return;
    if (now - r->hookTick > 60) r->pic = NULL; /* the agent may have been in the middle of one */
    r->hookTick = now;
    if (!MdrDue(r)) return;
    MdrFlushAudio(r);
    if (!pixels) {
        Rect b = (**(**GetMainDevice()).gdPMap).bounds;
        width = b.right - b.left;
        height = b.bottom - b.top;
    }
    if (MdrBegin(r, width, height)) MdrRows(r, pixels, rowBytes, depth, 0);
}

NOINST static void ToAudio(MdrShared *r, unsigned long at, const void *from, unsigned long n)
{
    unsigned long pos = at % r->audioSize, first = r->audioSize - pos;
    if (first > n) first = n;
    memcpy(r->audio + pos, from, first);
    memcpy(r->audio, (const char *)from + first, n - first);
}

NOINST void MDB_Audio(const void *pcm, long frames, long rate, int channels, int bits)
{
    MdrShared *r = gRec;
    unsigned long h[4], bytes, need;
    if (!r || !r->on || !r->audio || frames <= 0) return;
    bytes = (unsigned long)frames * channels * (bits / 8);
    need = sizeof h + ((bytes + 15) & ~15UL);
    if (need > r->audioSize - (r->audioHead - r->audioTail)) { r->audioLost += bytes; return; }
    h[0] = (unsigned long)(MdrMicros() - r->start);
    h[1] = bytes;
    h[2] = rate;
    h[3] = ((unsigned long)channels << 16) | bits;
    ToAudio(r, r->audioHead, h, sizeof h);
    ToAudio(r, r->audioHead + sizeof h, pcm, bytes);
    r->audioFrames += frames;
    r->audioHead += need; /* last: the reader sees whole chunks only */
}

/* ------------------------------------------------------------------ profiler */

typedef struct {
    void *fn;
    unsigned long long start, child;
} Frame;

#define DEPTH 256
static Frame gStack[DEPTH];
static int gDepth;

NOINST static void ProfReset(void)
{
    if (g->profFuncs) memset(g->profFuncs, 0, sizeof(MdbProfFunc) * MDB_PROF_FUNCS);
    if (g->profEdges) memset(g->profEdges, 0, sizeof(MdbProfEdge) * MDB_PROF_EDGES);
    g->profDropped = 0;
    g->profTb0 = g->profTb1 = Timebase();
    g->profUs0 = g->profUs1 = Micros();
    g->profReset = 0;
}

NOINST static unsigned long Hash(void *a, void *b)
{
    return ((unsigned long)a >> 2) * 2654435761u ^ ((unsigned long)b >> 2) * 40503u;
}

NOINST static MdbProfFunc *Func(void *fn)
{
    unsigned long h = Hash(fn, 0);
    for (int probe = 0; probe < 16; probe++) {
        MdbProfFunc *f = &g->profFuncs[(h + probe) & (MDB_PROF_FUNCS - 1)];
        if (f->fn == fn) return f;
        if (!f->fn) { f->fn = fn; return f; }
    }
    return NULL;
}

NOINST static MdbProfEdge *Edge(void *caller, void *callee)
{
    unsigned long h = Hash(caller, callee);
    for (int probe = 0; probe < 16; probe++) {
        MdbProfEdge *e = &g->profEdges[(h + probe) & (MDB_PROF_EDGES - 1)];
        if (e->callee == callee && e->caller == caller) return e;
        if (!e->callee) { e->caller = caller; e->callee = callee; return e; }
    }
    return NULL;
}

NOINST void __cyg_profile_func_enter(void *fn, void *site)
{
    (void)site;
    if (!g) return;
    if (gDepth < DEPTH) {
        Frame *f = &gStack[gDepth];
        f->fn = fn;
        f->child = 0;
        f->start = Timebase();
    }
    gDepth++;
}

NOINST void __cyg_profile_func_exit(void *fn, void *site)
{
    (void)site;
    if (!g || gDepth == 0) return;
    gDepth--;
    if (gDepth >= DEPTH) return;
    Frame *f = &gStack[gDepth];
    if (f->fn != fn) { /* entered before MDB_Init or longjmp: resync */
        while (gDepth > 0 && gStack[gDepth].fn != fn) gDepth--;
        if (gStack[gDepth].fn != fn) { gDepth = 0; return; }
        f = &gStack[gDepth];
    }
    unsigned long long elapsed = Timebase() - f->start;
    if (gDepth > 0) gStack[gDepth - 1].child += elapsed;
    if (!g->profOn || !g->profFuncs) return;
    MdbProfFunc *pf = Func(fn);
    if (!pf) { g->profDropped++; return; }
    pf->calls++;
    pf->incl += elapsed;
    pf->self += elapsed > f->child ? elapsed - f->child : 0;
    MdbProfEdge *e = Edge(gDepth > 0 ? gStack[gDepth - 1].fn : NULL, fn);
    if (!e) { g->profDropped++; return; }
    e->calls++;
    e->incl += elapsed;
}
