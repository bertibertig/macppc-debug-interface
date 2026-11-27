/* Shared debug area between MacDbgAgent and apps linked with the macdbg
   client library (client/macdbg.c).

   The agent allocates it once in the system heap and publishes it as the
   Gestalt value 'MDbg'. It survives the app (and an agent update), so the
   last log lines, checkpoints and the profile of a crashed app can still be
   read. Classic Mac OS multitasks cooperatively, so the app writes and the
   agent reads without locks; counters only grow, readers keep their own
   cursor. All fields are big endian (PowerPC). */
#ifndef MDBSHARED_H
#define MDBSHARED_H

#include <Processes.h>

#define MDB_GESTALT 'MDbg'
#define MDB_MAGIC 'MDbS'
#define MDB_VERSION 1

#define MDB_LOG_SIZE 32768u /* power of two */
#define MDB_CP_COUNT 64u
#define MDB_MEM_COUNT 512u
#define MDB_VAR_COUNT 64
#define MDB_CMD_SIZE 256
#define MDB_REPLY_SIZE 1024
#define MDB_PROF_FUNCS 2048u /* power of two */
#define MDB_PROF_EDGES 4096u /* power of two */

enum { MDB_APP_NONE = 0, MDB_APP_RUNNING = 1, MDB_APP_EXITED = 2, MDB_APP_CRASHED = 3 };
enum { MDB_T_I8 = 1, MDB_T_I16, MDB_T_I32, MDB_T_U8, MDB_T_U16, MDB_T_U32, MDB_T_F32, MDB_T_F64, MDB_T_STR };
enum { MDB_MEM_AGENT = 0, MDB_MEM_APP = 1 };

typedef struct {
    unsigned long tick;
    char name[28];
} MdbCheckpoint;

typedef struct {
    unsigned long tick;
    unsigned char source;   /* MDB_MEM_AGENT: Process Manager view, MDB_MEM_APP: heap from inside */
    unsigned char pad[3];
    long partition;         /* bytes (agent) / heap zone size (app) */
    long freeMem;           /* bytes free */
    long maxBlock;          /* largest free block (app only) */
} MdbMemSample;

typedef struct {
    char name[24];
    short type;             /* MDB_T_* */
    short size;             /* bytes (strings: buffer size) */
    void *addr;
} MdbVar;

/* times in PowerPC timebase units; profTb/profUs below convert them */
typedef struct {
    void *fn;               /* as passed to __cyg_profile_func_enter */
    unsigned long calls;
    unsigned long long incl;/* inclusive time */
    unsigned long long self;/* exclusive time */
} MdbProfFunc;

typedef struct {
    void *caller, *callee;
    unsigned long calls;
    unsigned long pad;
    unsigned long long incl;
} MdbProfEdge;

typedef struct {
    OSType magic;
    short version;
    short pad0;
    unsigned long headerSize;       /* sizeof(MdbShared), for sanity checks */

    /* the app currently attached (written by the client library) */
    ProcessSerialNumber appPSN;
    char appName[32];
    volatile long appState;         /* MDB_APP_* */
    unsigned long appStartTick;
    unsigned long appEndTick;
    unsigned long attachCount;      /* increments on every MDB_Init */
    void *anchor;                   /* &MDB_Init in the app: relocates profile addresses */

    /* log ring: lines end with '\n' */
    volatile unsigned long logHead; /* total bytes ever written */
    char log[MDB_LOG_SIZE];

    /* checkpoints ring */
    volatile unsigned long cpCount;
    MdbCheckpoint cp[MDB_CP_COUNT];

    /* memory samples ring */
    volatile unsigned long memCount;
    MdbMemSample mem[MDB_MEM_COUNT];

    /* variables the app exposes for reading/writing */
    volatile short varCount;
    short pad1;
    MdbVar vars[MDB_VAR_COUNT];

    /* command mailbox host -> app: agent fills cmd and bumps cmdSeq; the app
       (MDB_Poll) runs its handler, fills reply and sets cmdDone = cmdSeq */
    volatile unsigned long cmdSeq, cmdDone;
    volatile long cmdResult;
    char cmd[MDB_CMD_SIZE];
    char reply[MDB_REPLY_SIZE];

    /* profiler (gcc -finstrument-functions): tables live in the system heap
       too, so they outlive the app */
    volatile long profOn;           /* set by the agent (SITE DBG PROF ON) */
    volatile long profReset;        /* agent asks the app to clear */
    unsigned long profStartTick;
    volatile unsigned long profDropped; /* table full / stack too deep */
    /* calibration, refreshed by MDB_Poll: timebase and Microseconds() at
       profile start and now -> timebase units per microsecond */
    unsigned long long profTb0, profUs0, profTb1, profUs1;
    MdbProfFunc *profFuncs;         /* MDB_PROF_FUNCS entries */
    MdbProfEdge *profEdges;         /* MDB_PROF_EDGES entries */
} MdbShared;

#endif
