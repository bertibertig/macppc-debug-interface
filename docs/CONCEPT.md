Deutsch | [English](CONCEPT.en.md)

# macppc-debug-interface — Konzept

Ein Werkzeug, mit dem ein Agent (Claude Code per MCP) oder ein Mensch (per
CLI) Ports auf echten PowerPC-Macs testen, debuggen, fernsteuern, Ergebnisse
committen und Dateien übertragen kann:

- **Mac OS 8.6, 9.0, 9.0.4, 9.1, 9.2.1, 9.2.2** (Classic, Open Transport)
- **Mac OS X 10.0 – 10.4.11** (PowerPC; Classic-Umgebung bis 10.4)

Stand: 2026-11-27, Version 0.1.

## 1. Ausgangslage

Die Ports (JA2-PPC, ManaPower, Siedler4-PPC, Thief-PPC, …) benutzen heute:

| Baustein | Rolle | Probleme (aus den `docs/findings.md` der Ports) |
|---|---|---|
| Retro68 `LaunchAPPL` + `LaunchAPPLServer` (TCP 1984) | App übertragen, starten, auf Ende warten, `out` zurück | Ein Client, der vor dem App-Ende trennt (MCP-Timeout 45 s), lässt Port 1984 für 8–12 min zu. Der Server schreibt seine Antwort mit blockierendem `Snd` (`OpenTptStream::write`), bei totem Peer hängt er, bis OT-TCP aufgibt. App landet immer als `Retro68App` im Server-Ordner → pro Projekt eine eigene Server-Kopie. Nur ein Server pro Port. |
| RumpusFTP (TCP 21) | Dateien, Logs | Kommerziell, muss pro Mac installiert und konfiguriert werden. Kostet im Test bis zu 27 % der CPU-Zeit der App (S4: 21 s von 76 s `processActiveTime`). Kein Zugriff auf Prozesse, Screen, Eingabe. |
| classic-mac-hardware-mcp | MCP-Fassade über beide | Upstream-Repo existiert nicht mehr (nur lokale Kopie). 45-s-Timeout, siehe oben. |
| `tools/machw.py` (pro Port kopiert, 4 abweichende Versionen) | Workaround: ruft `LaunchAPPL` selbst auf, MCP nur für Dateien | Duplikat in jedem Repo. |
| Cam Link + ffmpeg | Bild vom Mac | Nur Video, keine exakten Screenshots. |
| QEMU mac99 / DingusPPC (`os9-emu.sh`) | Emulator-Smoke-Tests | Kein Netz konfiguriert, Deploy nur per hfsutils ins Image. |

Was fehlt: Prozessliste, App beenden, Screenshot vom echten Framebuffer,
Maus/Tastatur fernsteuern, Systeminfo, Neustart, Ressourcen-Forks/Typ/Creator
sauber übertragen, Ergebnisse mit dem Commit verknüpfen, ein Werkzeug für
alle Ports statt Kopien, OS-X-Ziele.

## 2. Architektur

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

### 2.1 Host: `macdbg` (Python ≥ 3.10, nur Standardbibliothek)

Eine **Operations-Registry** (`macdbg/ops.py`): Jede Fähigkeit ist eine
Funktion mit Name, Parametern (Typ, Pflicht, Hilfe) und Rückgabe. Daraus
entstehen automatisch

- die **MCP-Tools** (`macdbg mcp`, stdio, JSON-RPC, ohne `mcp`-Paket) und
- die **CLI** (`macdbg <op> --param wert`).

Damit gibt es genau eine Implementierung pro Funktion, und alles, was der
Agent kann, kann auch der Mensch (und umgekehrt).

Backends je Ziel (in `targets.json` konfiguriert, mehrere gleichzeitig):

| Backend | Protokoll | Ziel-OS | Kann |
|---|---|---|---|
| `agent` | FTP + `SITE`-Erweiterungen zu MacDbgAgent | 8.6–9.2.2, Classic unter 10.0–10.4 | Dateien (Data/Rsrc/MacBinary), Typ/Creator, Prozesse, Start/Beenden, Screenshot, Eingabe, Systeminfo, Neustart, Volumes flushen |
| `launchappl` | Retro68-LaunchAPPL-TCP-Protokoll, nativ in Python nachgebaut | wo LaunchAPPLServer läuft | `.bin`/`.APPL` übertragen + starten + Ausgabe holen, Server-Upgrade |
| `ftp` | Standard-FTP (RumpusFTP, OS-X-ftpd, beliebig) | alle | Dateien, Logs (Fallback, Kompatibilität zu den bestehenden Setups) |
| `ssh` | OpenSSH (mit Legacy-Algorithmen für 10.2–10.4) | OS X | Shell, Prozesse, `kill`, `screencapture`, `sw_vers`/`system_profiler`, CrashReporter-Logs, Dateien per `cat`, Typ/Creator über Python 2.3 `MacOS`-Modul, `gdb` |

