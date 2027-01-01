[Deutsch](PROTOCOL.md) | English

# Protocols

## MacDbgAgent (TCP 2121)

Standard FTP (RFC 959) with passive mode. Greeting:
`220 MacDbgAgent <version> ready` — this is how `macdbg` recognizes the agent.

### Paths

- `/` lists the mounted volumes as folders.
- `/Volume/Folder/File` corresponds to the HFS path `Volume:Folder:File`.
- Names are Mac Roman bytes (the host encodes/decodes), max. 31 characters,
  no `:`; total HFS path max. 255 bytes.

### Standard commands

`USER PASS QUIT NOOP SYST FEAT PWD CWD CDUP TYPE MODE STRU OPTS ALLO PASV
EPSV REST LIST NLST MLSD RETR STOR APPE SIZE MDTM DELE MKD RMD RNFR RNTO
ABOR STAT HELP SITE`. No active mode (`PORT` → 502).

- `LIST`: Unix format; for files, **type and creator** appear in the
  owner/group columns (`-rw-r--r-- 1 APPL MDbA 12345 Nov 27  2026 Name`).
- `MLSD`: `type=file;size=<data>;x.rsrc=<rsrc>;x.type=TYPE;x.creator=CREA;modify=YYYYMMDDHHMMSS; Name`.
- Passive ports come from `pasv_low`…`pasv_high` (rotating).
- New files in DATA mode: `TEXT/ttxt` for text extensions, otherwise `????/????`.
- `STOR` onto an existing file in DATA mode replaces only the data fork
  (resource fork and Finder info are kept).

### SITE commands

