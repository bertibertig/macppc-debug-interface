/* Who uses this Mac: the user's tick and the reservations of sessions, shown
   and changed in the panel below the log, kept in step with macdbg on the
   host (macdbg/access.py) by SITE ACCESS.

   The tick is kept in the prefs and enforced here: while it is set, only
   connections of the user (SITE ACCESS USER) get anything done. The
   reservations are the host's: it sends the list, we show it. "Cancel" marks
   them cancelled until the host has taken them out of its list. */
#include "agent.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <Controls.h>
#include <Events.h>
#include <Fonts.h>
#include <Quickdraw.h>
#include <Windows.h>

/* ControlDefinitions.h does not compile without the Carbon help headers */
enum { kPushButton = 0, kCheckBox = 1 };

#define MAX_CLAIMS 6
#define PANEL_ROWS 3

typedef struct {
    char id[32], who[48], note[72];
    long left;            /* seconds from `at` on, 0 = until its job is over */
    long since;           /* seconds before `at` */
    unsigned long at;     /* TickCount when the host told us */
} Claim;

static Claim gClaims[MAX_CLAIMS], gNext[MAX_CLAIMS];
static int gCount, gNextCount;
static char gRev[16] = "-", gNextRev[16];
static char gCancelled[MAX_CLAIMS][32];
static int gCancelledCount;

static WindowPtr gWin;
static ControlHandle gTick, gCancel;
static unsigned long gSureUntil;  /* the first click on Cancel asks, the second one within 5 s does it */

int AccessUserHas(void) { return gPrefs.inUse; }

static long Left(const Claim *c) { return c->left - (long)((TickCount() - c->at) / 60); }

static void DropExpired(void)
{
    int n = 0;
    for (int i = 0; i < gCount; i++) {
        if (gClaims[i].left && Left(&gClaims[i]) <= 0) continue;
        if (n != i) gClaims[n] = gClaims[i];
        n++;
    }
    if (n != gCount) { gCount = n; StatusDirty(); }
}

static void ShowControls(void)
{
    if (!gWin) return;
    if (GetControlValue(gTick) != (gPrefs.inUse != 0)) SetControlValue(gTick, gPrefs.inUse != 0);
    HiliteControl(gCancel, gCount ? 0 : 255);
    if (!gCount) gSureUntil = 0;
    SetControlTitle(gCancel, gSureUntil ? "\pReally?" : "\pCancel");
    AccessMenu(gPrefs.inUse, gCount);
}

static void SetTick(int on, const char *where)
{
    on = on != 0;
    if (on == gPrefs.inUse) return;
    gPrefs.inUse = on;
    SavePrefs();
    LogKeep(on ? "in use by the user (%s): sessions are kept off" : "free for sessions again (%s)", where);
    if (on) NetStopSessions("450 MACDBG-IN-USE the user has ticked this Mac");
    ShowControls();
    StatusDirty();
}

void AccessToggle(void) { SetTick(!gPrefs.inUse, "here"); }

void AccessCancel(void)
{
    if (!gCount) return;
    if (!gSureUntil) {
        gSureUntil = TickCount() + 5 * 60;
    } else {
        gCancelledCount = 0;
        for (int i = 0; i < gCount; i++) strcpy(gCancelled[gCancelledCount++], gClaims[i].id);
        LogKeep("reservation cancelled here: %s", gClaims[0].who);
        gCount = 0;
        strcpy(gRev, "-");
        gSureUntil = 0;
        NetStopSessions("450 MACDBG-CANCELLED the user cancelled the reservation at the Mac");
    }
    ShowControls();
    StatusDirty();
}

/* ------------------------------------------------------------------ panel */

int AccessPanelHeight(void) { return 24 + PANEL_ROWS * 12; }

void AccessPanelInit(WindowPtr w)
{
    Rect r;
    int top = w->portRect.bottom - AccessPanelHeight();
    gWin = w;
    SetRect(&r, 6, top + 3, 330, top + 21);
    gTick = NewControl(w, &r, "\pI am using this Mac: keep sessions off", true, gPrefs.inUse != 0, 0, 1, kCheckBox, 0);
    SetRect(&r, w->portRect.right - 86, top + 3, w->portRect.right - 8, top + 21);
    gCancel = NewControl(w, &r, "\pCancel", true, 0, 0, 1, kPushButton, 0);
    ShowControls();
}

static void Span(long secs, char *out)
{
    if (secs < 60) strcpy(out, "under 1 min");
    else if (secs < 6000) sprintf(out, "%ld min", (secs + 30) / 60);
    else sprintf(out, "%ld h %02ld min", secs / 3600, secs % 3600 / 60);
}

static void Row(int y, const char *text)
{
    Str255 p;
    CToP(text, p);
    MoveTo(8, y);
    DrawString(p);
}