**Native LaunchAPPL-Implementierung** (`macdbg/launchappl.py`): Das
Protokoll ist klein (`Retro68/LaunchAPPL/Common/ServerProtocol.h`,
`Client/StreamBasedLauncher.cc`): 1 Byte Kommando (1 = launch,
2 = upgradeLauncher), 4 Byte Typ, 4 Byte Creator, Größe Data-Fork und
Rsrc-Fork (je u32 BE), dann die Forks. Antwort: u32 Ergebnis, bei 0 u32
Länge + Inhalt der `out`-Datei. Der Python-Client

- liest MacBinary (`.bin`), `.APPL` + `.rsrc`/`%`-AppleDouble selbst,
- hält die Verbindung **bis zum App-Ende** offen (kein 45-s-Kill → kein
  gesperrter Port), läuft als Hintergrund-Job (MCP-Aufruf kehrt sofort
  zurück, `job_wait`/`job_status` fragen nach),
- wiederholt abgelehnte Verbindungen (der alte SIGPIPE-Fall, Exit −13)
  geduldig und meldet, dass der Port durch einen fremden Client blockiert ist,
- kann `LaunchAPPLServer` per `upgradeLauncher` aktualisieren.

Das Retro68-Binary `LaunchAPPL` bleibt als Alternative nutzbar
(`launchappl_binary`), z. B. für Serial/Shared-Folder/Executor-Backends.

**Eigener Host-FTP-Server** (`macdbg/ftpd.py`): Minimaler, vollständiger
FTP-Server (USER/PASS, PASV/EPSV/PORT, LIST/NLST/MLSD, RETR/STOR/APPE/REST,
SIZE/MDTM, DELE/MKD/RMD/RNFR/RNTO, FEAT, SITE) auf einem Host-Ordner,
startbar per CLI (`macdbg ftpd_serve`) oder als MCP-Tool im Hintergrund
(`ftpd_start/ftpd_stop/ftpd_status`, inkl. Liste empfangener Dateien). Zweck:

- OS-X-Ziele holen Builds per `ssh … curl ftp://host/…` (Tigers scp/sftp
  sind mit modernem OpenSSH oft zickig),
- Fetch/Anarchie/Interarchy auf OS 8/9 können ohne Agent Dateien holen und
  Logs ablegen (z. B. bei einem Mac, auf dem nur LaunchAPPLServer läuft),
- Emulatoren (QEMU/SheepShaver) bekommen einen Austauschordner,
- Agent-„Push“ (geplant: `SITE PUSH`, der Mac lädt Crash-Logs selbst hoch).

### 2.2 Mac: MacDbgAgent (C, Retro68 PowerPC, Open Transport)

Ein eigener, kleiner **FTP-Server für Classic Mac OS**, der RumpusFTP ersetzt
und zugleich Debug-Agent ist. Er spricht Standard-FTP (jedes FTP-Programm
kann ihn direkt benutzen) und erweitert es über `SITE`-Befehle:

| Bereich | Befehle |
|---|---|
| Dateien | `LIST NLST MLSD RETR STOR APPE REST SIZE MDTM DELE MKD RMD RNFR RNTO CWD CDUP PWD` |
| Forks | `SITE FORK DATA\|RSRC\|MACB` — Data-Fork, Rsrc-Fork oder MacBinary II (Download baut MacBinary, Upload dekodiert in beide Forks + Typ/Creator/Flags) |
| Finder-Info | `SITE GETINFO pfad`, `SITE SETTYPE pfad TYPE CREA`, `SITE ALIAS ziel[<TAB>alias]` (Alias, Standard auf dem Schreibtisch) |
| Prozesse | `SITE PS`, `SITE LAUNCH pfad`, `SITE QUITAPP psn\|name` (Apple Event `quit`), `SITE FRONT psn\|name` |
| Bild | `SITE SHOT [pfad]` — Framebuffer des Hauptmonitors (1–32 bpp + CLUT) als Rohdatei, Host macht PNG |
| Eingabe | `SITE MOUSE x y`, `SITE CLICK x y [ticks]`, `SITE KEY code [char] [mods]`, `SITE KEYDOWN/KEYUP code`, `SITE TYPE text` |
| System | `SITE INFO` (OS-Version, Maschine, CPU, Takt, RAM, OT-Version, Bildschirm, Volumes, freier Speicher), `SITE FLUSH`, `SITE RESTART YES`, `SITE SHUTDOWN YES`, `SITE BEEP` |
| Agent | `SITE QUIET sekunden` (seltener aufwachen während Messungen), `SITE INDEXING [STOP\|OFF\|ON]` (Sherlock-Indizierung, aus solange der Agent läuft), `SITE LOG`, `SITE VERSION`, `SITE EXIT` |

