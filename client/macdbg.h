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

#ifdef __cplusplus
}
#endif
#endif
