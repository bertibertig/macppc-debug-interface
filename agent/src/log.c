#include "agent.h"
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <Events.h>

#define LOG_LINES 64
#define LOG_WIDTH 120

static char gLog[LOG_LINES][LOG_WIDTH];
static int gLogStart = 0, gLogCount = 0;
extern void UIInvalidate(void);

void StatusDirty(void) { UIInvalidate(); }

void LogLine(const char *fmt, ...)
{
    char line[LOG_WIDTH];
    unsigned long t = TickCount() / 60;
    va_list ap;
    int n = snprintf(line, sizeof line, "%02lu:%02lu:%02lu ", (t / 3600) % 100, (t / 60) % 60, t % 60);
    va_start(ap, fmt);
    vsnprintf(line + n, sizeof line - n, fmt, ap);
    va_end(ap);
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
