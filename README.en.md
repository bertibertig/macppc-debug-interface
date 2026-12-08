# macppc-debug-interface

[Deutsch](README.md) | English

Test, debug, remote-control, commit and transfer files for game and
application ports on PowerPC Macs running **Classic Mac OS (8.6 – 9.2.2)** —
from a Linux machine, via CLI, TUI or as an **MCP server** for Claude Code.
**Mac OS X 10.4 with the Classic environment** runs on an iBook G3 (ssh,
VNC and the agent in Classic); for native OS X programs only the debug
library is missing (see "Supported systems").

## Supported systems

| System | Status | Via |
|---|---|---|
| Mac OS 9.2.2 (PowerPC) | **supported** — fully tested in QEMU; on a PowerBook G3 (Lombard) files, processes, screenshots, clock, agent update and autostart after a restart were checked, on a Power Mac G4 Sawtooth and an iBook G3 (750FX) files and agent update | MacDbgAgent |
| Mac OS 8.6 – 9.2.1 (PowerPC) | should work (same APIs, Open Transport required), **not tested** | MacDbgAgent |
| Mac OS X 10.4 (PowerPC) | **supported** (without the debug library for native programs) — checked on an iBook G3 (10.4.6): shell, crash logs, restart, startup disk over ssh; screenshots, mouse and keyboard over VNC (Apple Remote Desktop); sleep + Wake-on-LAN. On 10.4 `screencapture` from an ssh session cannot reach the screen, hence VNC. Files over ssh not tested, 10.0 – 10.3 not tested. | ssh + VNC (planned: Carbon build of the agent) |
| Classic environment under OS X 10.4 | **supported** — checked on an iBook G3 (10.4.6): agent as a startup item (6 Classic starts), files, processes, launching and quitting programs, keyboard, mouse, screenshots (they show the Classic world), agent update, quitting Classic | MacDbgAgent + ssh |
| 68k Macs | not supported (the agent is PowerPC-only) | — |

