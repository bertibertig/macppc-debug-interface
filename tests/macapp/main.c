#include <Events.h>
#include <Files.h>
#include <Processes.h>
#include <stdio.h>
#include <string.h>

/* Files are created relative to the app's folder (the default directory at launch). */
static void Write(const char *name, const char *text)
{
    FILE *f = fopen(name, "w");
    if (f) { fputs(text, f); fclose(f); }
}

int main(void)
{
    char line[256];
    ProcessSerialNumber psn = {0, kCurrentProcess};
    ProcessInfoRec info;
    Str255 pname;
    FSSpec spec;
    memset(&info, 0, sizeof info);
    info.processInfoLength = sizeof info;
    info.processName = pname;
    info.processAppSpec = &spec;
    GetProcessInformation(&psn, &info);
    pname[pname[0] + 1] = 0;
    snprintf(line, sizeof line, "MacDbgTest running as '%s' (dir %ld)\r", (char *)pname + 1, (long)spec.parID);
    Write("MacDbgTest.log", line);
    Write("out", line);
    unsigned long until = TickCount() + 4 * 60;
    EventRecord ev;
    while (TickCount() < until) WaitNextEvent(everyEvent, &ev, 10, NULL);
    FILE *f = fopen("MacDbgTest.log", "a");
    if (f) { fputs("MacDbgTest done\r", f); fclose(f); }
    return 0;
}
