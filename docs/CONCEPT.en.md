[Deutsch](CONCEPT.md) | English

# macppc-debug-interface — Concept

A tool that lets an agent (Claude Code via MCP) or a human (via CLI) test,
debug and remote-control ports on real PowerPC Macs, commit the results and
transfer files:

- **Mac OS 8.6, 9.0, 9.0.4, 9.1, 9.2.1, 9.2.2** (Classic, Open Transport)
- **Mac OS X 10.0 – 10.4.11** (PowerPC; Classic environment up to 10.4)

As of: 2026-11-27, version 0.1.

## 1. Starting point

The ports (JA2-PPC, ManaPower, Siedler4-PPC, Thief-PPC, …) currently use:

| Component | Role | Problems (from the ports' `docs/findings.md`) |
|---|---|---|
| Retro68 `LaunchAPPL` + `LaunchAPPLServer` (TCP 1984) | Transfer the app, start it, wait for it to end, return `out` | A client that disconnects before the app ends (MCP timeout 45 s) leaves port 1984 closed for 8–12 min. The server writes its reply with a blocking `Snd` (`OpenTptStream::write`); with a dead peer it hangs until OT-TCP gives up. The app always ends up as `Retro68App` in the server folder → one server copy per project. Only one server per port. |
| RumpusFTP (TCP 21) | Files, logs | Commercial, must be installed and configured on every Mac. In tests it costs up to 27 % of the app's CPU time (S4: 21 s of 76 s `processActiveTime`). No access to processes, screen or input. |
| classic-mac-hardware-mcp | MCP front end over both | Upstream repo no longer exists (local copy only). 45 s timeout, see above. |
| `tools/machw.py` (copied per port, 4 diverging versions) | Workaround: calls `LaunchAPPL` itself, MCP only for files | Duplicate in every repo. |
| Cam Link + ffmpeg | Picture from the Mac | Video only, no exact screenshots. |
| QEMU mac99 / DingusPPC (`os9-emu.sh`) | Emulator smoke tests | No network configured, deploy only via hfsutils into the image. |

What is missing: process list, quitting an app, screenshot of the real
framebuffer, remote control of mouse/keyboard, system info, restart, clean
transfer of resource forks/type/creator, linking results to the commit, one
tool for all ports instead of copies, OS X targets.

## 2. Architecture

```
 Linux-Host                                         PowerPC-Mac
┌──────────────────────────────────────┐          ┌──────────────────────────────┐
│ Claude Code ──MCP stdio──┐           │          │ Mac OS 8.6 – 9.2.2           │
│ Mensch ──CLI──┐          │           │          │                              │
│               ▼          ▼           │   TCP    │ ┌──────────────────────────┐ │
│          macdbg (Python, keine Deps) │  2121 ──►│ │ MacDbgAgent (eigen, C)   │ │
│  ┌─────────────────────────────────┐ │  2122-29 │ │ FTP-Server + SITE-Befehle│ │
│  │ ops: Registry aller Operationen │ │          │ │ ps/launch/quit/shot/key… │ │
│  ├──────────┬──────────┬───────────┤ │   1984 ─►│ ├──────────────────────────┤ │
│  │ agent    │launchappl│ ftp (Rump)│ │    21 ──►│ │ LaunchAPPLServer (Retro68)│ │
│  │ (FTP+SITE)│(nativ)  │ ssh (OS X)│ │          │ │ RumpusFTP (optional, alt) │ │
│  ├──────────┴──────────┴───────────┤ │          │ └──────────────────────────┘ │
│  │ ftpd: eigener Host-FTP-Server   │◄┼── 2100 ──┤ Fetch / OS-X ftp / curl      │
│  │ jobs · runs · commit · png      │ │          │                              │
│  └─────────────────────────────────┘ │   22  ──►│ Mac OS X 10.x: sshd, ftpd    │
└──────────────────────────────────────┘          └──────────────────────────────┘
```

(The words inside the diagram are left in German to keep the alignment:
Mensch = human, keine Deps = no dependencies, eigen = custom, FTP-Server +
SITE-Befehle = FTP server + SITE commands, Registry aller Operationen =
registry of all operations, nativ = native, optional, alt = optional, legacy,
eigener Host-FTP-Server = own host FTP server.)

### 2.1 Host: `macdbg` (Python ≥ 3.10, standard library only)

One **operations registry** (`macdbg/ops.py`): every capability is a function
with a name, parameters (type, required, help) and a return value. From it
the following are generated automatically:

- the **MCP tools** (`macdbg mcp`, stdio, JSON-RPC, without the `mcp`
  package) and
- the **CLI** (`macdbg <op> --param value`).

This gives exactly one implementation per function, and everything the agent
can do, the human can do too (and vice versa).

Backends per target (configured in `targets.json`, several at the same
time):

| Backend | Protocol | Target OS | Can do |
|---|---|---|---|
| `agent` | FTP + `SITE` extensions to MacDbgAgent | 8.6–9.2.2, Classic under 10.0–10.4 | Files (Data/Rsrc/MacBinary), type/creator, processes, launch/quit, screenshot, input, system info, restart, flush volumes |
| `launchappl` | Retro68 LaunchAPPL TCP protocol, reimplemented natively in Python | wherever LaunchAPPLServer runs | Transfer `.bin`/`.APPL` + launch + fetch output, server upgrade |
| `ftp` | Standard FTP (RumpusFTP, OS X ftpd, anything) | all | Files, logs (fallback, compatibility with the existing setups) |
| `ssh` | OpenSSH (with legacy algorithms for 10.2–10.4) | OS X | Shell, processes, `kill`, `screencapture`, `sw_vers`/`system_profiler`, CrashReporter logs, files via `cat`, type/creator via the Python 2.3 `MacOS` module, `gdb` |

**Native LaunchAPPL implementation** (`macdbg/launchappl.py`): The protocol
is small (`Retro68/LaunchAPPL/Common/ServerProtocol.h`,
`Client/StreamBasedLauncher.cc`): 1 byte command (1 = launch,
2 = upgradeLauncher), 4 bytes type, 4 bytes creator, size of the data fork
and the rsrc fork (each u32 BE), then the forks. Reply: u32 result, and if 0,
u32 length + contents of the `out` file. The Python client

- reads MacBinary (`.bin`), `.APPL` + `.rsrc`/`%` AppleDouble itself,
- keeps the connection open **until the app ends** (no 45 s kill → no
  blocked port), runs as a background job (the MCP call returns immediately,
  `job_wait`/`job_status` query it),
- patiently retries refused connections (the old SIGPIPE case, exit −13) and
  reports that the port is blocked by a foreign client,
- can update `LaunchAPPLServer` via `upgradeLauncher`.

The Retro68 binary `LaunchAPPL` remains usable as an alternative
(`launchappl_binary`), e.g. for serial/shared-folder/Executor backends.

**Own host FTP server** (`macdbg/ftpd.py`): A minimal but complete FTP server
(USER/PASS, PASV/EPSV/PORT, LIST/NLST/MLSD, RETR/STOR/APPE/REST,
SIZE/MDTM, DELE/MKD/RMD/RNFR/RNTO, FEAT, SITE) on a host folder, startable
via CLI (`macdbg ftpd_serve`) or in the background as an MCP tool
(`ftpd_start/ftpd_stop/ftpd_status`, including a list of received files).
Purpose:

- OS X targets fetch builds via `ssh … curl ftp://host/…` (Tiger's scp/sftp
  are often finicky with modern OpenSSH),
- Fetch/Anarchie/Interarchy on OS 8/9 can fetch files and drop logs without
  the agent (e.g. on a Mac that only runs LaunchAPPLServer),
- emulators (QEMU/SheepShaver) get an exchange folder,
- agent "push" (planned: `SITE PUSH`, the Mac uploads crash logs itself).

### 2.2 Mac: MacDbgAgent (C, Retro68 PowerPC, Open Transport)

A small FTP server of its own **for Classic Mac OS** that replaces RumpusFTP
and is at the same time a debug agent. It speaks standard FTP (any FTP
program can use it directly) and extends it through `SITE` commands:

| Area | Commands |
|---|---|
| Files | `LIST NLST MLSD RETR STOR APPE REST SIZE MDTM DELE MKD RMD RNFR RNTO CWD CDUP PWD` |
| Forks | `SITE FORK DATA\|RSRC\|MACB` — data fork, rsrc fork or MacBinary II (download builds MacBinary, upload decodes into both forks + type/creator/flags) |
| Finder info | `SITE GETINFO path`, `SITE SETTYPE path TYPE CREA`, `SITE ALIAS target[<TAB>alias]` (alias, by default on the desktop) |
| Processes | `SITE PS`, `SITE LAUNCH path`, `SITE QUITAPP psn\|name` (Apple Event `quit`), `SITE FRONT psn\|name` |
| Picture | `SITE SHOT [path]` — framebuffer of the main monitor (1–32 bpp + CLUT) as a raw file, the host makes the PNG |
| Input | `SITE MOUSE x y`, `SITE CLICK x y [ticks]`, `SITE KEY code [char] [mods]`, `SITE KEYDOWN/KEYUP code`, `SITE TYPE text` |
| System | `SITE INFO` (OS version, machine, CPU, clock speed, RAM, OT version, screen, volumes, free space), `SITE FLUSH`, `SITE RESTART YES`, `SITE SHUTDOWN YES`, `SITE BEEP` |
| Agent | `SITE QUIET seconds` (wake up less often during measurements), `SITE INDEXING [STOP\|OFF\|ON]` (Sherlock's indexing, off while the agent runs), `SITE LOG`, `SITE VERSION`, `SITE EXIT` |

Design decisions:

- **One event loop, everything non-blocking.** OT endpoints synchronous +
  non-blocking, polled with `OTLook`; every send/receive operation has
  buffers instead of a blocking `Snd` (that is exactly the bug that makes
  LaunchAPPLServer hang). Up to 4 control connections at the same time.
- **Little CPU during tests.** `WaitNextEvent` sleep time: 0 during an
  active transfer, 6 ticks with an open session, 30 ticks without a session,
  `SITE QUIET` up to 300 ticks. Goal: measurably below RumpusFTP.
- **Fixed passive ports** (default 2122–2129, rotating) so that firewalls
  and QEMU `hostfwd` work. PASV reports the IP of the interface; the Python
  client uses the host address of the control connection anyway.
- **Paths**: `/` lists all volumes, otherwise `/Macintosh HD/Spiele/S4/…`.
  Byte-transparent; the host encodes/decodes Mac Roman. Project roots (like
  the Rumpus users `MacSiedler`, `macthief`, …) are set by the host via
  `root` in `targets.json` — no separate user per project needed.
- **Security** like LaunchAPPLServer: only for a trusted LAN. Optional
  password in `MacDbgAgent Prefs` (text file next to the agent).
- **Prefs** as a text file (`port=2121`, `pasv_low=2122`, `pasv_high=2129`,
  `password=`, `idle_sleep=30`), editable with SimpleText or via FTP.
- Runs on 8.6–9.2.2 and in the Classic environment under OS X ≤ 10.4.
  A Carbon build (CarbonLib/OS X native) is prepared (Retro68
  `retrocarbon`) but untested in 0.1; for native OS X, `ssh` is the
  backend.

### 2.3 Targets (`~/.config/macdbg/targets.json`)

```json
{
  "default": "pbg3",
  "targets": {
    "pbg3": {
      "name": "PowerBook G3 Lombard", "os": "9.2.2", "cpu": "G3 333",
      "host": "192.168.1.42",
      "agent": {"port": 2121, "password": "${MACDBG_AGENT_PASSWORD}"},
      "launchappl": {"port": 1984},
      "ftp": {"port": 21, "user": "mac", "password": "${CLASSIC_MAC_FTP_PASSWORD}"}
    },
    "pbg3-s4": {"extends": "pbg3", "root": "/Macintosh HD/S4",
                "ftp": {"user": "MacSiedler"}},
    "qemu-922": {"os": "9.2.2", "host": "127.0.0.1",
                 "agent": {"port": 12121}},
    "imac-tiger": {"os": "10.4.11", "host": "192.168.1.60",
                   "ssh": {"user": "mac", "legacy": true}}
  }
}
```

- `${VAR}` is replaced from the environment, passwords never in the repo.
- `extends` inherits and overrides (one Mac, several project roots).
- If the file is missing, `macdbg` reads the existing
  `~/.config/classic-mac-hardware/machines.json` (Rumpus + LaunchAPPL) —
  existing setups work immediately. With `"include_legacy": true` (default)
  these machines are also mixed in **underneath** an existing `targets.json`;
  `targets_import` only creates the shell. Passwords thus stay in
  `machines.json` and are not copied (TUI changes also save only the
  differences).

### 2.3a Projects (since 0.2)

A port is a **project** in the same `targets.json`:

```json
"projects": {
  "s4": {"target": "powerbook-g3", "mac_dir": "/Macintosh HD/Spiele/S4",
         "app": "S4PPC", "repo": "~/Coding/Siedler4-PPC",
         "build": "retro68/build-german-debug/S4PPC.bin",
         "logs": ["S4PPC-Debug.log", "S4AUTOTEST.log"], "launch": "agent"}
}
```

- Current project: explicit (`--project`) > `$MACDBG_PROJECT_NAME` > the
  project whose `repo` contains the working directory > the selection saved
  with `project_select` (`~/.config/macdbg/state.json`). This way a Claude
  session in the S4 repo automatically works on S4.
- `project_select` sends `SITE PROJECT` to the agent. Its **LaunchAPPL
  listener** (port 1984) then writes uploaded apps into `mac_dir` under the
  name `app` — the unmodified Retro68 client (`LaunchAPPL -e tcp`,
  `make check`) lands in the right game folder, without a LaunchAPPLServer
  copy per project.
- `project_run`: update the agent if needed → `SITE PROJECT` → quit the
  running copy → delete old logs (`clean`, default = `logs`) → build as
  MacBinary to `mac_dir/app` → `LAUNCH` → job waits for the end (or reports
  "agent unreachable" after a crash) → logs in
  `<repo>/.macdbg/runs/<run>/`. With `launch: launchappl` the same run goes
  through the agent's listener (including `out`).
- `project_playtest` (since 0.3.3): build (`build_cmd` or `cmake --build`)
  → app + game data (`data`, default `<app> Bundle`) into the playtest
  folder: `playtest_dirs[target]`, on the own target `playtest_dir`, else
  `<playtest_root of the target>/<name>` (`/<startup volume>/Playtests`
  when the target is added), else `/<volume of mac_dir>/Playtest/<name>`
  or `/<root>/<name>`; apart from `mac_dir`; same size is
  skipped, `playtest_keep` never overwritten, HFS short names as in the
  ports, `Playtest-Build.txt` with the commit. Background job.
  Data: bundle over `game_dir` (original game folder, local only), filtered
  by the port's `macdbg-playtest.txt`; `playtest_check` checks that every
  line finds files, otherwise ask or `force`. Since 0.3.5: first list the
  folders on the Mac (plan: send / same / keep), then check the space
  (`SITE INFO` `free_mb`, margin 5 % + 2 MB, stop before the first file),
  then send with progress (`Job.set_progress`, `progress` in `job_status`).
  `Playtest-Data.txt` (fingerprint of the data) makes later runs copy only
  the app; `full` compares everything.
- `project_status`, `project_logs`, `project_add/edit/remove`, `projects`.

### 2.3b Self-update (since 0.2)

- The agent's build ID is a hash of its sources
  (`python3 -m macdbg.update hash`); `tools/build-agent.sh` compiles it in
  (`SITE VERSION` → `MacDbgAgent 0.2.0 build 67697ef2 …`) and stores it as
  `MacDbgAgent.build` next to the `.bin`.
- A session's first access to a Mac, `status`, `project_select` and
  `project_run` replace an outdated agent automatically (`SITE UPDATE`, ~3 s) as long as no job is
  running on the target. An agent newer than `AGENT_VERSION` in the checkout
  stays (no downgrade; `agent_update --force` forces it). To turn it off:
  `auto_update --state off [--target id]` (writes `"auto_update": false`
  globally or into the target's `agent` entry) or `MACDBG_AUTO_UPDATE=0`.
  `agent_update` forces it individually.
- MCP servers restart themselves on new committed host code (looked for every
  30 s, only while nothing runs) and tell their session.
- `framework_update`: `git pull --ff-only` (only with an upstream and a clean
  tree) → unit tests (abort on failure, nothing is rolled out) → rebuild the
  agent → to all agent targets that differ (in a subprocess with the new host
  code) → if the host code changed, the MCP server restarts itself (`execv`,
  once no call and no job is running; stdin is read unbuffered so that
  nothing is lost; afterwards `notifications/tools/list_changed`).
- `framework_version` shows the Git state, build IDs and the agents of the
  targets.

### 2.4 Runs and commits

- Every `run_app`/`launchappl_run`/`app_launch` creates a **run record**:
  `.macdbg/runs/<time>-<target>.json` in the current project (target, OS,
  binary SHA-256, Git HEAD + dirty flag, duration, result, `out`,
  downloaded artifacts, screenshots).
- `run_mark` sets the result/note (pass/fail/crash/hang).
- `commit` (CLI and MCP) does a `git commit` and appends trailers:
  `Tested-on: pbg3 (Mac OS 9.2.2, G3 333): pass, run 20261127-213000`.
  This way the history shows on which hardware a revision ran.

## 3. Operations (MCP tools = CLI commands)

| Group | Operations |
|---|---|
| Targets | `targets`, `status` (ping, open ports, agent version, OS) , `targets_import` |
| Files | `ls`, `stat`, `get`, `put`, `rm`, `mkdir`, `mv`, `settype`, `alias` (Finder alias, by default on the desktop), `tail` (log from an offset, for polling), `sync` (upload a folder, only changed sizes, HFS 31-character check), `cat` |
| Launch | `launchappl_run` (job), `app_launch` (agent, blocks nothing), `app_quit`, `app_front`, `ps`, `wait_exit` (job: until the process is gone), `job_status`, `job_wait`, `job_list` |
| Debug | `sysinfo`, `screenshot` (PNG locally + as an image in the MCP result), `log_collect` (list of remote logs into a local folder), `agent_log` |
| Control | `mouse`, `click`, `key`, `type_text`, `restart`, `flush` |
| Host FTP | `ftpd_start`, `ftpd_stop`, `ftpd_status`, `ftpd_serve` (CLI, foreground) |
| OS X | `shell`, `osx_crashlogs` (+ `ps`, `screenshot`, `get`/`put`, `sysinfo` over ssh) |
| Runs | `runs`, `run_mark`, `commit` |
| Projects | `projects`, `project_add`, `project_edit`, `project_remove`, `project_select`, `project_status`, `project_run` (job), `project_logs` |
| Framework | `framework_version`, `framework_update`, `agent_update` |
| Raw | `site` (any SITE command), `agent_deploy` (bring the agent to the Mac via LaunchAPPL/FTP) |

## 4. Typical workflows

**Testing a port (project, since 0.2):** in the port repo `project_run` → job →
`job_wait` → logs are in the run record → `screenshot`/`click` as needed →
`run_mark pass` → `commit`. A different port: `project_run --project mana`.

**New build, quick test (agent):**
`put build/S4PPC.bin /…/S4PPC --macbinary` → `app_launch /…/S4PPC` →
`tail /…/S4PPC-Debug.log` (polling) → `screenshot` → `app_quit` →
`run_mark pass` → `commit -m "…"`.

**Compatible with Retro68 tests (LaunchAPPL):**
`launchappl_run build/App.bin` → job runs until the app ends → `out`
lands in the run record. No timeout kill, port stays open.

**The app hangs:** `ps` shows it; `app_quit` (Apple Event); if that does not
help: `screenshot` for documentation, `flush`, `restart YES`.

**OS X 10.4:** `put` (ssh) → `shell "cd …; ./App.app/Contents/MacOS/App"`
as a job → `osx_crashlogs` → `screenshot` (screencapture).

## 5. Roadmap

- **0.1 (this repo):** Complete host package (registry, CLI, MCP, native
  LaunchAPPL, FTP client, host ftpd, ssh, runs/commit, PNG); MacDbgAgent
  with FTP core, forks/MacBinary, PS/LAUNCH/QUITAPP/FRONT, SHOT, input,
  INFO, FLUSH/RESTART, QUIET. Tests: unit tests on the host, agent in QEMU
  (OS 9.2.2) and on the PowerBook.
- **0.2 (implemented):** LaunchAPPL-compatible listener in the agent (no
  hangs, app name and folder per project), project registry with
  `project_run`, build IDs, automatic agent update, `framework_update`.
- **0.2.x:** `SITE PUSH` to the host ftpd, video capture (Cam Link) as a job,
  `os9-emu.sh` functions (prepare image, network, agent into Startup Items
  („Startobjekte“ on German systems)) as `emu_*` operations, multi-monitor
  shots.
- **0.3:** Carbon build of the agent (native OS X without ssh), crash
  detection (the agent notices that the app vanished without a quit; collect
  the MacsBug log), memory peek/poke via `SITE PEEK` for debug builds, remote
  profiler hooks (CSV streaming), Gestalt/extension inventory for 8.6
  compatibility checks.

## 6. Limits

- No source-level debugger: breakpoints/registers exist only with MacsBug
  or `gdb` (OS X). The agent provides process, file, picture and input
  control; memory peek is planned for 0.3.
- Classic Mac OS has no "kill". `app_quit` sends `quit`; if the app does not
  respond, only `restart` remains (the agent runs as long as the system does
  not hang; a hard hang still needs the human).
- Input injection via event queue + low memory (mouse, `KeyMap`) works
  reliably with event-based apps; games with their own input path
  (InputSprocket) still need their in-app autotest script.

## 7. State of 0.1 and findings (2026-11-27)

Implemented as described in sections 2–3, plus:

- **Package for the Mac:** `dist/MacDbgAgent-0.1.0.bin` (MacBinary II, built
  and verified by `tools/package.sh`). Initial installation via LaunchAPPL,
  FTP or media; afterwards `agent_deploy --method agent` →
  `SITE UPDATE` (the agent renames itself to `MacDbgAgent.old`, puts the new
  version in its place, starts it and exits without another
  `WaitNextEvent`, so that the new copy gets the port; it retries the
  port every 2 s anyway).
- **Host setup/TUI:** `tools/macdbg-setup` (check + TUI), `macdbg tui`
  (curses): create/edit/import targets, ping/watch, self-test
  (8 steps: ping, port, sysinfo, volumes, 64 KB round trip with type/creator,
  PS, screenshot, LaunchAPPL port), deploy, host ftpd, SITE console.
- **Emulator:** `tools/emu-os9.sh` boots OS 9.2.2 in QEMU with the agent in
  Startup Items („Startobjekte“ on German systems) and port forwarding
  (12121, 2122–2129, 11984).

Findings from the QEMU test:

- Mouse via low memory (`MTemp`/`RawMouse`/`CrsrNew`) does not move the
  pointer under 9.2.2 with a USB mouse. The **Cursor Device Manager**
  (`_CursorDeviceDispatch`, 68k trap only → called via Mixed Mode)
  works: `CursorDeviceMoveTo`, `ButtonDown`, `ButtonUp`.
- A click that opens a menu blocks the agent: while the Menu Manager is
  tracking, no background process gets time, so the agent could never
  release the button (the Mac hung). Releasing and multiple clicks therefore
  run in a **Time Manager task** (interrupt time). Double clicks need this
  too — two separate `SITE CLICK`s are too slow.
- QEMU `hostfwd` accepts connections even if nobody is listening in the
  guest; `status` shows "open" there. Real check: agent version or
  self-test.
- `PBHGetVInfo` returns capped sizes on HFS+ > 2 GB (free > size
  possible); 0.2: `PBXGetVolInfo`.

Open for 0.1 → 0.2: test on the PowerBook G3 (9.2.2), under 8.6
(DingusPPC/7600) and in the Classic environment; verify the OS X ssh backend
against 10.4.

## 8. State of 0.2 (2026-11-27)

Verified in QEMU (Mac OS 9.2.2):

- Agent 0.1 → 0.2 automatically on the first `project_select` (3 s).
- `project_run` via the agent: upload as `AlphaPPC` into the project folder,
  launch, job detects the end, log lands in the repo's run record; the
  project was detected from the working directory.
- Unmodified Retro68 client `LaunchAPPL -e tcp` against the agent's
  listener: app lands as `BetaPPC` in the chosen project's folder, `out`
  comes back. Client aborted after 1 s → next upload accepted immediately (no
  8–12 min hang), the app kept running.
- `framework_update` with a simulated agent change: tests, rebuild,
  rollout and build ID check in 6.6 s; the project selection survives the
  agent restart (prefs).

Note: The Retro68 client hard-codes port 1984. If a LaunchAPPLServer is still
running on the Mac, the agent reports "port busy" and retries every 10 s —
quit LaunchAPPLServer (or take it out of Startup Items („Startobjekte“ on
German systems)), then the agent takes over.

## 9. State of 0.3 (2026-11-27): Debugging and testing

New: debug area in the system heap (Gestalt `'MDbg'`) with a client library
(`client/`), profiler (`-finstrument-functions`, timebase), memory history,
crash and freeze detection, input recorder (Time Manager 100 Hz +
event queue), test scenarios with expectations, image comparison, saved games,
matrix across several Macs, video via ffmpeg, power cycle via socket or
command, autostart of the project app, LaunchAPPLServer takeover (pref).

Findings from the QEMU tests:

- At boot the Finder opens **every document** in Startup Items („Startobjekte“
  on German systems). Prefs and profiles next to the agent were held open by
  SimpleText, changes were lost → all agent files now live in the
  Preferences folder, and prefs are flushed.
- After a hard power-off right after an update, `MacDbgAgent` and
  `MacDbgAgent.old` were in Startup Items, and both started → the agent is
  now a single instance (the younger process yields after 6 s).
- Synthetic clicks: the system only adopts the new pointer position at the
  next VBL; `SITE CLICK` waits for it, otherwise the first click after
  booting hit the old position.
- The recorder only sees real input; short key presses (< 10 ms in
  QEMU) are missing from the `KeyMap` and are filled in from the event queue.
  Within the same sampling step, modifiers are pressed before the key and
  released after it.
- QEMU mac99 hangs on `system_reset` (OpenBIOS) → power cycle in the emulator
  by quitting and restarting (`tools/emu-os9.sh stop|start|cycle`).
- A frozen Mac in QEMU accepts connections but does not answer: scenarios
  check with a short single attempt (8 s) instead of the normal retries;
  freeze → power cycle → agent back in ~2 min.