Host: Linux with Python ≥ 3.10 (no other dependencies). Building the agent
and your own ports needs [Retro68](https://github.com/autc04/Retro68); if
you only use the ready-made `.bin` from the release, you don't need it.

**Goals for OS X:** test 10.2/10.3; a Carbon build of MacDbgAgent as a
login item, so screenshots, input and the debug library also work for
native OS X programs.

| Part | What |
|---|---|
| `macdbg/` | Host tool (Python ≥ 3.10, no dependencies): CLI, MCP server, TUI, native Retro68 LaunchAPPL protocol, FTP client, its own host FTP server, ssh for OS X, run records + commits |
| `agent/` | **MacDbgAgent** (C, Retro68, PowerPC, Open Transport): its own FTP server for Classic Mac OS with `SITE` extensions for processes, screenshots, mouse/keyboard, system info, self-update, plus a LaunchAPPL-compatible listener (port 1984) that puts apps into the selected project's folder |
| `dist/MacDbgAgent-0.3.8.bin` | The package for the Mac (MacBinary II) |
| `tools/macdbg-setup` | Host setup: checks prerequisites, builds the agent, opens the TUI |
| `docs/CONCEPT.en.md` | Concept, architecture, roadmap ([Deutsch](docs/CONCEPT.md)) |
| `docs/PROTOCOL.en.md` | Agent protocol (FTP + SITE), LaunchAPPL protocol, image format ([Deutsch](docs/PROTOCOL.md)) |

![TUI](docs/screenshots/tui.png)

![MacDbgAgent on Mac OS 9.2.2 (QEMU), captured with `macdbg screenshot`](docs/screenshots/agent-qemu-os922.png)

## Installation

Host (Linux):

```bash
git clone https://github.com/bertibertig/macppc-debug-interface
cd macppc-debug-interface
pip install -e .          # provides the `macdbg` command (optional)
tools/macdbg-setup        # checks, agent build, then the TUI
```

Install editable only (`pip install -e .` or `pipx install -e .`):
macdbg needs the checkout's agent sources and `tools/` to keep the agent
on the Macs current. A copy (`pipx install .`) skips the agent update with
a note (or set `MACDBG_REPO` to the checkout).
Without installing, everything also works as `python3 -m macdbg …` in the
repo folder. **Open the TUI:** `macdbg tui` (or `python3 -m macdbg tui`).

`tools/macdbg-setup` checks Python, Retro68 and ssh, builds the agent if
needed and opens the TUI: add a target (`n`) or import the existing
`classic-mac-hardware` configuration (`m`), ping (`p`/`w`), self-test
(`t`), deploy the agent (`d`), host FTP server (`f`).

Mac (OS 8.6 – 9.2.2):

**No** FTP server has to be installed on the Mac: MacDbgAgent is itself the
FTP server (port 2121), and with its LaunchAPPL listener (port 1984) it also
replaces LaunchAPPLServer. RumpusFTP/LaunchAPPLServer are only needed for
the very first transfer (or not at all, via floppy/CD).

1. Get `dist/MacDbgAgent-0.3.8.bin` onto the Mac — one of these ways:
   - via a running LaunchAPPLServer: `macdbg agent_deploy --method launchappl`
     (starts the agent directly; LaunchAPPL stays busy while it runs),
   - via RumpusFTP/another FTP server: `macdbg agent_deploy --method ftp`,
     then decode it on the Mac with StuffIt Expander,
   - floppy/CD/Fetch: transfer the `.bin` and open it with StuffIt Expander.
2. Start `MacDbgAgent` and put it into the Startup Items folder in the
   System Folder („Startobjekte“ on German systems), so it starts with the
   Mac. Updates replace it there in place.
   On first start it creates `MacDbgAgent Prefs` (port 2121, passive ports
   2122–2129, optional password).
   From 0.3.8 the agent keeps the Mac awake while it runs (no system sleep
   from the Energy Saver control panel); the display may still go off. To
   turn it off: `macdbg site --command "PREF keep_awake 0"`.
3. From then on `macdbg` keeps the agent up to date by itself (see
   "Projects and updates").
4. For the LaunchAPPL listener, quit LaunchAPPLServer or remove it from
   Startup Items (both want port 1984).

**The agent doesn't start by itself after booting?** Typical reason: the
Finder mounts server volumes (AFP) before it opens the Startup Items and
waits for a password or for the keychain confirmation ("The application
'Finder' needs access …"). This also happens when the password is in the
keychain: Mac OS 9 asks once per application, and the "allow without
warning" checkbox only lasts until the next restart. The same goes for
server aliases put straight into Startup Items. These volumes are aliases
(type `srvr`) in `System Folder/Servers` (`Systemordner/Server` on German
systems); move them out of the System Folder, best onto the desktop (the
startup volume's `Desktop Folder`). The Mac then boots without asking, and
double-clicking the alias mounts the volume when needed.

**OS X 10.4 with Classic:** turn on "Remote Login" (sshd) in System
Preferences, install an ssh key and add an `ssh` entry to the target
(`"legacy": true`, the default, enables the old algorithms of 10.2–10.4).
MacDbgAgent goes into the Startup Items of the OS 9 System Folder that
Classic uses; the target also gets `"classic": true`:

```json
"iBookG3-osx": {"os": "10.4.6", "host": "192.168.0.3", "classic": true,
  "ssh": {"user": "brk", "identity": "~/.ssh/id_rsa_ibook"},
  "agent": {"port": 2121, "password": ""},
  "vnc": {"port": 5900, "password": "${IBOOK_VNC_PASSWORD}"},
  "boot": {"OS922": 10, "OSX": 9},
  "wol": {"mac": "00:03:93:d6:5f:ec", "broadcast": "192.168.0.255"}}
```

- Files, processes and launching go through the agent in Classic, `shell`
  and `osx_crashlogs` through ssh.
- **Screenshots, mouse, keyboard:** over VNC when the target has a `vnc`
  entry (Sharing → Apple Remote Desktop → Access Privileges → "VNC viewers
  may control screen with password"). That shows and drives the whole OS X
  screen including Classic windows. `--via agent` uses the agent instead
  (Classic world only). Keys: Apple Remote Desktop reads Alt as Command and
  Meta as Option; macdbg maps `--mods cmd` and `option` accordingly.
- With `"classic": true`, `restart` restarts OS X over ssh
  (`sudo shutdown`); `site --command "SHUTDOWN YES"` only quits Classic.
- `sudo` without a password for restart and startup disk, added with
  `sudo visudo` as the **last** line (otherwise `%admin ALL=(ALL) ALL` wins):
  `brk ALL=(ALL) NOPASSWD: /sbin/shutdown, /usr/sbin/nvram`.
- Sleep is not available from the command line on 10.4 (`shutdown` has no
  `-s`), but works over VNC via Apple menu → Sleep.
- Start Classic over ssh: `open "/System/Library/CoreServices/Classic Startup.app"`.
- The key exchange takes about 8 s on a G3. macdbg therefore keeps one ssh
  connection per Mac open for 10 minutes (`ControlMaster`); every further
  command then takes under 0.1 s.
- If the Mac gets different IP addresses under OS 9 and OS X (DHCP), it
  needs two targets or a fixed address in the router.

**Startup disk (OS 9 and OS X):** `startup_disk` shows or changes the Open
Firmware boot device (`boot-device`), so the next restart boots the system
you want. The target field `boot` maps volumes to their partition numbers
(on OS X `diskutil list`: `disk0s9` → 9). On OS 9 it goes through the
agent (`SITE BOOTDEV`, Name Registry, written to NVRAM), on OS X and from
inside Classic over ssh (`sudo nvram`).

```bash
macdbg startup_disk --target iBookG3                       # show
macdbg startup_disk --target iBookG3 --volume OSX --restart true      # OS 9 → OS X
macdbg startup_disk --target iBookG3-osx --volume OS922 --restart true  # OS X → OS 9
```

If something goes wrong: hold Option at power-on (choose the startup
disk) or Command-Option-P-R (reset NVRAM).

## Targets

`~/.config/macdbg/targets.json` (example: `examples/targets.example.json`).
Passwords as `${VAR}` from the environment. The machines from
`~/.config/classic-mac-hardware/machines.json` are merged in underneath
(`targets_import` only creates the shell, passwords are not copied).

## Projects and updates

Ports are registered as projects (target, folder and app name on the Mac,
repo, build, logs) — Claude picks for itself what it is working on:

```bash
macdbg project_add --name s4 --target powerbook-g3 --mac-dir "/Macintosh HD/Spiele/S4" \
    --app S4PPC --repo ~/Coding/Siedler4-PPC --build retro68/build-german-debug/S4PPC.bin \
    --logs S4PPC-Debug.log S4AUTOTEST.log
macdbg projects                      # list + current project
macdbg project_select --name s4      # remembers the choice, agent puts LaunchAPPL uploads into mac_dir/app
macdbg project_run                   # in the repo: upload build, start, wait for the end, fetch logs
macdbg project_status
LaunchAPPL -e tcp --tcp-address <Mac> S4PPC.bin   # the unmodified Retro68 client lands in the S4 folder
```

Without `--project`, the project whose repo contains the working directory
applies, otherwise the last selection. No more copying LaunchAPPLServer
into game folders. In the TUI: `l` list, `g` select, `a` add/edit,
`r` run, `b` playtest copy, `u` framework update. Project and target
are picked from a list (arrow keys, typing jumps to the name, Enter, Esc
cancels; with `a`, "+ new" registers a new project).

Updates: the agent's build id is a hash of its sources. If the agent on a
Mac differs, `status` (from 0.3.8, also the TUI's watch) and
`project_select`/`project_run` replace it automatically (`SITE UPDATE`, a
few seconds). An agent newer than the checkout is never set back to an
older one. To turn it off: `macdbg auto_update --state off` (all Macs) or
with `--target <id>` (that Mac only), back on with `--state on`; without
`--state` it shows the setting. `MACDBG_AUTO_UPDATE=0` turns it off for one
shell. `macdbg framework_update` fetches new
commits (`git pull --ff-only`), tests, rebuilds the agent, rolls it out and
restarts the MCP server on the new code. `framework_version` shows the
state.

## Debugging and testing (since 0.3)

**Client library** (`client/macdbg.c` + `macdbg.h`, statically linked):
the app writes through the agent's debug area — without network code.
Without an agent every call is a cheap no-op, so release builds can keep
it.

```c
MDB_Init("S4PPC");                  // once at startup
MDB_Log("loaded %s", map);          // live log, survives crashes
MDB_Checkpoint("mission-loaded");   // test scenarios wait for these
MDB_VAR(gold, MDB_T_I32);           // macdbg dbg_get / dbg_set
MDB_SetCommandHandler(OnCommand);   // macdbg dbg_cmd "goto 3"
MDB_ASSERT(units >= 0);
MDB_Poll();                         // every frame: commands, memory, profiler
```

CMake: `add_subdirectory(<repo>/client macdbg)` and `target_link_libraries(App macdbg)`;
for the profiler build the app (not the library) with
`-finstrument-functions -finstrument-functions-exclude-file-list=macdbg`.

```bash
macdbg dbg_state                     # running / exited / crashed (crash detected)
macdbg dbg_log --follow 30           # live log; dbg_checkpoints, wait_checkpoint, wait_log
macdbg dbg_cmd --text "fib 18"       # command to the app; dbg_vars / dbg_get / dbg_set
macdbg mem_history                   # memory history of app heap and partition, leak warning
macdbg profile_start; macdbg profile_report   # function times with XCOFF symbols + profile.folded (flame graph)
macdbg rec_start; macdbg rec_stop --name intro  # record real input on the Mac (100 Hz) …
macdbg replay --file .macdbg/recordings/intro.json   # … and play it back
macdbg screen_compare --reference ref/menu.png --region 0 0 640 480
macdbg state_save --name level3; macdbg state_restore --name level3   # save games (project field state)
macdbg project_test                  # all scenarios in <repo>/macdbg-scenarios/*.json
macdbg project_matrix                # the same on several Macs in parallel (project field matrix)
macdbg project_autotest --script tests/autotest/smoke.txt   # the ports' in-app autotest (see below)
macdbg video_start / video_stop      # recording via ffmpeg (target field video, e.g. a capture card)
macdbg power --action cycle --confirm YES   # smart plug (shelly/tasmota) or command
macdbg wake                          # Wake-on-LAN from sleep (target field wol)
```

**Wake-on-LAN:** `wake` sends a magic packet to the MAC address from the
target field `wol` and waits until the agent or ssh answers (a new packet
every 20 s). It only wakes from **sleep**; PowerPC Macs that are switched
off mostly don't react. On OS X, "Wake for Ethernet network administrator
access" must be on (`pmset -g` shows `womp 1`). A magic packet is a
broadcast and does not cross routers. If the host is not in the Macs' LAN,
a relay inside the LAN sends it, for example a container on the unraid
server (`tools/wol-relay`, Python standard library only):

```bash
docker build -t macdbg-wol-relay tools/wol-relay
docker run -d --name macdbg-wol-relay --network host --restart unless-stopped \
  -e WOL_ALLOW=00:03:93:d6:5f:ec macdbg-wol-relay
```

`--network host` is needed, otherwise the broadcast stays inside Docker's
bridge. The target then gets `"wol": {"mac": "…", "relay": "http://unraid:9009"}`;
instead of the relay a command works too, e.g.
`"command": "ssh root@unraid ether-wake -i br0 {mac}"`.

**Scenario** (`macdbg scenario_new --name smoke` creates a skeleton):

```json
{"state": "level3", "video": false, "profile": false,
 "steps": [{"wait_checkpoint": "started", "timeout": 60},
           {"click": [320, 240]}, {"key": "return"}, {"type": "hallo"},
           {"replay": "../.macdbg/recordings/intro.json"},
           {"wait_log": "map loaded", "timeout": 30},
           {"cmd": "ping", "expect": "pong"}, {"set": {"gold": 500}}, {"expect_var": {"gold": "500"}},
           {"compare": "menu", "region": [0, 0, 640, 480], "tolerance": 0.02}],
 "expect": {"exit": "clean", "no_asserts": true, "log_absent": ["ERROR"], "max_seconds": 300,
            "min_free_percent": 10, "no_leak": true}}
```

Reference images live in `macdbg-scenarios/ref/` (created on the first
run, `--update-refs` renews them). If the Mac freezes (the agent stops
answering), this is detected and, with `auto_power_cycle` (project) or
`power.auto` (target), the power is switched off and on; the run waits
until the agent is back.

**The ports' in-app autotest (since 0.3.2):** the ports (JA2, Mana, S4,
Thief, RA2 PPC) carry their own script runner (`options.cfg`:
`autotest=<file>`, result `result=pass|fail` in `*AUTOTEST.log`,
`<name>.bmp` per `shot`). `macdbg project_autotest --script X` uploads the
script and `options.cfg` (with `--overrides KEY=VALUE`) into `mac_dir`,
deletes old logs and screenshots, uploads the build, launches it through
the agent, waits for the end (if the app writes `result=` and stays open,
it is quit after 30 s), fetches logs, the autotest log and screenshots (as
PNG) and restores the normal `options.cfg`. `ok` only for `result=pass`;
the result goes into the run record. Project fields for it:
`autotest_log`, `options`, `outputs` (profiles, traces), `sync` (port data
files uploaded when their size differs). The ports call it through
`tools/machw.py autotest`, replacing the old way over the
classic-mac-hardware MCP with RumpusFTP and LaunchAPPLServer.

**Playtest copy (since 0.3.3):** `macdbg project_playtest` builds the port
(project field `build_cmd`, else `cmake --build` of the build folder) and
copies the app and its game data into a folder of its own per port on the
Mac — apart from `mac_dir`, where autotests and `project_run` rewrite logs
and `options.cfg`. Folder (first match): project field
`playtest_dirs[target]`; on the project's own target field
`playtest_dir`; `<playtest_root of the target>/<project name>`; on the own
target `/<volume of mac_dir>/Playtest/<project name>`; else
`/<root of the target>/<project name>`. **Playtest folder per Mac:** when
a target with an agent is added, the TUI asks the agent for the startup
volume (the first one in `SITE INFO`) and offers
`/<startup volume>/Playtests` (subfolder editable, empty = top level,
Esc = none); saved as target field `playtest_root`. Without the TUI:
`macdbg target_playtest_root --target <id>` (or `--folder` for a path of
your own). To another Mac: `--target <id>` (the TUI asks for the target,
preset to the selected machine, and for the folder there; a different
folder is remembered per project in `playtest_dirs`, as is
`--folder`). Game data: the build
bundle (field `data` relative to the build folder, else `<app> Bundle`
next to the build) over the original game folder (field `game_dir`, kept
only locally in `targets.json`, never in a repo). Only what the port's
list names is copied: `macdbg-playtest.txt` in the port repo (or field
`playtest_files`), one pattern per line, `folder/` = whole folder, `!`
excludes, case-insensitive. Before the start macdbg checks that every line
of the list finds at least one file (`macdbg playtest_check`). Without a
`game_dir` the TUI or the CLI on a terminal asks for it (or
`--game-dir PATH`); with data missing the copy only starts after asking or
with `--force true`. When a port needs more data later, it goes into its
list right away.
Files of the same size are skipped (an interrupted copy resumes), names
longer than 31 characters get the ports' HFS short name, files in
`playtest_keep` (settings, saves) are never overwritten once they are on
the Mac. `Playtest-Build.txt` in the folder names commit and date. Options:
`--build false` (copy only), `--data false` (the app only), `--launch true`
(start it afterwards), `--dry-run true`. Runs as a background job; in the
TUI key `b`.

Since 0.3.5: macdbg recognises **data already copied** by
`Playtest-Data.txt` in the playtest folder (fingerprint of path, size and
date of the selected data, written after every complete copy). While it
still matches, the job copies only the app; TUI and CLI ask first ("only
update the app?", or with changed data "copy the changes too?").
`--full true` compares every file anyway (say, after data was deleted on
the Mac), `playtest_check --mac true` shows the state. **Free space:**
before copying, the job compares what is to copy (new files whole,
replaced ones by their growth, plus the app; margin 5 % + 2 MB) with the
volume's free space from `SITE INFO` and stops before anything is copied;
`--force true` copies anyway. Mac OS 9 reports volumes above 2 GB as at
most 2 GB through that call, so there it is only a note. **Progress:**
each file as `[x/y]` with MB of MB in the log, `job_status` returns
`progress` (files and bytes done/total, current file, after every 32 KB
block), TUI and CLI show a progress bar. **Desktop alias:** `--desktop-alias true` puts a Finder
alias of the app on the Mac's desktop after the copy (name: the project's
name or `--alias-name`; an alias of the same name is replaced). On its own:
`macdbg alias --path <file/folder> [--alias name]`. The alias carries the
application's icon as its custom icon, so it is right at once, even before
the Finder knows the freshly copied application.

```bash
macdbg project_playtest --project s4 --launch true
macdbg project_playtest --project ra2 --target powermacG4 --desktop-alias true \
    --alias-name "Alarmstufe Rot 2 PPC"
macdbg project_edit --name s4 --game-dir ~/Coding/Siedler4-PPC/game_files \
    --playtest-keep Config/GameSettings.cfg
macdbg playtest_check --project s4      # game data complete per the list?
macdbg target_playtest_root --target iMacG3          # /<startup volume>/Playtests
macdbg project_playtest --project s4 --target iMacG3
```

**Autostart:** `macdbg project_autostart` makes the agent start the project
app at boot (after `--delay` s, with crash detection); `--enabled false`
turns it off, `--now` starts it right away to try it out. Agent restarts
and updates don't start the app again. The state is shown in
`project_status`.

**Clock (since 0.3.1):** the Date & Time control panel does not accept
current years, but the clock itself runs until 2040-02-06. `macdbg clock`
shows Mac and host time, `macdbg clock --set true` sets the Mac clock to
the host's local time (or `--value "YYYY-MM-DD HH:MM:SS"`). QEMU takes the
host clock at every start; real Macs keep the time.

**LaunchAPPLServer:** the agent listener replaces it. If it still runs and
occupies port 1984: `macdbg site --command "PREF launchappl_takeover 1"`
makes the agent quit it.

## CLI

```bash
macdbg status --target pbg3
macdbg put --local build/S4PPC.bin --remote "/Macintosh HD/S4/"      # .bin -> both forks + type/creator
macdbg app_launch --path "/Macintosh HD/S4/S4PPC"
macdbg tail --path "/Macintosh HD/S4/S4PPC-Debug.log" --offset 0
macdbg screenshot --local shot.png
macdbg click --x 512 --y 384 --count 2
macdbg key --code 13 --char w --mods cmd
macdbg app_quit --who S4PPC
macdbg launchappl_run --binary build/App.bin                          # Retro68-compatible, without the timeout lock
macdbg run_mark --result pass --notes "Intro + menu ok"
macdbg commit --message "Fix palette fade" --add-all                  # with Tested-on trailer
macdbg ftpd_serve --root ./share --port 2100                          # own host FTP server
```

`macdbg --help` lists all commands, `macdbg <command> --help` their
parameters (without installing: `python3 -m macdbg` in the repo or
`PYTHONPATH=/path/to/repo`).

## MCP (Claude Code)

```bash
claude mcp add --scope user macdbg --env PYTHONPATH=/path/to/macppc-debug-interface -- python3 -m macdbg mcp
```

Inside the repo folder itself the bundled `.mcp.json` is enough. Every CLI
command is a tool (same parameters). After an update of macdbg restart the
MCP server (or use `framework_update`), otherwise it keeps running with the
old code. Long runs (`launchappl_run`, `wait_exit`, `shell --background`)
return a job id → `job_wait`. `screenshot` also returns the PNG directly as
an image.

## Building the agent

```bash
tools/build-agent.sh      # agent/build/MacDbgAgent.bin
tools/package.sh          # dist/MacDbgAgent-<version>.bin
tools/emu-os9.sh start    # Mac OS 9.2.2 in QEMU with the agent (ports 12121, 2122-2129, 11984); stop / cycle
```

## Tests

```bash
python3 -m unittest discover tests
```

Status after 0.3.8 (2026-12-08): 60 host unit tests pass. iBook G3 on
OS X 10.4.6: agent as a startup item in Classic (6 Classic starts by hand,
plus Classic at login after an OS X restart), auto update in Classic,
files, `ps`, launching SimpleText, typing text, clicking "Don't Save",
screenshot, quitting Classic; ssh with a shared connection (9 s for the
first command, then 0.08 s), `shell`, `osx_crashlogs`, `restart` over ssh;
VNC: screenshot (1 s), typing in TextEdit, Command-Q, click; sleep over
VNC, `wake` (awake after 6.5 s, from sleep according to `system.log`);
`startup_disk` both ways: OS 9 → OS X (the first attempt without the NVRAM
flag booted OS 9 again), OS X → OS 9 through `sudo nvram` and back again,
each time followed by Classic with the agent at login.

Status 0.3.8 (2026-12-07): 53 host unit tests pass. On the Power Mac G4
and the iBook G3: autostart from Startup Items after a restart, the G4 60 min
without sleep (`keep_awake`), on the iBook auto-update on `status`
(0.3.7 → 0.3.8) and the `auto_update` switch off/on.

Status 0.3.7 (2026-12-07): 50 host unit tests pass. Checked on real
hardware: Power Mac G4 Sawtooth and iBook G3 700 MHz (750FX) with
`status`, `sysinfo`, file listing, download and agent update 0.3.1 → 0.3.7,
on the iBook with a (locked) CD inserted.

Status 0.3.6 (2026-12-02): 50 host unit tests pass. Checked in QEMU: a
playtest copy of a project to a target other than its own, startup volume
found by the agent (`/<startup volume>/Playtests`), a second run only the
app, `--folder` remembered per target, launch from the folder; the agent
check works again with an editable install. TUI: project and target lists
in a pseudo terminal. Not on real hardware yet.

Status 0.3.5 (2026-12-02): 44 host unit tests pass. Checked in QEMU:
`[x/y]` progress and `progress`, the space check against `SITE INFO`, a
second run copies only the app thanks to `Playtest-Data.txt`, `full`
compares everything, changed data is copied file by file. TUI: the action
list now always fits (DETAILS shrinks, the target list scrolls).

Status 0.3.4 (2026-12-01): 41 host unit tests pass. The five ports' data
lists checked against the real data (all complete), a dry run of
`project_playtest` for JA2 in QEMU (540 files, 930 MiB instead of 962),
the CLI's questions on a terminal tested.

Status 0.3.3 (2026-11-30): 38 host unit tests pass. `project_playtest` checked
in QEMU (test app standing in for a port): CMake build, data folder with a
subfolder and HFS short names, app as MacBinary, `Playtest-Build.txt`,
launch from the playtest folder (log written there), a second run skips
unchanged data; TUI key `b`. Not on real hardware yet.

Status 0.3.2 (2026-11-28): 32 host unit tests pass. `project_autotest` checked
in QEMU (with the test app standing in for a port): pass, fail, app stays
open after `result=` (quit through the debug channel), upload of `sync`
files, screenshots as PNG, `options.cfg` restored; also S4 PPC's
`tools/machw.py autotest`. Fixed: quitting a running app now tries the
debug channel first (a quit Apple event wedged apps without a handler).
Not yet on real hardware.

Status 0.3.1 (2026-11-28): 30 host unit tests pass. `SITE TIME`/`clock`
checked in QEMU (up to 2040-02-06 06:28:15, file dates correct afterwards).
**First real hardware:** PowerBook G3 Lombard, Mac OS 9.2.2 (German): agent
update 0.3.0 → 0.3.1, directories, MacBinary up-/download of both forks,
rename/move, delete, GETINFO, PS, INFO, SHOT, clock set to 2026 (kept
across a restart), restart via `SITE RESTART` with the agent in Startup
Items (reachable again after ~80 s). Not yet checked on real hardware:
`project_run`, debug library, recording/playback, profiler, scenarios.

Status 0.3 (2026-11-27): 29 host unit tests pass. Checked in QEMU: client
library (log, checkpoints, variables, commands, memory), profiler with
symbol names and times, crash detection, scenario with click/keys/
variables/image compare, recording real input (QEMU monitor
`sendkey`/`mouse_button`) and exact playback including Shift, saving/
restoring game state (with resource fork), matrix with a reachable and an
unreachable target, video (ffmpeg), freeze → detection → power cycle
(`tools/emu-os9.sh stop/start`) → agent back, autostart on/off across
restarts, only one agent with a duplicate startup item. Not checked:
taking over a running LaunchAPPLServer (not in the image), smart plugs,
real hardware.

Status 0.2 (2026-11-27): 20 host unit tests pass. Checked in QEMU:
automatic agent update 0.1 → 0.2, `project_run` (upload into the project
folder, end detected, logs in the run record), unmodified Retro68
`LaunchAPPL -e tcp` against the agent listener (app in the project folder,
`out` returned, early abort without port lock), `framework_update` with
rebuild and rollout. `tests/macapp/` is a small test app for this.

Status 0.1 (2026-11-27): host unit tests (MacBinary, host ftpd, LaunchAPPL
against a fake server, PNG, MCP) pass. Agent checked in QEMU (Mac OS
9.2.2, G3): FTP transfers (1 MB binary identical), MacBinary upload/
download (forks + type identical), SETTYPE/GETINFO, ALIAS, rename/move, PS,
LAUNCH, QUITAPP, SHOT (1024×768), mouse/click/double-click, Cmd keys,
SITE UPDATE, LaunchAPPLServer via the native client (Retro68
AutomatedTests `Log`, `File`). **Not yet on real hardware** and not tested
on 8.6 / OS X.

## Security

The agent, LaunchAPPLServer and the host ftpd are meant for a trusted LAN:
without a password the agent gives full file system access and starts
programs. Set a password in `MacDbgAgent Prefs` (System Folder/Preferences)
and don't expose the ports to the internet.
