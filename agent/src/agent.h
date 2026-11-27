/* MacDbgAgent - FTP server and debug agent for classic Mac OS (PowerPC,
   Open Transport). Mac OS 8.6 - 9.2.2 and the Classic environment.
   See docs/PROTOCOL.md. */
#ifndef AGENT_H
#define AGENT_H

#include <Files.h>
#include <OpenTransport.h>
#include <OpenTransportProviders.h>
#include <Processes.h>

#define AGENT_VERSION "0.1.0"
#define AGENT_CREATOR 'MDbA'
#define MAX_SESSIONS 4
#define IN_SIZE 1024
#define OUT_SIZE 16384
#define XFER_SIZE 16384
#define PATH_MAX_LEN 256

/* ---- prefs ---- */
typedef struct {
    unsigned short port;
    unsigned short pasvLow, pasvHigh;
    char password[64];
    long idleSleep;
} Prefs;
extern Prefs gPrefs;

/* ---- globals ---- */
extern int gQuit;
extern unsigned long gQuietUntil;
extern short gAppVRef;  /* agent's own folder */
extern long gAppDirID;
extern char gStatusLine[128];
extern int gTransferring;

/* ---- log.c ---- */
void LogLine(const char *fmt, ...);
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
typedef void (*ReplyFn)(void *ctx, const char *text);
void SiteCommand(const char *args, const char *cwd, ReplyFn reply, void *ctx, int *forkMode);
void SiteIdle(void);
int SiteBusy(void);
void SiteShutdown(void);

#endif