Designentscheidungen:

- **Ein Event-Loop, alles nicht-blockierend.** OT-Endpunkte synchron +
  non-blocking, gepollt mit `OTLook`; jede Sende-/Empfangsoperation hat
  Puffer statt blockierender `Snd` (das ist genau der Fehler, der
  LaunchAPPLServer hängen lässt). Bis zu 4 Kontrollverbindungen gleichzeitig.
- **Wenig CPU während Tests.** `WaitNextEvent`-Schlafzeit: 0 bei laufender
  Übertragung, 6 Ticks mit offener Sitzung, 30 Ticks ohne Sitzung,
  `SITE QUIET` bis 300 Ticks. Ziel: messbar unter RumpusFTP.
- **Feste Passive-Ports** (Standard 2122–2129, rotierend), damit
  Firewalls und QEMU-`hostfwd` funktionieren. PASV meldet die IP der
  Schnittstelle; der Python-Client nimmt ohnehin die Host-Adresse der
  Kontrollverbindung.
- **Pfade**: `/` listet alle Volumes, `/Macintosh HD/Spiele/S4/…` sonst.
  Byte-transparent; der Host kodiert/dekodiert Mac Roman. Projekt-Wurzeln
  (wie die Rumpus-Benutzer `MacSiedler`, `macthief`, …) legt der Host per
  `root` in `targets.json` fest — kein eigener Benutzer pro Projekt nötig.
- **Sicherheit** wie LaunchAPPLServer: nur für ein vertrauenswürdiges LAN.
  Optionales Passwort in `MacDbgAgent Prefs` (Textdatei neben dem Agent).
- **Prefs** als Textdatei (`port=2121`, `pasv_low=2122`, `pasv_high=2129`,
  `password=`, `idle_sleep=30`), editierbar mit SimpleText oder per FTP.
- Läuft auf 8.6–9.2.2 und in der Classic-Umgebung unter OS X ≤ 10.4.
  Carbon-Build (CarbonLib/OS X nativ) ist vorbereitet (Retro68
  `retrocarbon`), aber in 0.1 nicht getestet; für OS X nativ ist `ssh` das
  Backend.

### 2.3 Ziele (`~/.config/macdbg/targets.json`)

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

- `${VAR}` wird aus der Umgebung ersetzt, Passwörter nie im Repo.
- `extends` erbt und überschreibt (ein Mac, mehrere Projekt-Wurzeln).
- Fehlt die Datei, liest `macdbg` die bestehende
  `~/.config/classic-mac-hardware/machines.json` (Rumpus + LaunchAPPL) —
  bestehende Setups laufen sofort. Mit `"include_legacy": true` (Standard)
  werden diese Maschinen auch **unter** eine vorhandene `targets.json`
  gemischt; `targets_import` legt nur die Hülle an. Passwörter bleiben so in
  `machines.json` und werden nicht kopiert (auch TUI-Änderungen speichern
  nur die Abweichungen).

### 2.3a Projekte (ab 0.2)

Ein Port ist ein **Projekt** im selben `targets.json`:

```json
"projects": {
  "s4": {"target": "powerbook-g3", "mac_dir": "/Macintosh HD/Spiele/S4",
         "app": "S4PPC", "repo": "~/Coding/Siedler4-PPC",
         "build": "retro68/build-german-debug/S4PPC.bin",
         "logs": ["S4PPC-Debug.log", "S4AUTOTEST.log"], "launch": "agent"}
}
```

