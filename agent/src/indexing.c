/* Keeps Sherlock's "Find by Content" indexing off while the agent runs: it
   takes hours, and disk and CPU time from whatever is being tested.

   Two programs do it (Mac OS 9.2.2):
   - FBC Indexing Scheduler ('fbcb', background only, started at boot from the
     Extensions folder) starts the indexer by the timetable set in Sherlock.
     It takes a normal quit event; started again when the agent quits.
   - Find by Content Indexing ('fbca') writes the index. While it works, it
     takes a quit event for a shutdown and asks whether to go on. Escape
     presses "Shut Down" there, which only sets the flags its Stop button sets:
     the index stays partial, the program quits, the Mac stays on. Unanswered,
     the alert goes on indexing after 90 s.
   Nothing on the disk is changed: neither Sherlock's settings nor an index. */
#include "agent.h"
#include <string.h>
#include <stdio.h>
#include <Events.h>

#define SCHEDULER 'fbcb'
#define INDEXER 'fbca'

static FSSpec gScheduler;           /* the one we quit */
static int gHaveScheduler;
static unsigned long gNextLook, gQuitSent, gStopUntil;
static int gStopping, gWaitLogged;

static int Find(OSType creator, ProcessSerialNumber *out, FSSpec *spec)
{
    ProcessSerialNumber psn = {0, kNoProcess};
    while (GetNextProcess(&psn) == noErr) {
        ProcessInfoRec info;
        memset(&info, 0, sizeof info);
        info.processInfoLength = sizeof info;
        info.processAppSpec = spec;
        if (GetProcessInformation(&psn, &info) == noErr && info.processSignature == creator) {
            *out = psn;
            return 1;
        }
    }
    return 0;
}

static int InFront(const ProcessSerialNumber *psn)
{
    ProcessSerialNumber front;
    Boolean same = false;
    return GetFrontProcess(&front) == noErr && SameProcess(&front, psn, &same) == noErr && same;
}

/* The indexer has to be in front for its alert. Taken there only from the
   Finder and the agent, never from a game or any other program. */
static int MayTakeFront(void)
{
    ProcessSerialNumber front;
    ProcessInfoRec info;
    memset(&info, 0, sizeof info);
    info.processInfoLength = sizeof info;
    if (GetFrontProcess(&front) != noErr || GetProcessInformation(&front, &info) != noErr) return 1;
    return info.processSignature == 'MACS' || info.processSignature == AGENT_CREATOR;
}

static void StopScheduler(void)
{
    ProcessSerialNumber psn;
    FSSpec spec;
    if (!Find(SCHEDULER, &psn, &spec) || AgentQuitProcess(&psn) != noErr) return;
    if (!gHaveScheduler) LogKeep("Sherlock indexing: scheduler stopped");
    gScheduler = spec;
    gHaveScheduler = 1;
}

/* One step per call; every step looks at the front process again. */
static void StopIndexer(void)
{
    ProcessSerialNumber psn;
    FSSpec spec;
    if (!Find(INDEXER, &psn, &spec)) {
        if (gStopping) LogKeep("Sherlock indexing: stopped");
        gStopping = gWaitLogged = 0;
        gStopUntil = 0;
        return;
    }
    if (!InFront(&psn)) {
        if (MayTakeFront()) SetFrontProcess(&psn);
        else if (!gWaitLogged) {
            gWaitLogged = 1;
            LogLine("Sherlock indexing: stopped once the program in front is done");
        }
        return;
    }
    if (!gStopping || TickCount() - gQuitSent > 100 * 60) { /* its alert is gone after 90 s */
        if (AgentQuitProcess(&psn) != noErr) return;
        if (!gStopping) LogLine("Sherlock indexing: stopping it");
        gStopping = 1;
        gQuitSent = TickCount();
    } else if (TickCount() - gQuitSent >= 2 * 60) {
        AgentKey(53, 0x1B); /* no alert yet: the progress window ignores it */
    }
}

void IndexingIdle(void)
{
    unsigned long now = TickCount();
    int asked = gStopUntil && now < gStopUntil;
    if (now < gNextLook || (now < gQuietUntil && !asked)) return;
    if (gPrefs.stopIndexing) StopScheduler();
    /* with the tick set the user may well have started it himself in Sherlock */
    if (asked || (gPrefs.stopIndexing && !AccessUserHas())) StopIndexer();
    else gStopping = 0;
    gNextLook = now + (gStopping || asked ? 60 : 5 * 60);
}

/* The agent quits or the setting is off: the timetable works again. Not when
   the Mac shuts down (main.c). */
void IndexingRestore(void)
{
    ProcessSerialNumber psn;
    FSSpec spec;
    LaunchParamBlockRec lp;
    if (!gHaveScheduler) return;
    gHaveScheduler = 0;
    if (Find(SCHEDULER, &psn, &spec)) return;
    memset(&lp, 0, sizeof lp);
    lp.launchBlockID = extendedBlock;
    lp.launchEPBLength = extendedBlockLen;
    lp.launchControlFlags = launchContinue | launchNoFileFlags | launchDontSwitch;
    lp.launchAppSpec = &gScheduler;
    OSErr err = LaunchApplication(&lp);
    LogKeep(err ? "Sherlock indexing: scheduler not started again (%d)" : "Sherlock indexing: scheduler started again", err);
}

/* INDEXING [STOP|OFF|ON]: OFF/ON = the setting (off is the default), STOP =
   end a running one now, whatever the setting and the tick say. */
void IndexingCommand(const char *arg, ReplyFn reply, void *ctx)
{
    ProcessSerialNumber psn;
    FSSpec spec;
    char line[120];
    if (!strcasecmp(arg, "OFF")) SetPref("stop_indexing", "1");
    else if (!strcasecmp(arg, "ON")) {
        SetPref("stop_indexing", "0");
        gStopUntil = 0;
        IndexingRestore();
    } else if (!strcasecmp(arg, "STOP")) gStopUntil = TickCount() + 180 * 60;
    else if (arg[0]) { reply(ctx, "501 INDEXING [STOP|OFF|ON]"); return; }
    if (arg[0]) gNextLook = 0;
    snprintf(line, sizeof line, "200 indexing=%s scheduler=%s indexer=%s", gPrefs.stopIndexing ? "off" : "on",
             Find(SCHEDULER, &psn, &spec) ? "running" : gHaveScheduler ? "stopped" : "none",
             !Find(INDEXER, &psn, &spec) ? "none" : gStopping || gStopUntil ? "stopping" : "running");
    reply(ctx, line);
}
