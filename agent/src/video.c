/* Screen and sound recording (SITE VIDEO, docs/PROTOCOL.md).

   Who takes the pictures: an app that calls MDB_Frame hands over its own
   (from RAM, at the right moment, with sound); for everything else the agent
   reads the main screen whenever the app in front lets it run. Reading video
   memory is slow, so that is done in short slices.

   doc mode: pictures go out over the network while recording (VIDEO STREAM).
   bench mode: nothing is sent; they stay in RAM until the host has stopped
   the recording, and a full ring ends the pictures instead of waiting. */
#include "agent.h"
#include "../../client/mdbrec.h"
#include <Gestalt.h>
#include <Memory.h>
#include <Quickdraw.h>
#include <Events.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define AUDIO_SIZE (512L * 1024)
#define PREV_SIZE (640L * 480 * 2)
#define SLICE_DOC 8000          /* us of reading the screen in one go */
#define SLICE_BENCH 2000
#define NO_READER 1800          /* ticks a doc recording goes on without anybody fetching it */
#define MAX_BENCH (60L * 60 * 60) /* a forgotten benchmark recording ends after an hour */

static MdrShared *gRec;
static Handle gRingMem, gPrevMem;
static unsigned long gReaderTick, gStartTick;
static int gByUser;             /* started by the user: their tick does not end it */
static int gScreen;             /* the agent takes the pictures right now */

static void Free(void)
{
    if (!gRec) return;
    gRec->on = 0;
    gRec->pic = NULL;
    gRec->ring = NULL;
    gRec->prev = NULL;
    gRec->size = gRec->head = gRec->tail = 0;
    if (gRec->audio) DisposePtr((Ptr)gRec->audio);
    gRec->audio = NULL;
    if (gRingMem) { HUnlock(gRingMem); DisposeHandle(gRingMem); }
    if (gPrevMem) { HUnlock(gPrevMem); DisposeHandle(gPrevMem); }
    gRingMem = gPrevMem = NULL;
}

void VideoInit(void)
{
    long value = 0;
    if (Gestalt(MDR_GESTALT, &value) == noErr && value) {
        MdrShared *old = (MdrShared *)value;
        if (old->magic == MDR_MAGIC && old->version == MDR_VERSION && old->headerSize == sizeof(MdrShared)) {
            /* of an agent that is gone, and its temporary memory with it */
            gRec = old;
            gRec->on = 0;
            Free();
            return;
        }
    }
    MdrShared *r = (MdrShared *)NewPtrSysClear(sizeof(MdrShared));
    if (!r) return;
    r->magic = MDR_MAGIC;
    r->version = MDR_VERSION;
    r->headerSize = sizeof(MdrShared);
    if (value ? ReplaceGestaltValue(MDR_GESTALT, (long)r) : NewGestaltValue(MDR_GESTALT, (long)r)) {
        DisposePtr((Ptr)r);
        return;
    }
    gRec = r;
}

void VideoShutdown(void) { Free(); }

static void Stop(const char *why)
{
    if (!gRec || !gRec->on) return;
    gRec->on = 0;
    MdrEnd(gRec);
    LogLine("recording ends (%s): %lu pictures", why, gRec->frames);
}

static Handle Temp(long size)
{
    OSErr err;
    Handle h = TempNewHandle(size, &err);
    if (!h || err) return NULL;
    HLock(h);
    return h;
}

static void Start(char *args, ReplyFn reply, void *ctx)
{
    long fps100 = 0, budget = 0, step = 0, kb = 0, audio = -1, size;
    int bench = 0;
    char line[200];
    for (char *p = strtok(args, " "); p; p = strtok(NULL, " ")) {
        if (!strcmp(p, "mode=bench")) bench = 1;
        else if (!strncmp(p, "fps100=", 7)) fps100 = atol(p + 7);
        else if (!strncmp(p, "budget=", 7)) budget = atol(p + 7);
        else if (!strncmp(p, "step=", 5)) step = atol(p + 5);
        else if (!strncmp(p, "mem=", 4)) kb = atol(p + 4);
        else if (!strncmp(p, "audio=", 6)) audio = atol(p + 6);
    }
    if (gRec->on) { reply(ctx, "450 already recording"); return; }
    if (fps100 <= 0) fps100 = bench ? 200 : 3000;
    if (budget <= 0 || budget > 1000) budget = bench ? 5 : 300;
    if (audio < 0) audio = !bench;
    Free();
    {   /* a game started later needs the memory: a quarter of it at most */
        Size grow;
        long most = TempMaxMem(&grow) / 4, want = kb > 0 ? kb * 1024 : (bench ? 16L : 4L) * 1024 * 1024;
        Rect b = (**(**GetMainDevice()).gdPMap).bounds;
        long prev = PREV_SIZE, full = (long)(b.right - b.left) * (b.bottom - b.top) * 2;
        if (step == 1 && full > prev) prev = full;
        if (kb <= 0 && want > most) want = most;
        size = want & ~1023L;
        if (size < 2 * prev) size = 2 * prev; /* one whole picture must fit */
        gRingMem = Temp(size);
        gPrevMem = gRingMem ? Temp(prev) : NULL;
        if (!gPrevMem) { Free(); reply(ctx, "452 not enough memory for a recording"); return; }
        gRec->prevSize = prev;
    }
    gRec->ring = (unsigned char *)*gRingMem;
    gRec->prev = (unsigned short *)*gPrevMem;
    gRec->size = size;
    gRec->prevW = gRec->prevH = gRec->prevStep = gRec->full = 0;
    gRec->audioHead = gRec->audioTail = 0;
    gRec->audioSize = AUDIO_SIZE;
    if (audio) gRec->audio = (unsigned char *)NewPtrSysClear(AUDIO_SIZE);
    gRec->mode = bench ? MDR_BENCH : MDR_DOC;
    gRec->interval = 100000000UL / fps100;
    gRec->budget = budget;
    gRec->step = step;
    gRec->frames = gRec->same = gRec->dropped = gRec->worst = gRec->audioFrames = gRec->audioLost = 0;
    gRec->cost = 0;
    gRec->hookTick = TickCount() - 30; /* half a second for an app to come first */
    gRec->start = gRec->next = MdrMicros();
    gRec->agentTick = gReaderTick = gStartTick = TickCount();
    gScreen = 0;
    gRec->on = 1; /* last: now the apps may write */
    snprintf(line, sizeof line, "200 recording mode=%s ring=%ld audio=%d", bench ? "bench" : "doc", size,
             gRec->audio != NULL);
    LogLine("%s", line + 4);
    reply(ctx, line);
}