- Aktuelles Projekt: explizit (`--project`) > `$MACDBG_PROJECT_NAME` > das
  Projekt, dessen `repo` das Arbeitsverzeichnis enthält > die mit
  `project_select` gespeicherte Auswahl (`~/.config/macdbg/state.json`).
  So arbeitet eine Claude-Sitzung im S4-Repo automatisch an S4.
- `project_select` schickt `SITE PROJECT` an den Agent. Dessen
  **LaunchAPPL-Listener** (Port 1984) schreibt hochgeladene Apps dann in
  `mac_dir` unter dem Namen `app` — der unveränderte Retro68-Client
  (`LaunchAPPL -e tcp`, `make check`) landet im richtigen Spielordner, ohne
  LaunchAPPLServer-Kopie pro Projekt.
- `project_run`: Agent ggf. aktualisieren → `SITE PROJECT` → laufende Kopie
  beenden → alte Logs löschen (`clean`, Standard = `logs`) → Build als
  MacBinary nach `mac_dir/app` → `LAUNCH` → Job wartet aufs Ende (bzw.
  meldet „agent unreachable“ nach einem Absturz) → Logs in
  `<repo>/.macdbg/runs/<run>/`. Mit `launch: launchappl` geht derselbe Lauf
  über den Listener des Agents (inkl. `out`).
- `project_playtest` (ab 0.3.3): bauen (`build_cmd` bzw. `cmake --build`)
  → App + Spieledaten (`data`, Standard `<app> Bundle`) in den
  Playtest-Ordner: `playtest_dirs[Ziel]`, auf dem eigenen Ziel
  `playtest_dir`, sonst `<playtest_root des Ziels>/<Name>` (beim Anlegen
  des Ziels `/<Startvolume>/Playtests`), sonst `/<Volume von mac_dir>/Playtest/<Name>`
  bzw. `/<root>/<Name>`; getrennt von `mac_dir`; gleiche
  Größe wird übersprungen, `playtest_keep` nie überschrieben, HFS-Kurznamen
  wie in den Ports, `Playtest-Build.txt` mit Commit. Hintergrund-Job.
  Daten: Bundle über `game_dir` (Original-Spieleordner, nur lokal), gefiltert
  durch `macdbg-playtest.txt` des Ports; `playtest_check` prüft, ob jede
  Zeile Dateien findet, sonst Rückfrage bzw. `force`. Ab 0.3.5: erst die
  Ordner auf dem Mac auflisten (Plan: senden / gleich / behalten), dann
  Platz prüfen (`SITE INFO` `free_mb`, Zuschlag 5 % + 2 MB, Abbruch vor
  der ersten Datei), dann senden mit Fortschritt (`Job.set_progress`,
  `progress` in `job_status`). `Playtest-Data.txt` (Fingerabdruck der
  Daten) lässt Folgeläufe nur die App kopieren; `full` vergleicht alles.
- `project_status`, `project_logs`, `project_add/edit/remove`, `projects`.

### 2.3b Selbst-Update (ab 0.2)

- Die Build-ID des Agents ist ein Hash seiner Quellen
  (`python3 -m macdbg.update hash`); `tools/build-agent.sh` kompiliert sie
  ein (`SITE VERSION` → `MacDbgAgent 0.2.0 build 67697ef2 …`) und legt sie
  als `MacDbgAgent.build` neben die `.bin`.
- Der erste Zugriff einer Session auf einen Mac, `status`, `project_select`
  und `project_run` ersetzen einen veralteten Agent automatisch (`SITE UPDATE`, ~3 s), solange kein Job auf
  dem Ziel läuft. Ist der Agent neuer als `AGENT_VERSION` im Checkout, bleibt
  er (kein Rückschritt; `agent_update --force` erzwingt es). Abschalten:
  `auto_update --state off [--target id]` (schreibt `"auto_update": false`
  global oder in den `agent`-Eintrag des Ziels) oder `MACDBG_AUTO_UPDATE=0`.
  `agent_update` erzwingt es einzeln.
- MCP-Server starten sich auf neuem committeten Host-Code selbst neu (alle
  30 s geprüft, nur wenn nichts läuft) und sagen es ihrer Session.
- `framework_update`: `git pull --ff-only` (nur mit Upstream und sauberem
  Baum) → Unit-Tests (bei Fehler Abbruch, nichts wird ausgerollt) → Agent
  neu bauen → an alle Agent-Ziele, die abweichen (in einem Unterprozess mit
  dem neuen Host-Code) → hat sich der Host-Code geändert, startet sich der
  MCP-Server neu (`execv`, sobald kein Aufruf und kein Job läuft; stdin wird
  ungepuffert gelesen, damit nichts verloren geht; danach
  `notifications/tools/list_changed`).
