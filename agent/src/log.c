#include "agent.h"
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <Events.h>
#include <OSUtils.h>

#define LOG_LINES 64
#define LOG_WIDTH 120

static char gLog[LOG_LINES][LOG_WIDTH];
static int gLogStart = 0, gLogCount = 0;
extern void UIInvalidate(void);

void StatusDirty(void) { UIInvalidate(); }

static void Add(const char *text)
{
    char line[LOG_WIDTH];
    unsigned long t = TickCount() / 60;
    snprintf(line, sizeof line, "%02lu:%02lu:%02lu %s", (t / 3600) % 100, (t / 60) % 60, t % 60, text);
    int slot = (gLogStart + gLogCount) % LOG_LINES;
    if (gLogCount == LOG_LINES) {
        slot = gLogStart;
        gLogStart = (gLogStart + 1) % LOG_LINES;
    } else {
        gLogCount++;
    }
    strncpy(gLog[slot], line, LOG_WIDTH - 1);
    gLog[slot][LOG_WIDTH - 1] = 0;
    StatusDirty();
}

void LogLine(const char *fmt, ...)
{
    char text[LOG_WIDTH];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(text, sizeof text, fmt, ap);
    va_end(ap);
    Add(text);
}

/* ---- the file: what happened before the Mac was restarted ---- */

static const unsigned char kLogName[] = "\pMacDbgAgent Log", kOldName[] = "\pMacDbgAgent Log.old";

void LogFileStart(void)
{
    FSSpec now, old;
    OSErr err = FSMakeFSSpec(gDataVRef, gDataDirID, kLogName, &now);
    if (FSMakeFSSpec(gDataVRef, gDataDirID, kOldName, &old) == noErr && err == noErr) FSpDelete(&old);
    if (err == noErr) FSpRename(&now, kOldName);
    if (FSMakeFSSpec(gDataVRef, gDataDirID, kLogName, &now) == fnfErr) FSpCreate(&now, 'ttxt', 'TEXT', 0);
}

void LogKeep(const char *fmt, ...)
{
    char text[LOG_WIDTH], line[LOG_WIDTH + 32];
    FSSpec spec;
    short ref;
    unsigned long secs;
    DateTimeRec d;
    long size;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(text, sizeof text, fmt, ap);
    va_end(ap);
    Add(text);
    if (FSMakeFSSpec(gDataVRef, gDataDirID, kLogName, &spec) != noErr || FSpOpenDF(&spec, fsRdWrPerm, &ref) != noErr) return;
    GetDateTime(&secs);
    SecondsToDate(secs, &d);
    size = snprintf(line, sizeof line, "%04d-%02d-%02d %02d:%02d:%02d %s\r", d.year, d.month, d.day, d.hour, d.minute, d.second, text);
    if (SetFPos(ref, fsFromLEOF, 0) == noErr) FSWrite(ref, &size, line);
    FSClose(ref);
    FlushVol(NULL, gDataVRef);
}

int LogOld(void (*line)(void *ctx, const char *text), void *ctx)
{
    static char text[8192];
    FSSpec spec;
    short ref;
    long size = 0, at = 0, from;
    if (FSMakeFSSpec(gDataVRef, gDataDirID, kOldName, &spec) != noErr || FSpOpenDF(&spec, fsRdPerm, &ref) != noErr) return 0;
    GetEOF(ref, &size);
    if (size > (long)sizeof text - 1) { SetFPos(ref, fsFromStart, size - (sizeof text - 1)); size = sizeof text - 1; }
    FSRead(ref, &size, text);
    FSClose(ref);
    text[size] = 0;
    for (from = 0; at < size; at++)
        if (text[at] == '\r') { text[at] = 0; line(ctx, text + from); from = at + 1; }
    return 1;
}

int LogCount(void) { return gLogCount; }

const char *LogGet(int index)
{
    if (index < 0 || index >= gLogCount) return "";
    return gLog[(gLogStart + index) % LOG_LINES];
}

void CToP(const char *c, Str255 p)
{
    size_t n = strlen(c);
    if (n > 255) n = 255;
    p[0] = (unsigned char)n;
    memcpy(p + 1, c, n);
}

void PToC(ConstStr255Param p, char *c)
{
    memcpy(c, p + 1, p[0]);
    c[p[0]] = 0;
}