| Command | Reply |
|---|---|
| `SITE FORK DATA\|RSRC\|MACB` | Fork used for RETR/STOR/SIZE in this session. `MACB`: RETR returns MacBinary II, STOR decodes MacBinary I/II/III (CRC checked) into both forks + type/creator/flags/dates |
| `SITE GETINFO path` | `kind= type= creator= flags= data= rsrc= locked= created= modified=` |
| `SITE SETTYPE path TYPE CREA` | `200 OK` |
| `SITE ALIAS target[<TAB>alias]` | `alias=/path` and `target= type= creator= icon=custom\|finder` — Finder alias (`NewAlias`, flag `kIsAlias`; application → `adrp`/the application's creator, folder `fdrp`, volume `disk`). `alias`: name on the desktop (default: the target's name), else a path (an existing folder: inside it under the target's name). An alias of the same name is replaced, any other file is not. The target's icon (its custom icon, else from `BNDL`/`FREF`) goes into the alias as its custom icon, because the Finder does not yet have an application copied by FTP in its desktop database |
| `SITE PS` | per process: `psn type creator size_kb free_kb active_s launched_s front(*) name` |
| `SITE LAUNCH path` | `200 PSN hi.lo` (`LaunchApplication`, does not block) |
| `SITE QUITAPP psn\|name` | Apple Event `aevt/quit` |
| `SITE FRONT psn\|name` | `SetFrontProcess` |
| `SITE SHOT [path]` | `200 WxHxD /path` — main screen as an MDSH file (default: `MacDbgShot` in the Preferences folder) |
| `SITE MOUSE x y` | Move the pointer (Cursor Device Manager, otherwise low memory) |
| `SITE CLICK x y [ticks] [n]` | n clicks, button held `ticks`/60 s each; waits ≤ 4 ticks until the system has picked up the pointer position; release happens in the Time Manager task |
| `SITE BUTTON DOWN\|UP` | Hold/release the mouse button (dragging: `MOUSE` in between) |
| `SITE KEY code [char] [mods]` | keyDown+keyUp event (mods: cmd 256, shift 512, option 2048, control 4096); `char` 0 = from the keyboard layout (`KeyTranslate`) |
| `SITE KEYDOWN code [char] [mods]` / `KEYUP …` | Hold/release a key; modifiers (codes 54–63) only change the `KeyMap`, other keys additionally post an event |
| `SITE TYPE text` | Type text (US key codes, 1 character every 2 ticks) |
| `SITE INFO` | `system= machine= cpu= clock_mhz= ram_mb= opentransport= screen= volume=…` |
| `SITE FLUSH` | flush all volumes |
| `SITE QUIET s` | the agent wakes up only every 2 s for `s` seconds |
| `SITE INDEXING [STOP\|OFF\|ON]` | (from 0.4.1) `indexing=off\|on scheduler=running\|stopped\|none indexer=running\|stopping\|none` — Sherlock's indexing. `OFF` (default, setting `stop_indexing 1`): scheduler (`fbcb`) and indexing (`fbca`) are quit while the agent runs; `ON`: allowed, the scheduler starts again; `STOP`: end a running one now (tries for up to 3 min), whatever setting and tick say. Answers at once, the quitting follows |
| `SITE RESTART YES` / `SHUTDOWN YES` | flushes volumes, then restarts/shuts down |
| `SITE UPDATE path` | replaces the agent with the app at `path` and starts it (old copy: `MacDbgAgent.old`) |
| `SITE PROJECT` | current project: `name= dir= app= launchappl_port=… <status>` |
| `SITE PROJECT dir<TAB>app<TAB>name` | Select a project (stored in `MacDbgAgent Prefs`); `dir` = agent path, `-` = agent folder |
| `SITE PREF key value` | change and save a setting: `pasv_low pasv_high password idle_sleep launchappl_port launchappl_takeover autostart autostart_delay autostart_path keep_awake stop_indexing` (`keep_awake 1`, the default: the Mac stays awake while the agent runs; the display may sleep) |
| `SITE AUTOSTART [ON [path]\|OFF\|NOW]` | `autostart=on\|off delay=s path=…` — start the app at boot (default: project app), `NOW` starts it immediately |
| `SITE BOOTDEV [SET device]` | read/set the Open Firmware `boot-device` (startup disk), e.g. `mac-io/ata-4@1f000/@0:9,\\:tbxi`; writes to NVRAM (Name Registry, `kRegPropertyValueIsSavedToNVRAM`); `550` in Classic |
| `SITE BLESS [/Vol/Folder]` | `/Vol/Folder dirID=N` — show the blessed System Folder (without a path: the startup volume's) or set it (Finder info words 0 and 3 of the volume; the folder must hold a `System` file of type `zsys`); for several systems on one volume; `550` in Classic |
| `SITE SLEEP YES` | put the Mac to sleep (Apple event `fndr/slep` to the Finder, like Special → Sleep); `550` in Classic |
| `SITE TIME [SET YYYY-MM-DD HH:MM:SS]` | `YYYY-MM-DD HH:MM:SS secs=N` — read/set the clock (local time, 1904–2040, `SetDateTime`; bypasses the control panel's year limit) |
| `SITE DBG …` | Debug area, see below |
| `SITE REC START\|STOP\|DUMP [from]` | Record input, see below |
| `SITE VIDEO …` | Record screen and sound, see below |
| `SITE VERSION` | `MacDbgAgent <version> build <id> PPC OpenTransport` (`id` = hash of the agent sources) |
| `SITE ACCESS` | (from 0.4.0) who uses the Mac: `id=` (these agent settings), `user=` 0/1 (the tick), `rev=` (the list shown), `cancelled=` for each claim cancelled at the Mac. Works while the tick is set; not in the log |
| `SITE ACCESS USER` | this connection is the user's: the tick does not concern it |
| `SITE ACCESS TICK old new` | set the tick, only if it still is `old` (else 550) |
| `SITE ACCESS LIST rev n` | a new list of n claims (0 = none) follows |
| `SITE ACCESS CLAIM last⇥id⇥left⇥since⇥who⇥note` | one claim, 6 at most; `left`/`since` in seconds, `left=0` = until the job ends; `last=1` shows the list. Everything else gets `450 MACDBG-IN-USE …` while the tick is set, and `450 MACDBG-CANCELLED …` on open connections after "Cancel" |
| `SITE LOG [OLD]` | the log since the start; `OLD` (from 0.3.9): what the agent wrote to disk before it was last started (`MacDbgAgent Log.old` in Preferences: launches and exits, crashes, network changes, `still running, no connection for N min`), survives a crash |
| `SITE BEEP` / `EXIT` / `HELP` | |

Multi-line replies: `200-TITLE`, lines with a leading space, `200 End`.

### Agent files (since 0.3)

`MacDbgAgent Prefs`, `MacDbgProfile` and `MacDbgShot` live in the system's
Preferences folder, no longer next to the agent: the agent sits in
Startup Items (Startobjekte), and the Finder opens every document there at
boot (SimpleText then kept the prefs open, and changes were lost). The
agent moves old prefs at startup and deletes the remaining files.
Prefs are flushed after every write (they survive a hard power-off).

Only one agent runs at a time: a second one (e.g. a leftover
`MacDbgAgent.old` in Startup Items) waits 6 s and quits if the older
process is still running by then. On an update, the old agent quits itself
beforehand. `MacDbgAgent.old` is deleted 10 s after startup.

### Debug area (`SITE DBG`, since 0.3)

On its first start after boot, the agent allocates a memory block in the
system heap and announces it as Gestalt `'MDbg'` (layout:
`client/mdbshared.h`). Apps with the client library (`client/macdbg.c`)
write into it, the agent reads — without any network code in the app. The
block survives app crashes and agent updates.

| Command | Reply |
|---|---|
| `DBG STATE` | `app= psn= state=none\|running\|exited\|crashed attached= log= checkpoints= mem= vars= prof= cmd=a/b ticks= started= ended=` |
| `DBG LOG from` | `200-LOG from= lost=`, log lines from byte offset `from`, ending with `200 next=<offset>` |
| `DBG CP from` | Checkpoints `seq tick name` from number `from`, ending with `200 next=` |
| `DBG MEM from` | Memory samples `tick app\|agent partition free maxblock` (1 per second, at most 400 per request), ending with `200 next=` |
| `DBG VARS` / `GET name` / `SET name value` | registered variables (`MDB_VAR`) |
| `DBG CMD text` | `200 SEQ N` — command to the app's `MDB_SetCommandHandler` |
| `DBG RESULT N` | `200 PENDING` or `200-RESULT N <code>`, reply text, `200 End` |
| `DBG PROF ON\|OFF\|DUMP` | Profiler; `DUMP` writes `MacDbgProfile` and reports the path |
| `DBG CLEAR` | Clear log/checkpoints/memory |

Crash detection: `state=running`, but the process no longer exists →
`crashed`. Clean exit via `MDB_Shutdown` (also via `atexit`).

`MacDbgProfile` (text): header line
`# MacDbgProfile app= anchor=<&MDB_Init> dropped= ticks= tb0= us0= tb1= us1=`,
then `F fn calls incl self` and `E caller callee calls incl`. 64-bit values
as `hi:lo` hex (`tb`: PowerPC timebase, `us`: microseconds for calibration);
`fn` are runtime addresses of transition vectors, the host maps them back
to the XCOFF symbols using `anchor`.

### Input recorder (`SITE REC`, since 0.3)

A Time Manager task samples the mouse (`0x830`), button (`MBState`) and
`KeyMap` at 100 Hz and additionally reads keyDown events from the event
queue (key presses shorter than one sample). `REC DUMP from` returns
`tick type code h v` (type 1 move, 2 down, 3 up, 4 keydown, 5 keyup); the
host turns this into a script (`click`, `key`, `keydown`/`keyup` …). The
recording sees only real input, not the synthetic input from the SITE
commands.

### Recording (`SITE VIDEO`, after 0.4.1)

| Command | Effect |
|---|---|
| `VIDEO START [mode=doc\|bench] [fps100=N] [budget=N] [step=N] [mem=KB] [audio=0\|1]` | start recording: pictures per 100 s, share of the time in per mille, every `step`-th pixel (0 = automatic), ring size |
| `VIDEO STOP` / `STATE` | end / status: `on= mode= elapsed_ms= frames= same= dropped= full= cost_us= worst_us= pending= bytes= hook= audio_frames= audio_lost=` |
| `VIDEO STREAM` | after `PASV`: the recording as a download that ends with it (in `bench` mode fetch it after `STOP` only) |
| `VIDEO FREE` | release the memory |

The agent publishes a small block as Gestalt `'MDrc'`
(`client/mdbrec.h`), apart from the debug area so that older apps keep
working. Ring and comparison picture are in temporary memory, the sound ring
in the system heap (written in the sound callback). When an app calls
`MDB_Frame`, the agent leaves the pictures to it; otherwise it reads the main
screen in slices of at most 8 ms (`bench`: 2 ms). A `doc` recording nobody
fetches for 30 s and a `bench` recording after an hour end by themselves.

The stream consists of records, big endian, their length always a multiple of 32:

| Offset | Field |
|---|---|
| 0 | `'MDRF'` |
| 4 | type: `V` picture, `A` sound, `P` padding, `E` end |
| 5 | 1 = complete picture |
| 8 | u32 total length, u32 payload length |
| 16 | u64 microseconds since the start |
| 24 | `V`: u16 width, u16 height, u16 `step`, u16 cost in 10 µs; `A`: u32 rate, u16 channels, u16 bits; `E`: u32 pictures, u32 dropped |
| 32 | payload |

Picture: per line a mask of u32s (1 bit per 16-pixel block, highest bit
first), then the changed blocks of 32 bytes (xRRRRRGGGGGBBBBB). Sound: PCM
as handed over (16-bit signed, 8-bit unsigned). `macdbg/video.py` makes an MP4 of it.

### MDSH image format (SITE SHOT)

Big endian: `'MDSH'`, u16 version (1), u16 width, u16 height, u16 bits/pixel,
u32 bytes/row, u16 color count n, n × (u16 R, G, B), then the rows as in the
framebuffer (16 bpp: xRRRRRGGGGGBBBBB, 32 bpp: xRGB). `macdbg/image.py`
converts to PNG.

## Retro68 LaunchAPPL (TCP 1984)

See `Retro68/LaunchAPPL/Common/ServerProtocol.h` and
`Client/StreamBasedLauncher.cc`; reimplemented in `macdbg/launchappl.py`:

```
Client: u8 cmd (1 launch, 2 upgradeLauncher) | type[4] | creator[4]
        | u32 dataLen | u32 rsrcLen | data | rsrc          (Big Endian)
Server: u32 result | if 0: u32 outLen | contents of the file "out"
```

### Listener in MacDbgAgent (since 0.2)

The agent speaks the same protocol on `launchappl_port` (prefs, default
1984, `0` = off). Differences from LaunchAPPLServer:

- The app is written into the folder of the selected project (`SITE PROJECT`)
  under its app name (without a project: agent folder, `Retro68App`);
  `out` is placed next to it.
- Everything is non-blocking: if the client disconnects early, the app keeps
  running and the port immediately accepts the next connection. While an app
  is running, further connections are rejected.
- `upgradeLauncher` (command 2) with creator `MDbA` replaces the agent itself
  (like `SITE UPDATE`); other creators are rejected.
- If the port is in use (LaunchAPPLServer is running), the agent retries
  every 10 s.

### LaunchAPPLServer

The server writes its reply blocking (`OpenTptStream::write`).
If the client disconnects before the app ends, LaunchAPPLServer hangs until
the TCP timeout (observed in the ports: port closed for 8–12 min). `macdbg`
therefore keeps the connection open until the end and runs launches as a
background job.