/* The caller has erased the window and set Monaco 9. */
void AccessPanelDraw(void)
{
    char line[200], left[24], since[24];
    int top = gWin->portRect.bottom - AccessPanelHeight(), y = top + 32;
    MoveTo(0, top);
    LineTo(gWin->portRect.right, top);
    if (!gCount)
        Row(y, gPrefs.inUse ? "No session gets on until you clear the tick." : "Not reserved: any session may use this Mac.");
    for (int i = 0; i < gCount && i < PANEL_ROWS; i++, y += 12) {
        Claim *c = &gClaims[i];
        if (i == PANEL_ROWS - 1 && gCount > PANEL_ROWS) {
            sprintf(line, "... and %d more", gCount - i);
            Row(y, line);
            break;
        }
        Span(c->since + (TickCount() - c->at) / 60, since);
        if (c->left) Span(Left(c), left);
        TextFace(bold);
        snprintf(line, sizeof line, "%.34s", c->who);
        Row(y, line);
        TextFace(normal);
        if (c->left) snprintf(line, sizeof line, "  %s left: %s", left, c->note);
        else snprintf(line, sizeof line, "  for %s: %s", since, c->note);
        Str255 p;
        CToP(line, p);
        DrawString(p);
    }
    TextFont(systemFont);
    TextSize(0);
    DrawControls(gWin);
    TextFont(kFontIDMonaco);
    TextSize(9);
}

void AccessClick(Point local)
{
    ControlHandle c;
    if (!FindControl(local, gWin, &c) || !c) return;
    if (!TrackControl(c, local, NULL)) return;
    if (c == gTick) AccessToggle();
    else if (c == gCancel) AccessCancel();
}

void AccessIdle(void)
{
    static unsigned long next;
    if (gSureUntil && TickCount() > gSureUntil) { gSureUntil = 0; ShowControls(); StatusDirty(); }
    if (TickCount() < next) return;
    next = TickCount() + 20 * 60;
    if (!gCount) return;
    DropExpired();
    ShowControls();
    StatusDirty(); /* the minutes */
}

/* ---------------------------------------------------------- SITE ACCESS */

static char *Field(char **p)
{
    char *start = *p, *tab = strchr(start, '\t');
    if (tab) { *tab = 0; *p = tab + 1; } else *p = start + strlen(start);
    return start;
}

static void TakeList(void)
{
    int kept = 0;
    memcpy(gClaims, gNext, sizeof gClaims);
    gCount = gNextCount;
    strcpy(gRev, gNextRev);
    /* cancelled ones the host has dropped are settled; one still in the list
       was sent before the host knew: it stays cancelled and is not shown */
    for (int k = 0; k < gCancelledCount; k++) {
        for (int i = 0; i < gCount; i++) {
            if (strcmp(gClaims[i].id, gCancelled[k])) continue;
            memmove(&gClaims[i], &gClaims[i + 1], (gCount - i - 1) * sizeof(Claim));
            gCount--;
            if (kept != k) strcpy(gCancelled[kept], gCancelled[k]);
            kept++;
            strcpy(gRev, "-");
            break;
        }
    }
    gCancelledCount = kept;
    ShowControls();
    StatusDirty();
}

/* (nothing)                 the state
   TICK old new              sets the tick if it still is `old`
   LIST rev count            a new list of reservations follows (0: none)
   CLAIM last TAB id TAB left TAB since TAB who TAB note   one of them; last = 1: show the list */
void AccessCommand(char *rest, ReplyFn reply, void *ctx)
{
    char line[80];
    int a, b;
    if (!rest[0]) {
        DropExpired();
        reply(ctx, "200-ACCESS");
        snprintf(line, sizeof line, " id=%s", gPrefs.accessId);
        reply(ctx, line);
        reply(ctx, gPrefs.inUse ? " user=1" : " user=0");
        snprintf(line, sizeof line, " rev=%s", gRev);
        reply(ctx, line);
        for (int i = 0; i < gCancelledCount; i++) {
            snprintf(line, sizeof line, " cancelled=%s", gCancelled[i]);
            reply(ctx, line);
        }
        reply(ctx, "200 End");
    } else if (sscanf(rest, "TICK %d %d", &a, &b) == 2) {
        if ((a != 0) != gPrefs.inUse) { reply(ctx, "550 changed at the Mac meanwhile"); return; }
        SetTick(b, "from macdbg");
        reply(ctx, "200 OK");
    } else if (sscanf(rest, "LIST %15s %d", gNextRev, &b) == 2) {
        gNextCount = 0;
        if (!b) TakeList();
        reply(ctx, "200 OK");
    } else if (!strncmp(rest, "CLAIM ", 6)) {
        char *p = rest + 6;
        Claim *c;
        int last;
        if (gNextCount >= MAX_CLAIMS) { reply(ctx, "550 too many"); return; }
        c = &gNext[gNextCount++];
        memset(c, 0, sizeof *c);
        last = atoi(Field(&p));
        snprintf(c->id, sizeof c->id, "%s", Field(&p));
        c->left = atol(Field(&p));
        c->since = atol(Field(&p));
        snprintf(c->who, sizeof c->who, "%s", Field(&p));
        snprintf(c->note, sizeof c->note, "%s", Field(&p));
        c->at = TickCount();
        if (last) TakeList();
        reply(ctx, "200 OK");
    } else {
        reply(ctx, "501 ACCESS [USER | TICK old new | LIST rev count | CLAIM last<TAB>id<TAB>left<TAB>since<TAB>who<TAB>note]");
    }
}
