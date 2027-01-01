/* Screen and sound recording: the area MacDbgAgent shares with the apps that
   hand over their pictures and sound (MDB_Frame, MDB_Audio in macdbg.h), and
   the encoder both use.

   The agent publishes the small MdrShared block (system heap, one per boot)
   as the Gestalt value 'MDrc'. It is apart from the debug area 'MDbg', whose
   size apps check, so apps built before this keep working.

   Cost is the point of the design: a picture is a copy of the changed 16x1
   pixel blocks into a RAM ring, nothing is compressed or sent by the game,
   and after every picture the recorder pauses until its share of the time is
   back below `budget`. Format of the ring: docs/PROTOCOL.md "SITE VIDEO". */
#ifndef MDBREC_H
#define MDBREC_H

#include <MacTypes.h>

#define MDR_GESTALT 'MDrc'
#define MDR_MAGIC 'MDrS'
#define MDR_VERSION 1
#define MDR_HEADER 32           /* every record starts with one and is a multiple of it long */
#define MDR_STALE_TICKS 1200    /* agent silent for 20 s: gone, its memory is not safe to write */

enum { MDR_DOC = 0, MDR_BENCH = 1 };

typedef struct {
    OSType magic;
    short version, pad0;
    unsigned long headerSize;           /* sizeof(MdrShared) */

    volatile long on;                   /* 1 = recording; the only field read while it is off */
    long mode;                          /* MDR_* */
    unsigned long interval;             /* us between pictures */
    unsigned long budget;               /* share of the time recording may take, in 1/1000 */
    long step;                          /* 0 = automatic, else every n-th pixel and line */
    volatile unsigned long agentTick;   /* the agent is alive */
    volatile unsigned long hookTick;    /* last MDB_Frame: the agent leaves the pictures to the app */

    unsigned char *ring;                /* records for the host */
    unsigned long size;
    volatile unsigned long head, tail;  /* bytes ever written / read */
    unsigned short *prev;               /* the last picture, for the comparison */
    unsigned long prevSize;
    short prevW, prevH, prevStep, full; /* full: ring ran over in benchmark mode, no more pictures */

    unsigned long long start, next;     /* Microseconds() of the start / earliest next picture */

    /* the picture being written (the agent does one in several slices) */
    unsigned char *pic, *out;
    unsigned long long picStart;
    unsigned long picCost;
    short picW, picH, picStep, picRow;
    long picKey, picChanged;

    unsigned char *audio;               /* ring of sound chunks (system heap: written at interrupt time) */
    unsigned long audioSize;
    volatile unsigned long audioHead, audioTail;

    /* counters for the report */
    unsigned long frames, same, dropped, worst;
    unsigned long long cost;            /* us spent recording pictures */
    volatile unsigned long audioFrames, audioLost;
} MdrShared;

#ifdef __cplusplus
extern "C" {
#endif

unsigned long long MdrMicros(void);
/* 1 = a picture may be taken now. */
int MdrDue(MdrShared *r);
/* One picture: Begin (0 = no room or too big), Rows until it returns 1, which
   has then written the record. pixels = NULL reads the main screen. */
int MdrBegin(MdrShared *r, int width, int height);
int MdrRows(MdrShared *r, const void *pixels, long rowBytes, int depth, unsigned long maxMicros);
/* Moves the sound chunks into the ring. Not at interrupt time. */
void MdrFlushAudio(MdrShared *r);
void MdrEnd(MdrShared *r);              /* end record with the time */

#ifdef __cplusplus
}
#endif
#endif