- `framework_version` zeigt Git-Stand, Build-IDs und die Agents der Ziele.

### 2.4 Läufe und Commits

- Jeder `run_app`/`launchappl_run`/`app_launch` legt einen **Run-Record**
  an: `.macdbg/runs/<zeit>-<ziel>.json` im aktuellen Projekt (Ziel, OS,
  Binary-SHA-256, Git-HEAD + dirty-Flag, Dauer, Ergebnis, `out`,
  heruntergeladene Artefakte, Screenshots).
- `run_mark` setzt Ergebnis/Notiz (pass/fail/crash/hang).
- `commit` (CLI und MCP) macht `git commit` und hängt Trailer an:
  `Tested-on: pbg3 (Mac OS 9.2.2, G3 333): pass, run 20261127-213000`.
  So steht in der Historie, auf welcher Hardware ein Stand lief.

## 3. Operationen (MCP-Tools = CLI-Befehle)

| Gruppe | Operationen |
|---|---|
| Ziele | `targets`, `status` (Ping, offene Ports, Agent-Version, OS) , `targets_import` |
| Dateien | `ls`, `stat`, `get`, `put`, `rm`, `mkdir`, `mv`, `settype`, `alias` (Finder-Alias, Standard auf dem Schreibtisch), `tail` (Log ab Offset, für Polling), `sync` (Ordner hochladen, nur geänderte Größen, HFS-31-Zeichen-Prüfung), `cat` |
| Start | `launchappl_run` (Job), `app_launch` (Agent, blockiert nichts), `app_quit`, `app_front`, `ps`, `wait_exit` (Job: bis Prozess weg ist), `job_status`, `job_wait`, `job_list` |
| Debug | `sysinfo`, `screenshot` (PNG lokal + als Bild im MCP-Ergebnis), `log_collect` (Liste von Remote-Logs in einen lokalen Ordner), `agent_log` |
| Steuern | `mouse`, `click`, `key`, `type_text`, `restart`, `flush` |
| Host-FTP | `ftpd_start`, `ftpd_stop`, `ftpd_status`, `ftpd_serve` (CLI, Vordergrund) |
| OS X | `shell`, `osx_crashlogs` (+ `ps`, `screenshot`, `get`/`put`, `sysinfo` über ssh) |
| Läufe | `runs`, `run_mark`, `commit` |
| Projekte | `projects`, `project_add`, `project_edit`, `project_remove`, `project_select`, `project_status`, `project_run` (Job), `project_logs` |
| Framework | `framework_version`, `framework_update`, `agent_update` |
| Roh | `site` (beliebiger SITE-Befehl), `agent_deploy` (Agent per LaunchAPPL/FTP auf den Mac bringen) |

## 4. Typische Abläufe

**Port testen (Projekt, ab 0.2):** im Port-Repo `project_run` → Job →
`job_wait` → Logs liegen im Run-Record → `screenshot`/`click` nach Bedarf →
`run_mark pass` → `commit`. Ein anderer Port: `project_run --project mana`.

**Neuer Build, schneller Test (Agent):**
`put build/S4PPC.bin /…/S4PPC --macbinary` → `app_launch /…/S4PPC` →
`tail /…/S4PPC-Debug.log` (Polling) → `screenshot` → `app_quit` →
`run_mark pass` → `commit -m "…"`.

**Kompatibel zu Retro68-Tests (LaunchAPPL):**
`launchappl_run build/App.bin` → Job läuft, bis die App endet → `out`
landet im Run-Record. Kein Timeout-Kill, Port bleibt offen.

**Hängt die App:** `ps` zeigt sie; `app_quit` (Apple Event); hilft das
nicht: `screenshot` zur Dokumentation, `flush`, `restart YES`.

**OS X 10.4:** `put` (ssh) → `shell "cd …; ./App.app/Contents/MacOS/App"`
als Job → `osx_crashlogs` → `screenshot` (screencapture).

## 5. Fahrplan