static void State(ReplyFn reply, void *ctx)
{
    char line[400];
    unsigned long ms = gRec->ring ? (unsigned long)((MdrMicros() - gRec->start) / 1000) : 0;
    snprintf(line, sizeof line,
             "200 on=%ld mode=%s elapsed_ms=%lu frames=%lu same=%lu dropped=%lu full=%d cost_us=%lu worst_us=%lu "
             "pending=%lu bytes=%lu hook=%d audio_frames=%lu audio_lost=%lu",
             gRec->on, gRec->mode == MDR_BENCH ? "bench" : "doc", ms, gRec->frames, gRec->same, gRec->dropped,
             gRec->full, (unsigned long)gRec->cost, gRec->worst, gRec->head - gRec->tail, gRec->head,
             TickCount() - gRec->hookTick < 120, gRec->audioFrames, gRec->audioLost);
    reply(ctx, line);
}

void VideoCommand(char *args, ReplyFn reply, void *ctx)
{
    if (!gRec) { reply(ctx, "550 no recording area (system heap full)"); return; }
    if (!strncasecmp(args, "START", 5)) {
        Start(args + 5, reply, ctx);
    } else if (!strcasecmp(args, "STOP")) {
        Stop("host");
        State(reply, ctx);
    } else if (!strcasecmp(args, "FREE")) {
        Free();
        reply(ctx, "200 OK");
    } else if (!args[0] || !strcasecmp(args, "STATE")) {
        State(reply, ctx);
    } else {
        reply(ctx, "501 VIDEO START [mode=doc|bench fps100= budget= step= mem= audio=]|STOP|STATE|STREAM|FREE");
    }
}

/* For net.c: the next bytes of the recording. 0 = none yet, -1 = all sent. */
long VideoTake(unsigned char *to, long max)
{
    if (!gRec || !gRec->ring) return -1;
    gReaderTick = TickCount();
    unsigned long at = gRec->tail % gRec->size, have = gRec->head - gRec->tail;
    if (!have) return gRec->on ? 0 : -1;
    if (have > (unsigned long)max) have = max;
    if (have > gRec->size - at) have = gRec->size - at;
    BlockMoveData(gRec->ring + at, to, have);
    gRec->tail += have;
    return have;
}

void VideoByUser(int user) { if (gRec && !gRec->on) gByUser = user; }

int VideoReady(void) { return gRec && gRec->ring; }

/* Ticks the agent may sleep at most because of a recording, -1 = no opinion. */
long VideoSleep(void)
{
    if (!gRec || !gRec->on) return -1;
    if (gRec->mode == MDR_DOC) return gRec->pic || gRec->head - gRec->tail > 65536 ? 0 : 1;
    if (!gScreen || gRec->full) return -1; /* the app does it all */
    if (gRec->pic) return 1;
    unsigned long long now = MdrMicros();
    long ticks = gRec->next > now ? (long)((gRec->next - now) / 16667) : 1;
    return ticks < 1 ? 1 : ticks > 60 ? 60 : ticks;
}

void VideoIdle(void)
{
    if (!gRec || !gRec->on) return;
    unsigned long now = TickCount();
    gRec->agentTick = now;
    if (!gByUser && AccessUserHas()) { Stop("the user took the Mac"); Free(); return; }
    if (gRec->mode == MDR_DOC && now - gReaderTick > NO_READER) { Stop("nobody fetches it"); Free(); return; }
    if (gRec->mode == MDR_BENCH && now - gStartTick > MAX_BENCH) { Stop("an hour is over"); return; }
    int screen = now - gRec->hookTick > 60;
    if (screen != gScreen) {
        gScreen = screen;
        gRec->pic = NULL;
    }
    if (!screen) { MdrFlushAudio(gRec); return; }
    if (!gRec->pic) {
        MdrFlushAudio(gRec);
        if (!MdrDue(gRec)) return;
        Rect b = (**(**GetMainDevice()).gdPMap).bounds;
        if (!MdrBegin(gRec, b.right - b.left, b.bottom - b.top)) return;
    }
    MdrRows(gRec, NULL, 0, 0, gRec->mode == MDR_BENCH ? SLICE_BENCH : SLICE_DOC);
}
