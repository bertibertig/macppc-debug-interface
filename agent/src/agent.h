/* MacDbgAgent - FTP server and debug agent for classic Mac OS (PowerPC,
   Open Transport). Mac OS 8.6 - 9.2.2 and the Classic environment.
   See docs/PROTOCOL.md. */
#ifndef AGENT_H
#define AGENT_H

#include <Files.h>
#include <OpenTransport.h>
#include <OpenTransportProviders.h>
#include <Processes.h>
#include <Windows.h>

#define AGENT_VERSION "0.4.1"
#ifndef AGENT_BUILD
#define AGENT_BUILD "dev"
#endif
#define AGENT_CREATOR 'MDbA'
#define MAX_SESSIONS 4
#define IN_SIZE 1024
#define OUT_SIZE 16384
#define XFER_SIZE 16384
#define PATH_MAX_LEN 256

typedef void (*ReplyFn)(void *ctx, const char *text);

/* ---- prefs ---- */
typedef struct {
    unsigned short port;
    unsigned short pasvLow, pasvHigh;
    char password[64];
    long idleSleep;
    unsigned short launchapplPort;  /* LaunchAPPL-compatible listener, 0 = off */
    char projectDir[PATH_MAX_LEN];  /* FTP path of the selected project ("" = agent folder) */
    char projectApp[64];            /* name LaunchAPPL uploads get ("" = Retro68App) */
    char projectName[64];
    int launchapplTakeover;         /* quit a LaunchAPPLServer holding the port */
    int autostart;                  /* launch the project app when the Mac boots */
    long autostartDelay;            /* seconds after the agent started */
    char autostartPath[PATH_MAX_LEN]; /* "" = project_dir/project_app */
    int keepAwake;                  /* 1 = keep the Mac out of system sleep (display may sleep) */
    int stopIndexing;               /* 1 = no Sherlock indexing while the agent runs (indexing.c) */
    int inUse;                      /* the user's tick: no session gets on (access.c; not a SITE PREF) */
    char accessId[12];              /* names this copy of the prefs to the host */
} Prefs;
int SetPref(const char *key, const char *value); /* main.c: 0 = unknown key */
extern Prefs gPrefs;
void SavePrefs(void);

/* ---- globals ---- */
extern int gQuit;
extern int gQuitAlone;   /* only the agent quits, the Mac stays on: indexing may come back */
extern unsigned long gQuietUntil;
extern short gAppVRef;  /* agent's own folder */
extern long gAppDirID;
/* Prefs, profile dumps, screenshots: the system Preferences folder. Not the
   agent's folder - that is Startup Items, and the Finder opens every
   document there at boot (SimpleText would then hold the prefs open). */
extern short gDataVRef;
extern long gDataDirID;
extern char gStatusLine[128];
extern int gTransferring;

/* ---- log.c ---- */
void LogLine(const char *fmt, ...);
void LogKeep(const char *fmt, ...);     /* also into a file that survives a crash; writes to disk: rare events only */
void LogFileStart(void);                /* the last run's file becomes the old one */
int LogOld(void (*line)(void *ctx, const char *text), void *ctx);    /* the last run's file; 0 = none */
int LogCount(void);
const char *LogGet(int index); /* 0 = oldest */
void StatusDirty(void);

/* ---- strings ---- */
void CToP(const char *c, Str255 p);
void PToC(ConstStr255Param p, char *c);

/* ---- net.c ---- */
OSStatus NetInit(void);
void NetIdle(void);
void NetShutdown(void);
int NetSessionCount(void);
unsigned long NetLocalIP(void);
void NetStopSessions(const char *why); /* all but the user's: running transfers end, later commands get `why` */

EndpointRef NetOpenTCP(OSStatus *err);
EndpointRef NetOpenListener(OSStatus *err);
int NetIncoming(EndpointRef listener); /* 1 = a connection waits, 0 = none, -1 = listener is dead */
OSStatus NetBindPort(EndpointRef ep, unsigned short port, OTQLen qlen);
void NetCloseEp(EndpointRef *ep);
EndpointRef NetAcceptOn(EndpointRef listener, InetHost *peer, InetHost *local);
void NetIPString(InetHost ip, char *out);