- **0.1 (dieses Repo):** Host-Paket komplett (Registry, CLI, MCP, natives
  LaunchAPPL, FTP-Client, Host-ftpd, ssh, Runs/Commit, PNG); MacDbgAgent
  mit FTP-Kern, Forks/MacBinary, PS/LAUNCH/QUITAPP/FRONT, SHOT, Eingabe,
  INFO, FLUSH/RESTART, QUIET. Tests: Unit-Tests auf dem Host, Agent in QEMU
  (OS 9.2.2) und auf dem PowerBook.
- **0.2 (umgesetzt):** LaunchAPPL-kompatibler Listener im Agent (ohne
  Hänger, App-Name und Ordner je Projekt), Projekt-Registry mit
  `project_run`, Build-IDs, automatisches Agent-Update, `framework_update`.
- **0.2.x:** `SITE PUSH` zum Host-ftpd, Video-Capture (Cam Link) als Job,
  `os9-emu.sh`-Funktionen (Image vorbereiten, Netz, Agent in Startobjekte)
  als `emu_*`-Operationen, Multi-Monitor-Shots.
- **0.3:** Carbon-Build des Agents (OS X nativ ohne ssh), Crash-Erkennung
  (Agent merkt, dass die App ohne Quit verschwand; MacsBug-Log einsammeln),
  Speicher-Peek/Poke über `SITE PEEK` für Debug-Builds, Remote-Profiler-
  Hooks (CSV-Streaming), Gestalt-/Extension-Inventar für 8.6-Kompatibilitäts-
  prüfungen.

## 6. Grenzen

- Kein Quellcode-Debugger: Breakpoints/Register gibt es nur mit MacsBug
  bzw. `gdb` (OS X). Der Agent liefert Prozess-, Datei-, Bild- und
  Eingabe-Kontrolle; Speicher-Peek ist für 0.3 geplant.
- Classic Mac OS kennt kein „kill“. `app_quit` schickt `quit`; reagiert die
  App nicht, bleibt nur `restart` (der Agent läuft, solange das System nicht
  hängt; ein harter Hänger braucht weiterhin den Menschen).
- Eingabe-Injektion über Event-Queue + Low-Memory (Maus, `KeyMap`) wirkt
  bei Event-basierten Apps zuverlässig; Spiele mit eigenem Input-Pfad
  (InputSprocket) brauchen weiterhin ihr In-App-Autotest-Skript.

## 7. Stand 0.1 und Erkenntnisse (2026-11-27)

Umgesetzt wie in Abschnitt 2–3 beschrieben, dazu:

- **Paket für den Mac:** `dist/MacDbgAgent-0.1.0.bin` (MacBinary II, von
  `tools/package.sh` gebaut und geprüft). Erstinstallation per LaunchAPPL,
  FTP oder Datenträger; danach `agent_deploy --method agent` →
  `SITE UPDATE` (Agent benennt sich in `MacDbgAgent.old` um, legt die neue
  Version an seinen Platz, startet sie und beendet sich ohne weiteres
  `WaitNextEvent`, damit die neue Kopie den Port bekommt; sie versucht den
  Port ohnehin alle 2 s erneut).
- **Host-Setup/TUI:** `tools/macdbg-setup` (Prüfung + TUI), `macdbg tui`
  (curses): Ziele anlegen/bearbeiten/importieren, Ping/Watch, Self-Test
  (8 Schritte: Ping, Port, Sysinfo, Volumes, 64-KB-Roundtrip mit Typ/Creator,
  PS, Screenshot, LaunchAPPL-Port), Deploy, Host-ftpd, SITE-Konsole.
- **Emulator:** `tools/emu-os9.sh` bootet OS 9.2.2 in QEMU mit Agent in den
  Startobjekten und Portweiterleitung (12121, 2122–2129, 11984).

Erkenntnisse aus dem Test in QEMU:

- Maus über Low-Memory (`MTemp`/`RawMouse`/`CrsrNew`) bewegt den Zeiger
  unter 9.2.2 mit USB-Maus nicht. Der **Cursor Device Manager**
  (`_CursorDeviceDispatch`, nur 68k-Trap → über Mixed Mode aufgerufen)
  funktioniert: `CursorDeviceMoveTo`, `ButtonDown`, `ButtonUp`.
- Ein Klick, der ein Menü öffnet, blockiert den Agent: Während der Menu
  Manager trackt, bekommt kein Hintergrundprozess Zeit, der Agent konnte
  die Taste nie loslassen (Mac hing). Loslassen und Mehrfachklicks laufen
  deshalb in einem **Time-Manager-Task** (Interrupt-Zeit). Doppelklicks
  brauchen das ebenfalls — zwei getrennte `SITE CLICK` sind zu langsam.
