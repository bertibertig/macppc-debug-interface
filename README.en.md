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
| `dist/MacDbgAgent-0.4.0.bin` | The package for the Mac (MacBinary II) |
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

1. Get `dist/MacDbgAgent-0.4.0.bin` onto the Mac — one of these ways:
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
   From 0.4.1 it also keeps **Sherlock's indexing** off while it runs (Mac
   OS 9 indexes daily at 0:00 by default, which takes hours and slows tests
   down): it quits the scheduler and stops an indexing that is running. The
   index begun so far stays as a partial one and Sherlock's settings are not
   changed; when you quit the agent, the schedule applies again. By hand:
   `macdbg indexing --action status|stop|off|on` (`stop` = end it now, `on` =
   allow indexing, `off` = the default). It is only stopped while the Finder,
   the agent or the indexing itself is in front, never behind a game; with
   the tick "I am using this Mac" set, a running indexing is left alone.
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

### Setting up Mac OS X 10.4 (with Classic)

On OS X macdbg works through three channels: **ssh** (shell, crash logs,
restart, startup disk), **VNC** (screenshots, mouse, keyboard on the whole
screen) and **MacDbgAgent in Classic** (files, processes, launching
programs, debug library for Classic programs). Once, on the Mac and on the
Linux machine:

1. **Fixed IP:** give the Mac's MAC address a fixed address in the router
   (System Preferences → Network → Ethernet shows it). It then has the same
   IP under OS 9 and OS X.