/* ---- launch.c: Retro68 LaunchAPPL protocol into the project folder ---- */
void LaunchIdle(void);
int LaunchBusy(void);
void LaunchShutdown(void);
const char *LaunchStatus(void);

/* ---- dbg.c: shared debug area (client/mdbshared.h), crash/memory watch,
   input recorder ---- */
int DbgInit(void); /* 1 = new area: first agent start since boot */
void DbgIdle(void);
void DbgShutdown(void);
void AgentLaunch(const char *path, ReplyFn reply, void *ctx); /* site.c: "200 PSN ..." or "550 ..." */
const char *AutostartPath(void); /* main.c: resolved app path, "" = none */
void DbgWatch(const ProcessSerialNumber *psn, const char *name); /* app launched by the agent */
int DbgBusy(void);
void DbgCommand(const char *verb, const char *args, ReplyFn reply, void *ctx);
const char *DbgStatus(void);

/* ---- video.c: screen and sound recording (client/mdbrec.h) ---- */
void VideoInit(void);
void VideoIdle(void);
void VideoShutdown(void);
void VideoByUser(int user); /* whose the next recording is */
int VideoReady(void);
long VideoSleep(void);
long VideoTake(unsigned char *to, long max);
void VideoCommand(char *args, ReplyFn reply, void *ctx);

/* ---- access.c: who uses this Mac ---- */
int AccessUserHas(void);
void AccessToggle(void);
void AccessCancel(void);            /* asks first: only the second call within 5 s cancels */
int AccessPanelHeight(void);
void AccessPanelInit(WindowPtr w);
void AccessPanelDraw(void);
void AccessClick(Point local);
void AccessIdle(void);
void AccessCommand(char *rest, ReplyFn reply, void *ctx);
void AccessMenu(int ticked, int claims); /* main.c: the same in the File menu */

/* ---- indexing.c: Sherlock's indexing stays off while the agent runs ---- */
void IndexingIdle(void);
void IndexingRestore(void);
void IndexingCommand(const char *arg, ReplyFn reply, void *ctx);

/* ---- fs.c ---- */
enum { FORK_DATA = 0, FORK_RSRC = 1, FORK_MACB = 2 };
/* Normalizes `arg` relative to `cwd` into an absolute FTP path. */
void FsJoin(const char *cwd, const char *arg, char *out);
/* FTP path -> FSSpec. *isRoot = path is "/"; returns fnfErr for a missing
   leaf (spec still valid for creating it). */
OSErr FsSpec(const char *ftpPath, FSSpec *spec, int *isRoot);
OSErr FsDirID(const FSSpec *spec, long *dirID, int *isDir);
OSErr FsSpecToPath(short vRef, long dirID, ConstStr255Param name, char *out);
/* Appends a LIST (style 0) or MLSD (style 1) or NLST (style 2) listing. */
OSErr FsListing(const char *ftpPath, int style, Handle h);
OSErr FsInfo(const FSSpec *spec, CInfoPBRec *pb);
const char *FsErr(OSErr err);
void AppendHandle(Handle h, const char *text, long len);
void MacDateString(unsigned long secs, int mlsd, char *out);

/* ---- site.c ---- */
/* Handles SITE <args>; writes the full reply (with codes) via `reply`. */
void SiteCommand(const char *args, const char *cwd, ReplyFn reply, void *ctx, int *forkMode);
void SiteIdle(void);
int SiteBusy(void);
void SiteShutdown(void);
OSErr AgentQuitProcess(const ProcessSerialNumber *psn); /* Apple Event quit */
void AgentKey(short code, unsigned char ch);            /* key down and up for the front app */
/* Replaces the running agent with the app at newSpec and restarts. */
OSErr AgentStartUpdate(FSSpec newSpec);

#endif