- QEMU-`hostfwd` nimmt Verbindungen auch an, wenn im Gast niemand lauscht;
  `status` zeigt dort „open“. Echte Prüfung: Agent-Version bzw. Self-Test.
- `PBHGetVInfo` liefert bei HFS+ > 2 GB gedeckelte Größen (free > size
  möglich); 0.2: `PBXGetVolInfo`.

Offen für 0.1 → 0.2: Test auf dem PowerBook G3 (9.2.2), unter 8.6
(DingusPPC/7600) und in der Classic-Umgebung; OS-X-ssh-Backend gegen 10.4
prüfen.

## 8. Stand 0.2 (2026-11-27)

In QEMU (Mac OS 9.2.2) geprüft:

- Agent 0.1 → 0.2 automatisch beim ersten `project_select` (3 s).
- `project_run` über den Agent: Upload als `AlphaPPC` in den Projektordner,
  Start, Job erkennt das Ende, Log landet im Run-Record des Repos; das
  Projekt wurde aus dem Arbeitsverzeichnis erkannt.
- Unveränderter Retro68-Client `LaunchAPPL -e tcp` gegen den Listener des
  Agents: App landet als `BetaPPC` im Ordner des gewählten Projekts, `out`
  kommt zurück. Client nach 1 s abgebrochen → nächster Upload sofort
  angenommen (kein 8–12-min-Hänger), die App lief weiter.
- `framework_update` mit simulierter Agent-Änderung: Tests, Neubau,
  Ausrollen und Prüfung der Build-ID in 6,6 s; Projektwahl übersteht den
  Neustart des Agents (Prefs).

Hinweis: Der Retro68-Client nutzt fest Port 1984. Läuft auf dem Mac noch ein
LaunchAPPLServer, meldet der Agent „port busy“ und versucht es alle 10 s
erneut — LaunchAPPLServer beenden (oder aus den Startobjekten nehmen), dann
übernimmt der Agent.

## 9. Stand 0.3 (2026-11-27): Debuggen und Testen

Neu: Debug-Bereich im System-Heap (Gestalt `'MDbg'`) mit Client-Bibliothek
(`client/`), Profiler (`-finstrument-functions`, Timebase), Speicherverlauf,
Absturz- und Einfrier-Erkennung, Eingabe-Recorder (Time Manager 100 Hz +
Event-Queue), Testszenarien mit Erwartungen, Bildvergleich, Spielstände,
Matrix über mehrere Macs, Video per ffmpeg, Power-Cycle über Steckdose oder
Befehl, Autostart der Projekt-App, LaunchAPPLServer-Übernahme (Pref).

Erkenntnisse aus den QEMU-Tests:

- Der Finder öffnet beim Hochfahren **jedes Dokument** in Startobjekte.
  Prefs und Profile neben dem Agent wurden von SimpleText offen gehalten,
  Änderungen gingen verloren → alle Agent-Dateien liegen jetzt im
  Preferences-Ordner, und Prefs werden geflusht.
- Nach hartem Ausschalten direkt nach einem Update lagen `MacDbgAgent` und
  `MacDbgAgent.old` in Startobjekte, beide starteten → der Agent ist jetzt
  Einzelinstanz (der jüngere Prozess weicht nach 6 s).
- Synthetische Klicks: Das System übernimmt die neue Zeigerposition erst im
  nächsten VBL; `SITE CLICK` wartet darauf, sonst traf der erste Klick nach
  dem Booten die alte Position.
- Der Recorder sieht nur echte Eingaben; kurze Tastendrücke (< 10 ms in
  QEMU) fehlen in der `KeyMap` und werden aus der Event-Queue ergänzt. Im
  selben Abtastschritt werden Modifier vor der Taste gedrückt und nach ihr
  gelöst.
- QEMU mac99 hängt bei `system_reset` (OpenBIOS) → Power-Cycle im Emulator
  durch Beenden und Neustarten (`tools/emu-os9.sh stop|start|cycle`).
- Ein eingefrorener Mac nimmt in QEMU Verbindungen an, antwortet aber nicht:
  Szenarien prüfen mit einem kurzen Einzelversuch (8 s) statt der normalen
  Wiederholungen; Einfrieren → Power-Cycle → Agent zurück in ~2 min.