2. **ssh:** System Preferences → Sharing → "Remote Login" on. On the Linux
   machine create an RSA key (Tiger's OpenSSH has no ed25519) and copy it
   over:
   ```bash
   ssh-keygen -t rsa -b 2048 -f ~/.ssh/id_rsa_ibook
   ssh-copy-id -i ~/.ssh/id_rsa_ibook.pub -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedAlgorithms=+ssh-rsa brk@192.168.0.3
   ```
   macdbg enables the old algorithms itself (`"legacy": true`, the default)
   and keeps one connection per Mac open for 10 minutes (the key exchange
   takes about 9 s on a G3).
3. **VNC:** Sharing → "Apple Remote Desktop" on → Access Privileges →
   "VNC viewers may control screen with password", set a password.
   (`screencapture` from an ssh session cannot reach the screen on 10.4,
   hence VNC.)
4. **sudo without a password** for restart, startup disk and System
   Folder. Open it from the Linux machine:
   ```bash
   ssh -t brk@192.168.0.3 sudo visudo
   ```
   In vim `G` (to the end), `o` (new line), type it, `Esc`, `:wq`. The line
   must be the **last** one, otherwise `%admin ALL=(ALL) ALL` wins:
   ```
   brk ALL=(ALL) NOPASSWD: /sbin/shutdown, /usr/sbin/nvram, /usr/sbin/bless
   ```
5. **Unattended start-up:** System Preferences → Accounts → Login Options
   → "Automatically log in as"; System Preferences → Classic → "Start
   Classic when you log in"; Date & Time → "Set date & time automatically"
   (an empty PRAM battery otherwise sets the clock to 1970).
6. **Agent in Classic:** put MacDbgAgent into the Startup Items of the OS 9
   System Folder that Classic uses (from OS 9 with `agent_deploy`, from OS X
   e.g. in the Finder). Classic starts it at login.
7. **Energy Saver:** on the power adapter "sleep: never" and under Options
   "Wake for Ethernet network administrator access" (`pmset -g` shows
   `sleep 0` and `womp 1`).
8. **Add the target** to `~/.config/macdbg/targets.json`, passwords as
   `${VAR}`:
   ```json
   "iBookG3-osx": {"os": "10.4.6", "host": "192.168.0.3", "classic": true,
     "machine": "ibook-g3", "boot": {"volume": "OSX", "partition": 9},
     "ssh": {"user": "brk", "identity": "~/.ssh/id_rsa_ibook"},
     "agent": {"port": 2121, "password": ""},
     "vnc": {"port": 5900, "password": "${IBOOK_VNC_PASSWORD}"},
     "wol": {"mac": "00:03:93:d6:5f:ec", "broadcast": "192.168.0.255"}}
   ```
9. **Check:**
   ```bash
   macdbg status --target iBookG3-osx        # ssh and agent (auto update in Classic)
   macdbg sysinfo --target iBookG3-osx       # machine=Classic
   macdbg screenshot --target iBookG3-osx    # over VNC: the whole screen
   macdbg shell --target iBookG3-osx --command "sw_vers"
   ```

In use:

- With a `vnc` entry, `screenshot`, `click`, `key`, `type_text` use VNC
  (the whole screen including Classic windows); `--via agent` uses the
  agent (the Classic world only). Apple Remote Desktop reads Alt as Command
  and Meta as Option; macdbg maps `--mods cmd`/`option`.
- With `"classic": true`, `restart` restarts OS X over ssh;
  `site --command "SHUTDOWN YES"` only quits Classic, and Classic is started
  over ssh with `open "/System/Library/CoreServices/Classic Startup.app"`.
- Sleep: not from the command line on 10.4 (`shutdown` has no `-s`), but
  over VNC (Apple menu → Sleep); `wake` wakes it with a magic packet.

### Macs with several systems

A Mac with several systems (OS 9 + OS X, but also 8.6 + 9.2.2) gets **one
target per system**. They all carry the same name in `machine`; `boot`
says how to boot that system:

| Field | Meaning |
|---|---|
| `machine` | same name for all targets of one Mac |
| `boot.partition` | partition number of the volume (OS X `diskutil list`: `disk0s9` → 9; on OS 9 `startup_disk` shows its own, `…@0:10,\\:tbxi` → 10) |
| `boot.volume` | name of the volume |
| `boot.folder` | only when several systems share **one** volume: path of the System Folder on that volume; it is blessed before the restart (like System Picker) |

```json
"iBookG3":     {"machine": "ibook-g3", "os": "9.2.2", "host": "192.168.0.3",
                "agent": {"port": 2121}, "boot": {"volume": "OS922", "partition": 10}},
"iBookG3-osx": {"machine": "ibook-g3", "os": "10.4.6", "host": "192.168.0.3", "classic": true,
                "ssh": {...}, "agent": {...}, "boot": {"volume": "OSX", "partition": 9}},
"g3-os86":     {"machine": "g3", "os": "8.6", "host": "192.168.0.70", "agent": {"port": 2121},
                "boot": {"volume": "HD", "partition": 9, "folder": "System 8.6"}},
"g3-os922":    {"machine": "g3", "os": "9.2.2", "host": "192.168.0.70", "agent": {"port": 2121},
                "boot": {"volume": "HD", "partition": 9, "folder": "System Folder"}}
```

```bash
macdbg systems --target iBookG3          # systems of this Mac and which one runs now
macdbg boot_system --target iBookG3      # boot this system: switch, restart, wait
macdbg startup_disk --target iBookG3-osx # only show the startup disk
macdbg startup_disk --target iBookG3-osx --volume OS922 --restart true
```

How macdbg handles the switch:

- **Which system runs?** If the agent answers, `SITE INFO` decides:
  `machine=Classic` → the target with `"classic": true`, otherwise the
  native OS 9 target whose `os` matches the reported version (that is how
  8.6 and 9.2.2 are told apart). If only ssh answers, OS X runs.
- **Switching** always goes through the running system: on OS 9 through
  the agent (`SITE BOOTDEV` writes the Open Firmware `boot-device` to NVRAM
  through the Name Registry, `SITE BLESS` blesses a System Folder), on OS X
  and in Classic over ssh (`sudo nvram boot-device=…`,
  `sudo bless -folder9 … -use9`).
- `boot_system` sets the startup disk and, if given, the System Folder,
  restarts and waits until the wanted target answers (300 s by default).
  If the target already runs, nothing happens. If nothing answers (asleep,
  off) it stops with a hint; `wake` first.
- The targets of one Mac share host and agent port; commands to a target
  whose system is not running end up at the running one. Call `systems` or
  `boot_system` first.

If something goes wrong: hold Option at power-on (choose the startup disk)
or Command-Option-P-R (reset NVRAM).

## Targets

`~/.config/macdbg/targets.json` (example: `examples/targets.example.json`).
Passwords as `${VAR}` from the environment. The machines from
`~/.config/classic-mac-hardware/machines.json` are merged in underneath
(`targets_import` only creates the shell, passwords are not copied).

### Who is using the Mac? (tick and claims)

**Your tick.** The TUI shows a box in front of every Mac: space (or `h`) =
"I am using this Mac". While it is set, no Claude session, script or job gets
on that Mac; what is running stops at its next command (a program already
started keeps running on the Mac). It beats everything else, covers all
targets of the same Mac (same `machine` or same address) and stays until you
clear it. Only you can change it: at the Mac itself, in the TUI or in a
terminal, not via MCP. You yourself still get on the Mac.

**At the Mac (agent 0.4.0 and later).** Below the log in the agent's window:

![Agent window with the tick and the claims](docs/screenshots/agent-in-use.png)

- "I am using this Mac" is the same tick as in the TUI (also in the File menu,
  Command-U). The agent enforces it itself: transfers stop at once, LaunchAPPL
  is refused. It survives a restart and an update.
- Below it: which port and session has reserved the Mac, how much longer (for
  jobs: for how long already) and what for.
- "Cancel" takes the claims away (second click on "Really?" within 5 s). The
  session concerned is stopped and gets on the Mac again only after a new
  `mac_claim`; it is told to ask you first. Other sessions may go on at once.
  TUI `y` does the same.

Both sides are brought in step with every connection, and by an open TUI every
5 s (every 15 s for a reserved Mac, to disturb measurements little). What you
change in the TUI shows at the Mac at once if it can be reached, else at the
next contact. The tick at the Mac also keeps other FTP programs off. The agent
shows the claims of one Linux host only.

```bash
macdbg in_use on --target powermacG4 --note "testing myself"
macdbg in_use off --target powermacG4
macdbg in_use free --target powermacG4   # take away the claims of all sessions (TUI: y)
```

**Claims.** Below that, sessions can reserve a Mac: `mac_claim` (minutes,
note; `scope=session` this session only, `scope=project` every session of the
port; `wait` waits until it is free), `mac_release` gives it back,
`mac_access` shows who has it. Jobs and autotests reserve their Mac by
themselves while they run. Others are refused with a clear message. The state
is in `access.json` next to `targets.json`.

**No idle Macs, no deadlocks.** Sessions reserve a Mac right before the test
and give it back as soon as they are done, wait for something, are blocked or
ask you something. In case one forgets, macdbg sees to it itself:

| Rule | Effect |
|---|---|
| Short | A claim lasts 30 min, 60 at most (more is cut) |
| Idle | 10 min without any access to the Mac: it ends by itself. Running jobs count as access |
| Queue | Who waits with `wait` is served in order; nobody pushes in, not even who has just released |
| Told | While somebody waits, every answer to the holder says so, and the holder cannot extend |
| Taking the turn | Whoever is next has to take the free Mac within 2 min, else the next one gets it |
| No circle | Who waits may hold no other Mac, so two sessions never wait for each other |

When a claim ends by itself, its session is told with the next answer. A place
in the queue is kept for 10 min after the last sign of life; `mac_release`
gives it up, too. For a long wait a session best waits in the background and
goes on with work that needs no Mac:

```bash
macdbg mac_claim --target powermacG4 --note "autotest" --wait 3600   # ends when it is its turn
```

`mac_access` and the TUI show who waits, too. If a tick is stored, `mac_access`
first asks the Mac whether it still stands. If the Mac does not answer, it
stays off limits, and the answer says how old the tick is.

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
Mac differs, a session's first access to that Mac replaces it automatically
(`SITE UPDATE`, a few seconds), whatever the command; `status`,
`project_select` and `project_run` check every time. While a job runs there,
the update waits for the next access after it. An agent newer than the checkout is never set back to an
older one. To turn it off: `macdbg auto_update --state off` (all Macs) or
with `--target <id>` (that Mac only), back on with `--state on`; without
`--state` it shows the setting. `MACDBG_AUTO_UPDATE=0` turns it off for one
shell. `macdbg framework_update` fetches new
commits (`git pull --ff-only`), tests, rebuilds the agent, rolls it out and
restarts the MCP server on the new code. `framework_version` shows the
state.

The MCP servers of running sessions keep themselves current, too: every 30 s
they look whether the checkout has new committed code (uncommitted work does
not count), and then restart as soon as no call, no job
and no FTP server of their own runs and every job's result has been fetched
(at most 30 min after its end). Below the next answer the session reads what is new and
which instructions apply now. `auto_update --state off` turns this off, too.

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
macdbg video_start / video_stop      # record screen and sound (see below)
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
until the agent is back. `"video": "doc"` or `"bench"` records the run (`true` only with a capture card).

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

### Recording screen and sound

```bash
macdbg video_start --mode doc        # docs/playtest: up to 30 pictures/s with sound
macdbg video_start --mode bench      # benchmark: 2 pictures/s, at most 0.5 % of the time
macdbg video_stop                    # MP4 in <project>/.macdbg/video/, measurements beside it (.json)
macdbg project_run --record doc      # record a whole run; also project_autotest --record bench,
                                     # project_playtest --launch true --record true (ends with video_stop)
macdbg video_list
macdbg video_import --use chat                                        # at most 10 MB + contact sheet
macdbg video_import --use milestone --milestone M7 --title "First fight" --start 12 --end 40
macdbg video_import --use chat --source ~/phone.mp4                   # other videos too
```

| | `doc` | `bench` |
|---|---|---|
| For | docs, playtests, showing bugs | seeing what ran during a measurement |
| Pictures/s (at most) | 30 | 2 |
| Sound | yes | no |
| Time for taking pictures (at most) | 30 % | 0.5 % |
| Network while recording | yes | no, everything stays in RAM until `video_stop` (up to 16 MB) |

After every picture the recorder pauses until its share of the time is below
the limit again: on a slow Mac the picture rate drops, not the game below the
limit. `load_percent` in the result is the measured share for taking the
pictures; sending them in `doc` mode comes on top. Still take the numbers of a
benchmark series without a recording or with a capture card: in `bench` mode,
too, a picture delays the frame it is taken in (`worst_ms`).

**Measured on the iMac G3 400 MHz** (2027-01-01, screen 800×600 in millions of colors,
`tests/macapp` with `show`; fps of the game, recorded pictures/s in brackets):

| Game picture | without | `bench` | `doc` |
|---|---|---|---|
| 640×480, one bar moves | 39.7–40.0 | 39.7 (1.4) | 34.4 (29.4) |
| 640×480, every pixel changes | 40.5 | 40.3 (1.0) | 24.5 (16.2) |
| 320×240, every pixel changes | 166.5 | 165.7 (1.6) | 98.8 (25.2) |
| 640×480, without `MDB_Frame` | 39.8 | 39.5 (0.1) | 33.1 (1.6) |

In `doc` mode with much motion the sending is the limit (about 2.5 MB/s), not taking the pictures (3–7 ms);
single pictures then take up to 145 ms. Without `MDB_Frame` a picture costs about 100 ms, spread over slices.

**Where the pictures come from** (`--source auto|capture|agent`):

1. **Capture card on the host** (target field `video`, preferred): costs the Mac nothing,
   the best choice for benchmarks. Sound through the field `audio`:
   `"video": {"input": ["-f","v4l2","-i","/dev/video0"], "audio": ["-f","pulse","-i","<source>"]}`.
2. **The port itself** (client library): hands over its finished picture from RAM and its sound.
   The only way to smooth recordings with sound in software.
   ```c
   MDB_Frame(buffer, rowBytes, 640, 480, 16);   // right after showing it
   MDB_Audio(pcm, frames, 22050, 2, 16);        // what went to the Sound Manager, also in the callback
   ```
   While nobody records, each costs one comparison.
3. **The agent reads the screen**: works with every game unchanged, but without sound and
   slowly, because reading video memory is expensive on these Macs and the agent only runs
   when the game calls `WaitNextEvent`. Sound then takes a cable from the headphone jack
   to the host (target field `audio` as above, directly in the target).

Pictures wider than 400 pixels are halved (`--scale 1`: full resolution, 4× the data).
Only changed 16-pixel blocks are sent. If the Mac freezes, `doc` mode keeps
everything up to then. When the user ticks "I am using this Mac", the recording of a session ends;
one they started themselves in a terminal goes on.

**Import:** `--use chat` puts a contact sheet of 12 pictures beside the MP4, which Claude sees
directly (Claude cannot play videos). `--use milestone` writes to
`<repo>/docs/media/<milestone>/`, adds the video to `docs/media/README.md`
and returns the Markdown line for the milestone doc; nothing is committed.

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
command is a tool (same parameters). After an update of macdbg the MCP
server restarts itself (see "Projects and updates"). Long runs (`launchappl_run`, `wait_exit`, `shell --background`)
return a job id → `job_wait`. `screenshot` also returns the PNG directly as
an image.

## Building the agent

```bash
tools/build-agent.sh      # agent/build/MacDbgAgent.bin
tools/package.sh          # dist/MacDbgAgent-<version>.bin
tools/emu-os9.sh start    # Mac OS 9.2.2 in QEMU with the agent (ports 12121, 2122-2129, 11984); stop / cycle
# a second emulator beside it: EMU_ADDR=127.0.0.2 EMU_WORK_DIR=<its own folder>
```

## Tests

```bash
python3 -m unittest discover tests
```

Recording (2027-01-01, branch `feature/screen-recording`, QEMU and iMac G3,
measurements above): test app in QEMU at 640×480: 29.8 pictures/s with sound (440 Hz exactly) in `doc`
mode, 2.0 in `bench` mode (0.2 % of the time); every pixel moving 28
pictures/s; change of the picture size, 32 bit, full memory, crash of the app
and power loss while recording (QEMU only). Not checked: the other Macs,
real games, a capture card with a real device (only ffmpeg's test
picture), sound by cable, the tick ending a recording, 8-bit screens.

Status 0.4.1 (2026-12-31, not released yet): 108 host unit tests, one of
them red (`test_result_of_a_job_is_not_lost`, as before; it passes alone, in
the whole suite jobs of other tests disturb it).
**New: no Sherlock indexing while the agent runs.** In QEMU (Mac OS 9.2.2):
scheduler quit at boot, a running indexing stopped automatically and with
`stop` (mostly 5 – 10 s, once 43 s), also behind the Finder; nothing starts
over midnight (with `on` it starts at 0:01); after the agent quits, the
scheduler runs again. iMac G3: the way to stop it found by hand on a real
indexing, then update 0.4.0 → 0.4.1 and a started scheduler quit. Not tested:
Mac OS 8.6 – 9.1, Classic, the tick during an indexing, a game in front.

Status 0.4.0 (2026-12-30): 89 host unit tests pass.
**New: tick and claims in the agent's window**, in step with the TUI. Checked
in QEMU (Mac OS 9.2.2): tick at the Mac and in the TUI both ways, cancelling
during an upload, LaunchAPPL refused, tick still set after a power cut and an
agent update. Power Mac G4: update 0.3.9 → 0.4.0,
reservation shown; not clicked there. iMac G3: update 0.3.9 → 0.4.0, tick and
cancel at the Mac by remote click, tick set from macdbg.

Status 0.3.9 (2026-12-29, not released separately): 63 host unit tests pass.
**Fixed: the Mac answers ping, but the agent no longer answers.** When a
second connection arrived while the agent accepted a first one, the first
stayed in the queue for good; after four of these nobody got through any
more. Reproduced in QEMU with 0.3.8 (346 aborted connections), passed twice
with 0.3.9 (357 and 362), also a file there and back, network cable out and
in, power cut. The agent also checks every 5 s that its port is still open
and the address is right, and opens it again if not (a real change of
address is not tested). `status` and the autotest say under `reach` how a
Mac is missing: `refused` (agent not running), `deaf` (ping works, nobody
accepts), `gone` (nothing at all). After an outage: `macdbg agent_log --old
true`. None of this helps when the whole Mac has stopped. Power Mac G4:
update 0.3.8 → 0.3.9, then 6 test runs of a port.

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
each time followed by Classic with the agent at login; `systems` detects
the running system, `boot_system` OS X → OS 9 (63 s until it answered) and
OS 9 → OS X (42 s).
On OS 9: `SITE BLESS` reads the System Folder and re-blesses the same one
(two systems on one volume not tested, `bless -folder9` on OS X not
tested). `SITE SLEEP` puts the iBook to sleep (through the Finder; calling
`_Sleep` directly returned at once), but under OS 9 it wakes up by itself
after seconds to a minute, without a magic packet. Wake-on-LAN on OS 9
therefore cannot be checked; the network kept working after every
wake-up.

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
