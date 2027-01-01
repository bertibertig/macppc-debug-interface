/* macdbg client library: link into a port to talk to MacDbgAgent without
   any networking code in the game. Everything goes through the agent's
   shared debug area (Gestalt 'MDbg'); without a running agent every call is
   a cheap no-op, so release builds can keep it.

     MDB_Init("S4PPC");                 // once at start
     MDB_Log("loaded %s", map);         // live log, survives a crash
     MDB_Checkpoint("mission-loaded");  // scenario tests wait for these
     MDB_VAR(gold, MDB_T_I32);          // host: macdbg dbg_get / dbg_set
     MDB_SetCommandHandler(OnCommand);  // host: macdbg dbg_cmd "goto 3"
     ... main loop: MDB_Poll();         // commands, memory samples, profiler
     MDB_Shutdown();                    // clean exit (also via atexit)
     ... after each picture: MDB_Frame(buf, rowBytes, 640, 480, 16);
     ... after mixing sound: MDB_Audio(pcm, frames, 22050, 2, 16);

   Profiling: compile the game (not this file) with
     -finstrument-functions -finstrument-functions-exclude-file-list=macdbg
   and start it from the host with `macdbg profile_start`. */
#ifndef MACDBG_H
#define MACDBG_H

#include "mdbshared.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Returns 1 when the agent's debug area was found. */
int MDB_Init(const char *appName);
void MDB_Shutdown(void);
int MDB_Attached(void);

void MDB_Log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void MDB_Checkpoint(const char *name);
void MDB_AssertFail(const char *expr, const char *file, int line);
#define MDB_ASSERT(cond) ((cond) ? (void)0 : MDB_AssertFail(#cond, __FILE__, __LINE__))

/* Expose a variable: type MDB_T_I8 ... MDB_T_STR (size = buffer size). */
void MDB_Var(const char *name, int type, void *addr, int size);
#define MDB_VAR(var, type) MDB_Var(#var, (type), &(var), sizeof(var))

/* Host commands (`macdbg dbg_cmd`): return 0 = ok, other = error code;
   write an answer into reply. Built in: "ping", "mem", "quit"
   (sets MDB_QuitRequested). */
typedef int (*MDB_CommandFn)(const char *command, char *reply, int replySize);
void MDB_SetCommandHandler(MDB_CommandFn fn);
int MDB_QuitRequested(void);

/* Call once per frame / event loop pass. */
void MDB_Poll(void);

/* Recording (host: `macdbg video_start`). Both cost one comparison while
   nobody records.
   MDB_Frame: the finished picture, right after showing it. Hand over the
   buffer in RAM it was drawn in (16-bit xRGB1555, 32-bit xRGB8888 or 8-bit
   with the palette of the main screen), the pixels 4-byte aligned. NULL
   instead of a buffer reads the main screen (3D cards that draw into video
   memory): works, but reading video memory is slow.
   MDB_Audio: the mixed sound just handed to the Sound Manager, big-endian
   16-bit signed or 8-bit unsigned, interleaved. Allowed in a sound callback. */
void MDB_Frame(const void *pixels, long rowBytes, int width, int height, int depth);
void MDB_Audio(const void *pcm, long frames, long rate, int channels, int bits);

#ifdef __cplusplus
}
#endif
#endif
