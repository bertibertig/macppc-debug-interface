# macppc-debug-interface

Deutsch | [English](README.en.md)

Testen, debuggen, fernsteuern, committen und Dateien übertragen für Spiele-
und Programm-Ports auf PowerPC-Macs mit **Classic Mac OS (8.6 – 9.2.2)** —
von einem Linux-Rechner aus, per CLI, TUI oder als **MCP-Server** für
Claude Code. **Mac OS X 10.4 mit Classic-Umgebung** läuft auf einem iBook G3
(ssh, VNC und Agent in Classic); für native OS-X-Programme fehlt nur die
Debug-Bibliothek (siehe „Unterstützte Systeme“).

## Unterstützte Systeme

| System | Stand | Weg |
|---|---|---|
| Mac OS 9.2.2 (PowerPC) | **unterstützt** — in QEMU vollständig getestet, auf einem PowerBook G3 (Lombard) Dateien, Prozesse, Screenshots, Uhr, Agent-Update und Autostart nach Neustart geprüft, auf Power Mac G4 Sawtooth und iBook G3 (750FX) Dateien und Agent-Update | MacDbgAgent |
| Mac OS 8.6 – 9.2.1 (PowerPC) | sollte laufen (gleiche APIs, Open Transport nötig), **nicht getestet** | MacDbgAgent |
| Mac OS X 10.4 (PowerPC) | **unterstützt** (ohne Debug-Bibliothek für native Programme) — auf einem iBook G3 (10.4.6) geprüft: Shell, Crash-Logs, Neustart, Startvolume über ssh; Screenshots, Maus und Tastatur über VNC (Apple Remote Desktop); Ruhezustand + Wake-on-LAN. `screencapture` aus einer ssh-Sitzung erreicht unter 10.4 den Bildschirm nicht, daher VNC. Dateien über ssh nicht getestet, 10.0 – 10.3 nicht getestet. | ssh + VNC (geplant: Carbon-Build des Agents) |
| Classic-Umgebung unter OS X 10.4 | **unterstützt** — auf einem iBook G3 (10.4.6) geprüft: Agent als Startobjekt (6 Classic-Starts), Dateien, Prozesse, Programme starten und beenden, Tastatur, Maus, Screenshots (zeigen die Classic-Welt), Agent-Update, Classic beenden | MacDbgAgent + ssh |
| 68k-Macs | nicht unterstützt (der Agent ist PowerPC-only) | — |

Host: Linux mit Python ≥ 3.10 (keine weiteren Abhängigkeiten). Zum Bauen
des Agents und der eigenen Ports wird [Retro68](https://github.com/autc04/Retro68)
gebraucht; wer nur die fertige `.bin` aus dem Release nutzt, braucht es nicht.

**Ziele für OS X:** 10.2/10.3 testen; ein Carbon-Build von MacDbgAgent
als Anmeldeobjekt, damit Screenshots, Eingaben und die Debug-Bibliothek
auch für native OS-X-Programme gehen.

| Teil | Was |
|---|---|
| `macdbg/` | Host-Werkzeug (Python ≥ 3.10, keine Abhängigkeiten): CLI, MCP-Server, TUI, natives Retro68-LaunchAPPL-Protokoll, FTP-Client, eigener Host-FTP-Server, ssh für OS X, Run-Records + Commits |
| `agent/` | **MacDbgAgent** (C, Retro68, PowerPC, Open Transport): eigener FTP-Server für Classic Mac OS mit `SITE`-Erweiterungen für Prozesse, Screenshots, Maus/Tastatur, Systeminfo, Selbst-Update, plus LaunchAPPL-kompatibler Listener (Port 1984), der Apps in den Ordner des gewählten Projekts legt |
| `dist/MacDbgAgent-0.4.0.bin` | Das Paket für den Mac (MacBinary II) |
| `tools/macdbg-setup` | Host-Setup: prüft Voraussetzungen, baut den Agent, öffnet die TUI |
| `docs/CONCEPT.md` | Konzept, Architektur, Fahrplan ([English](docs/CONCEPT.en.md)) |
| `docs/PROTOCOL.md` | Agent-Protokoll (FTP + SITE), LaunchAPPL-Protokoll, Bildformat ([English](docs/PROTOCOL.en.md)) |

![TUI](docs/screenshots/tui.png)

![MacDbgAgent unter Mac OS 9.2.2 (QEMU), per `macdbg screenshot` aufgenommen](docs/screenshots/agent-qemu-os922.png)

## Installation

Host (Linux):

```bash
git clone https://github.com/bertibertig/macppc-debug-interface
cd macppc-debug-interface
pip install -e .          # stellt den Befehl `macdbg` bereit (optional)
tools/macdbg-setup        # Prüfung, Agent-Build, dann die TUI
```

Nur editierbar installieren (`pip install -e .` bzw.
`pipx install -e .`): macdbg braucht die Agent-Quellen und `tools/` des
Checkouts, um den Agent auf den Macs aktuell zu halten. Eine Kopie
(`pipx install .`) überspringt das Agent-Update mit einem Hinweis
(oder `MACDBG_REPO` auf den Checkout setzen).
Ohne Installation geht alles auch als `python3 -m macdbg …` im Repo-Ordner.
**TUI öffnen:** `macdbg tui` (bzw. `python3 -m macdbg tui`).

`tools/macdbg-setup` prüft Python, Retro68, ssh, baut den Agent bei Bedarf
und öffnet die TUI:
Ziel anlegen (`n`) oder die bestehende `classic-mac-hardware`-Konfiguration
importieren (`m`), pingen (`p`/`w`), Self-Test (`t`), Agent ausrollen (`d`),
Host-FTP-Server (`f`).

Mac (OS 8.6 – 9.2.2):

Auf dem Mac muss **kein** FTP-Server installiert werden: MacDbgAgent ist
selbst der FTP-Server (Port 2121) und ersetzt mit seinem LaunchAPPL-Listener
(Port 1984) auch LaunchAPPLServer. RumpusFTP/LaunchAPPLServer werden nur
noch für den allerersten Transport gebraucht (oder gar nicht, per Diskette/CD).

1. `dist/MacDbgAgent-0.4.0.bin` auf den Mac bringen — eine der Varianten:
   - per laufendem LaunchAPPLServer: `macdbg agent_deploy --method launchappl`
     (startet den Agent direkt; LaunchAPPL bleibt belegt, solange er läuft),
   - per RumpusFTP/anderem FTP: `macdbg agent_deploy --method ftp`, dann auf
     dem Mac mit StuffIt Expander dekodieren,
   - Diskette/CD/Fetch: die `.bin` übertragen und mit StuffIt Expander öffnen.
2. `MacDbgAgent` starten und in den Ordner „Startobjekte“ im Systemordner
   legen (englisch „Startup Items“), damit er mit dem Mac startet.
   Updates ersetzen ihn dort an Ort und Stelle.
   Beim ersten Start legt er `MacDbgAgent Prefs` an (Port 2121, Passiv-Ports
   2122–2129, optional Passwort).
   Ab 0.3.8 hält der Agent den Mac wach, solange er läuft (kein Ruhezustand
   durch das Kontrollfeld „Energie sparen“); der Bildschirm darf weiter
   ausgehen. Abschalten: `macdbg site --command "PREF keep_awake 0"`.
   Ab 0.4.1 hält er auch die **Sherlock-Indizierung** ab, solange er läuft
   (Mac OS 9 indiziert ab Werk täglich um 0:00 Uhr, das dauert Stunden und
   bremst Tests): Er beendet den Zeitplaner und bricht eine laufende
   Indizierung ab. Der angefangene Index bleibt als Teilindex, an Sherlocks
   Einstellungen ändert sich nichts; beendest du den Agent, gilt der Zeitplan
   wieder. Von Hand: `macdbg indexing --action status|stop|off|on` (`stop` =
   jetzt abbrechen, `on` = Indizierung erlauben, `off` = Standard).
   Abgebrochen wird nur, wenn Finder, Agent oder die Indizierung selbst
   vorn ist, nie hinter einem Spiel; mit gesetztem Häkchen „I am using this
   Mac“ bleibt eine laufende Indizierung unangetastet.
3. Danach hält `macdbg` den Agent selbst aktuell (siehe „Projekte und Updates“).
4. Für den LaunchAPPL-Listener LaunchAPPLServer beenden bzw. aus den
   Startobjekten nehmen (beide wollen Port 1984).

**Startet der Agent nach dem Hochfahren nicht von selbst?** Typischer
Grund: Der Finder bindet Server-Volumes (AFP) ein, bevor er die
Startobjekte öffnet, und wartet auf ein Passwort oder auf die Bestätigung
des Schlüsselbunds („Das Programm ‚Finder' benötigt Zugriff …“). Das gilt
auch, wenn das Passwort im Schlüsselbund liegt: Mac OS 9 fragt pro
Programm nach, und der Haken „ohne Warnmeldung erlauben“ hält nur bis zum
Neustart. Es gilt ebenso für Server-Aliase direkt in „Startobjekte“. Diese
Volumes liegen als Aliase (Typ `srvr`) in `Systemordner/Server`; aus dem
Systemordner herausschieben, am besten auf den Schreibtisch (`Desktop
Folder` des Startvolumes). Dann bootet der Mac ohne Rückfrage, und ein
Doppelklick auf den Alias bindet das Volume bei Bedarf ein.

### Mac OS X 10.4 einrichten (mit Classic)

Unter OS X arbeitet macdbg über drei Wege: **ssh** (Shell, Crash-Logs,
Neustart, Startvolume), **VNC** (Screenshots, Maus, Tastatur auf dem ganzen
Bildschirm) und **MacDbgAgent in Classic** (Dateien, Prozesse, Programme
starten, Debug-Bibliothek für Classic-Programme). Einmalig am Mac und am
Linux-Rechner:

1. **Feste IP:** Im Router eine feste Adresse für die MAC-Adresse des Macs
   eintragen (Systemeinstellungen → Netzwerk → Ethernet zeigt sie). Dann
   hat er unter OS 9 und OS X dieselbe IP.
2. **ssh:** Systemeinstellungen → Freigaben → „Entfernte Anmeldung“ an.
   Am Linux-Rechner einen RSA-Schlüssel anlegen (Tigers OpenSSH kennt kein
   ed25519) und übertragen:
   ```bash
   ssh-keygen -t rsa -b 2048 -f ~/.ssh/id_rsa_ibook
   ssh-copy-id -i ~/.ssh/id_rsa_ibook.pub -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedAlgorithms=+ssh-rsa brk@192.168.0.3
   ```
   macdbg schaltet die alten Algorithmen selbst ein (`"legacy": true`,
   Standard) und hält pro Mac eine Verbindung 10 Minuten offen (der
   Schlüsseltausch dauert auf einem G3 rund 9 s).
3. **VNC:** Freigaben → „Apple Remote Desktop“ an → Zugriffsrechte →
   „VNC-Benutzer dürfen den Bildschirm mit Kennwort steuern“, Kennwort
   setzen. (`screencapture` aus einer ssh-Sitzung erreicht unter 10.4 den
   Bildschirm nicht, deshalb VNC.)
4. **sudo ohne Passwort** für Neustart, Startvolume und Systemordner.
   Vom Linux-Rechner aus öffnen:
   ```bash
   ssh -t brk@192.168.0.3 sudo visudo
   ```
   In vim `G` (ans Ende), `o` (neue Zeile), eintippen, `Esc`, `:wq`. Die
   Zeile muss die **letzte** sein, sonst gewinnt `%admin ALL=(ALL) ALL`:
   ```
   brk ALL=(ALL) NOPASSWD: /sbin/shutdown, /usr/sbin/nvram, /usr/sbin/bless
   ```
5. **Unbeaufsichtigt hochfahren:** Systemeinstellungen → Benutzer →
   Anmeldeoptionen → „Automatisch anmelden als“; Systemeinstellungen →
   Classic → „Classic beim Anmelden starten“; Datum & Uhrzeit →
   „automatisch einstellen“ (eine leere PRAM-Batterie stellt die Uhr
   sonst auf 1970).
6. **Agent in Classic:** MacDbgAgent in die Startobjekte des OS-9-
   Systemordners legen, den Classic benutzt (unter OS 9 per
   `agent_deploy`, unter OS X z. B. per Finder). Classic startet ihn beim
   Anmelden mit.
7. **Energie sparen:** am Netzteil „Ruhezustand: nie“ und unter Optionen
   „Bei Ethernet-Netzwerkzugriff aufwachen“ (`pmset -g` zeigt `sleep 0`
   und `womp 1`).
8. **Ziel anlegen** in `~/.config/macdbg/targets.json`, Passwörter als
   `${VAR}`:
   ```json
   "iBookG3-osx": {"os": "10.4.6", "host": "192.168.0.3", "classic": true,
     "machine": "ibook-g3", "boot": {"volume": "OSX", "partition": 9},
     "ssh": {"user": "brk", "identity": "~/.ssh/id_rsa_ibook"},
     "agent": {"port": 2121, "password": ""},
     "vnc": {"port": 5900, "password": "${IBOOK_VNC_PASSWORD}"},
     "wol": {"mac": "00:03:93:d6:5f:ec", "broadcast": "192.168.0.255"}}
   ```
9. **Prüfen:**
   ```bash
   macdbg status --target iBookG3-osx        # ssh und Agent (Auto-Update in Classic)
   macdbg sysinfo --target iBookG3-osx       # machine=Classic
   macdbg screenshot --target iBookG3-osx    # über VNC: der ganze Bildschirm
   macdbg shell --target iBookG3-osx --command "sw_vers"
   ```

Im Betrieb:

- `screenshot`, `click`, `key`, `type_text` nehmen bei einem `vnc`-Eintrag
  VNC (ganzer Bildschirm samt Classic-Fenstern); `--via agent` nimmt den
  Agenten (nur die Classic-Welt). Apple Remote Desktop liest Alt als
  Befehls- und Meta als Wahltaste; macdbg übersetzt `--mods cmd`/`option`.
- `restart` startet bei `"classic": true` OS X über ssh neu;
  `site --command "SHUTDOWN YES"` beendet nur Classic, Classic startet man
  über ssh mit `open "/System/Library/CoreServices/Classic Startup.app"`.
- Ruhezustand: unter 10.4 nicht über die Kommandozeile (`shutdown` hat
  kein `-s`), aber per VNC (Apple-Menü → Ruhezustand); `wake` weckt per
  Magic Packet.

### Macs mit mehreren Systemen

Ein Mac mit mehreren Systemen (OS 9 + OS X, aber auch 8.6 + 9.2.2) bekommt
**ein Ziel pro System**. Alle tragen denselben Namen in `machine`; `boot`
sagt, wie das System gebootet wird:

| Feld | Bedeutung |
|---|---|
| `machine` | gleicher Name für alle Ziele desselben Macs |
| `boot.partition` | Partitionsnummer des Volumes (OS X `diskutil list`: `disk0s9` → 9; unter OS 9 zeigt `startup_disk` die eigene, `…@0:10,\\:tbxi` → 10) |
| `boot.volume` | Name des Volumes |
| `boot.folder` | nur wenn mehrere Systeme auf **einem** Volume liegen: Pfad des Systemordners auf dem Volume; er wird vor dem Neustart gesegnet (wie System Picker) |

```json
"iBookG3":     {"machine": "ibook-g3", "os": "9.2.2", "host": "192.168.0.3",
                "agent": {"port": 2121}, "boot": {"volume": "OS922", "partition": 10}},
"iBookG3-osx": {"machine": "ibook-g3", "os": "10.4.6", "host": "192.168.0.3", "classic": true,
                "ssh": {...}, "agent": {...}, "boot": {"volume": "OSX", "partition": 9}},
"g3-os86":     {"machine": "g3", "os": "8.6", "host": "192.168.0.70", "agent": {"port": 2121},
                "boot": {"volume": "HD", "partition": 9, "folder": "System 8.6"}},
"g3-os922":    {"machine": "g3", "os": "9.2.2", "host": "192.168.0.70", "agent": {"port": 2121},
                "boot": {"volume": "HD", "partition": 9, "folder": "Systemordner"}}
```

```bash
macdbg systems --target iBookG3          # Systeme dieses Macs und welches gerade läuft
macdbg boot_system --target iBookG3      # dieses System booten: umschalten, neu starten, warten
macdbg startup_disk --target iBookG3-osx # nur das Startvolume zeigen
macdbg startup_disk --target iBookG3-osx --volume OS922 --restart true
```

So geht macdbg mit dem Umschalten um:

- **Welches System läuft?** Antwortet der Agent, entscheidet `SITE INFO`:
  `machine=Classic` → das Ziel mit `"classic": true`, sonst das native
  OS-9-Ziel, dessen `os` zur gemeldeten Version passt (so werden 8.6 und
  9.2.2 unterschieden). Antwortet nur ssh, läuft OS X.
- **Umschalten** geht immer vom laufenden System aus: unter OS 9 über den
  Agenten (`SITE BOOTDEV` schreibt das Open-Firmware-`boot-device` über die
  Name Registry ins NVRAM, `SITE BLESS` segnet einen Systemordner), unter
  OS X und Classic über ssh (`sudo nvram boot-device=…`,
  `sudo bless -folder9 … -use9`).
- `boot_system` setzt Startvolume und ggf. Systemordner, startet neu und
  wartet, bis das gewünschte Ziel antwortet (Standard 300 s). Läuft das
  Ziel schon, passiert nichts. Antwortet gar nichts (Ruhezustand, aus),
  bricht es mit einem Hinweis ab; dann erst `wake`.
- Die Ziele eines Macs teilen sich Host und Agent-Port; Befehle an ein
  Ziel, dessen System gerade nicht läuft, landen beim laufenden. Vorher
  `systems` oder `boot_system` aufrufen.

Geht etwas schief: beim Einschalten die Wahltaste halten (Startvolume
auswählen) oder Befehl-Wahl-P-R (NVRAM zurücksetzen).

## Ziele

`~/.config/macdbg/targets.json` (Beispiel: `examples/targets.example.json`).
Passwörter als `${VAR}` aus der Umgebung. Die Maschinen aus
`~/.config/classic-mac-hardware/machines.json` werden darunter gemischt
(`targets_import` legt nur die Hülle an, Passwörter werden nicht kopiert).

### Wer benutzt den Mac? (Häkchen und Reservierungen)

**Dein Häkchen.** In der TUI steht vor jedem Mac ein Kästchen: Leertaste
(oder `h`) = „Ich benutze diesen Mac“. Solange es gesetzt ist, kommt keine
Claude-Session, kein Skript und kein Job auf den Mac; was gerade läuft,
bricht beim nächsten Befehl ab (ein schon gestartetes Programm läuft auf dem
Mac weiter). Es hat Vorrang vor allem anderen, gilt für alle Ziele desselben
Macs (gleiches `machine` oder gleiche Adresse) und bleibt, bis du es
wegnimmst. Nur du kannst es ändern: am Mac selbst, in der TUI oder in einem
Terminal, nicht über MCP. Du selbst kommst weiterhin auf den Mac.

**Am Mac (Agent ab 0.4.0).** Unter dem Protokoll im Agent-Fenster:

![Agent-Fenster mit Häkchen und Reservierungen](docs/screenshots/agent-in-use.png)

- „I am using this Mac“ ist dasselbe Häkchen wie in der TUI (auch im Menü
  „File“, Befehl-U). Der Agent setzt es selbst durch: Übertragungen brechen
  sofort ab, LaunchAPPL wird abgewiesen. Es übersteht Neustart und Update.
- Darunter steht, welcher Port und welche Session den Mac reserviert hat, wie
  lange noch (bei Jobs: wie lange schon) und wofür.
- „Cancel“ nimmt die Reservierungen weg (zweiter Klick auf „Really?“ innerhalb
  von 5 s). Die betroffene Session wird gestoppt und kommt erst nach einem
  neuen `mac_claim` wieder auf den Mac; sie wird angewiesen, dich vorher zu
  fragen. Andere Sessions dürfen sofort. TUI `y` tut dasselbe.

Beide Seiten gleichen sich bei jeder Verbindung ab, die offene TUI alle 5 s
(bei einem reservierten Mac alle 15 s, damit Messungen wenig gestört werden).
Was du in der TUI änderst, steht sofort am Mac, wenn er erreichbar ist, sonst
beim nächsten Kontakt. Das Häkchen am Mac hält auch andere FTP-Programme ab.
Der Agent zeigt nur die Reservierungen eines Linux-Rechners.

```bash
macdbg in_use on --target powermacG4 --note "teste selbst"
macdbg in_use off --target powermacG4
macdbg in_use free --target powermacG4   # Reservierungen aller Sessions wegnehmen (TUI: y)
```

**Reservierungen.** Darunter können Sessions einen Mac für sich belegen:
`mac_claim` (Minuten, Notiz; `scope=session` nur diese Session,
`scope=project` alle Sessions des Ports; `wait` wartet, bis er frei ist),
`mac_release` gibt ihn zurück, `mac_access` zeigt, wer ihn hat. Jobs und
Autotests reservieren ihren Mac von selbst, solange sie laufen. Andere
bekommen eine klare Absage. Der Stand liegt in `access.json` neben
`targets.json`.

**Kein Leerlauf, keine Deadlocks.** Sessions reservieren erst direkt vor dem
Test und geben den Mac zurück, sobald sie fertig sind, auf etwas warten,
blockiert sind oder dich etwas fragen. Falls eine das vergisst, sorgt macdbg
selbst dafür:

| Regel | Wirkung |
|---|---|
| Kurz | Eine Reservierung gilt 30 min, höchstens 60 (mehr wird gekürzt) |
| Leerlauf | 10 min ohne Zugriff auf den Mac: sie endet von selbst. Laufende Jobs zählen als Zugriff |
| Warteschlange | Wer mit `wait` wartet, kommt der Reihe nach dran; niemand drängelt sich vor, auch nicht, wer gerade freigegeben hat |
| Bescheid | Solange jemand wartet, steht das unter jeder Antwort an den Besitzer, und er kann nicht verlängern |
| Dran bleiben | Wer dran ist, muss den freien Mac binnen 2 min nehmen, sonst kommt der Nächste |
| Kein Kreis | Wer wartet, darf keinen anderen Mac reserviert haben; so warten nie zwei Sessions aufeinander |

Endet eine Reservierung von selbst, erfährt es ihre Session bei der nächsten
Antwort. Den Platz in der Schlange behält man 10 min nach dem letzten
Lebenszeichen; `mac_release` gibt auch ihn auf. Lange wartet eine Session am
besten im Hintergrund und arbeitet solange ohne Mac weiter:

```bash
macdbg mac_claim --target powermacG4 --note "Autotest" --wait 3600   # endet, sobald sie dran ist
```

`mac_access` und die TUI zeigen auch die Wartenden. Ist ein Häkchen
gespeichert, fragt `mac_access` erst den Mac, ob es noch gilt. Antwortet er
nicht, bleibt der Mac gesperrt, und es steht dabei, wie alt die Angabe ist.

## Projekte und Updates

Ports werden als Projekte eingetragen (Ziel, Ordner und App-Name auf dem
Mac, Repo, Build, Logs) — Claude wählt selbst, woran gearbeitet wird:

```bash
macdbg project_add --name s4 --target powerbook-g3 --mac-dir "/Macintosh HD/Spiele/S4" \
    --app S4PPC --repo ~/Coding/Siedler4-PPC --build retro68/build-german-debug/S4PPC.bin \
    --logs S4PPC-Debug.log S4AUTOTEST.log
macdbg projects                      # Liste + aktuelles Projekt
macdbg project_select --name s4      # merkt die Wahl, Agent legt LaunchAPPL-Uploads nach mac_dir/app
macdbg project_run                   # im Repo: Build hochladen, starten, aufs Ende warten, Logs holen
macdbg project_status
LaunchAPPL -e tcp --tcp-address <Mac> S4PPC.bin   # unveränderter Retro68-Client landet im S4-Ordner
```

Ohne `--project` gilt das Projekt, dessen Repo das Arbeitsverzeichnis
enthält, sonst die letzte Auswahl. Kein Kopieren von LaunchAPPLServer in
Spielordner mehr. In der TUI: `l` Liste, `g` wählen, `a` anlegen/ändern,
`r` starten, `b` Playtest-Kopie, `u` Framework-Update. Projekt und Ziel
werden dabei aus einer Liste gewählt (Pfeiltasten, Tippen springt zum
Namen, Enter, Esc bricht ab; bei `a` legt „+ new“ ein neues Projekt an).

Updates: Die Build-ID des Agents ist ein Hash seiner Quellen. Weicht der
Agent auf einem Mac ab, ersetzt ihn der erste Zugriff einer Session auf
diesen Mac automatisch (`SITE UPDATE`, ein paar Sekunden), egal mit welchem
Befehl; `status`, `project_select` und `project_run` prüfen jedes Mal. Läuft
dort gerade ein Job, wartet das Update bis zum nächsten Zugriff danach. Ein Agent, der neuer ist als der
Checkout, wird nicht auf einen älteren Stand zurückgesetzt. Abschalten:
`macdbg auto_update --state off` (alle Macs) oder mit `--target <id>` (nur
dieser Mac), wieder an mit `--state on`; ohne `--state` zeigt es den Stand.
`MACDBG_AUTO_UPDATE=0` schaltet es für eine Shell ab. `macdbg framework_update`
holt neue Commits (`git pull --ff-only`), testet, baut den Agent neu, rollt
ihn aus und startet den MCP-Server auf dem neuen Code neu.
`framework_version` zeigt den Stand.

Auch die MCP-Server laufender Sessions halten sich selbst aktuell: Alle 30 s
sehen sie nach, ob im Checkout neuer Code committet ist (nicht committete
Arbeit zählt nicht), und starten sich dann neu, sobald kein Aufruf, kein Job
und kein eigener FTP-Server läuft und jedes Job-Ergebnis abgeholt ist (höchstens 30 min nach dessen Ende). Unter der nächsten Antwort
steht für die Session, was neu ist und welche Anweisungen jetzt gelten.
`auto_update --state off` schaltet auch das ab.

## Debuggen und Testen (ab 0.3)

**Client-Bibliothek** (`client/macdbg.c` + `macdbg.h`, statisch gelinkt):
Die App schreibt über den Debug-Bereich des Agents — ohne Netzwerkcode.
Ohne Agent ist jeder Aufruf ein billiges No-op, Release-Builds können sie
behalten.

```c
MDB_Init("S4PPC");                  // einmal beim Start
MDB_Log("loaded %s", map);          // Live-Log, überlebt Abstürze
MDB_Checkpoint("mission-loaded");   // darauf warten Testszenarien
MDB_VAR(gold, MDB_T_I32);           // macdbg dbg_get / dbg_set
MDB_SetCommandHandler(OnCommand);   // macdbg dbg_cmd "goto 3"
MDB_ASSERT(units >= 0);
MDB_Poll();                         // je Frame: Befehle, Speicher, Profiler
```

CMake: `add_subdirectory(<repo>/client macdbg)` und `target_link_libraries(App macdbg)`;
für den Profiler die App (nicht die Bibliothek) mit
`-finstrument-functions -finstrument-functions-exclude-file-list=macdbg` bauen.

```bash
macdbg dbg_state                     # running / exited / crashed (Absturz erkannt)
macdbg dbg_log --follow 30           # Live-Log; dbg_checkpoints, wait_checkpoint, wait_log
macdbg dbg_cmd --text "fib 18"       # Befehl an die App; dbg_vars / dbg_get / dbg_set
macdbg mem_history                   # Speicherverlauf von App-Heap und Partition, Leck-Warnung
macdbg profile_start; macdbg profile_report   # Funktionszeiten mit XCOFF-Symbolen + profile.folded (Flamegraph)
macdbg rec_start; macdbg rec_stop --name intro  # echte Eingaben am Mac aufnehmen (100 Hz) …
macdbg replay --file .macdbg/recordings/intro.json   # … und abspielen
macdbg screen_compare --reference ref/menu.png --region 0 0 640 480
macdbg state_save --name level3; macdbg state_restore --name level3   # Spielstände (Projektfeld state)
macdbg project_test                  # alle Szenarien in <repo>/macdbg-scenarios/*.json
macdbg project_matrix                # dasselbe auf mehreren Macs parallel (Projektfeld matrix)
macdbg project_autotest --script tests/autotest/smoke.txt   # In-App-Autotest der Ports (siehe unten)
macdbg video_start / video_stop      # Bildschirm und Ton aufnehmen (siehe unten)
macdbg power --action cycle --confirm YES   # Steckdose (shelly/tasmota) oder Befehl
macdbg wake                          # Wake-on-LAN aus dem Ruhezustand (Zielfeld wol)
```

**Wake-on-LAN:** `wake` schickt ein Magic Packet an die MAC-Adresse aus
dem Zielfeld `wol` und wartet, bis Agent oder ssh antworten (alle 20 s ein
neues Paket). Das weckt nur aus dem **Ruhezustand**; ausgeschaltete
PowerPC-Macs reagieren meist nicht. Unter OS X muss „Bei
Ethernet-Netzwerkzugriff aufwachen“ an sein (`pmset -g` zeigt `womp 1`).
Ein Magic Packet ist ein Broadcast und kommt über keinen Router. Steht der
Host nicht im LAN der Macs, schickt es ein Relay im LAN, zum Beispiel ein
Container auf dem unraid-Server (`tools/wol-relay`, nur Python-Standardbibliothek):

```bash
docker build -t macdbg-wol-relay tools/wol-relay
docker run -d --name macdbg-wol-relay --network host --restart unless-stopped \
  -e WOL_ALLOW=00:03:93:d6:5f:ec macdbg-wol-relay
```

`--network host` ist nötig, sonst bleibt der Broadcast in Dockers Bridge.
Im Ziel dann `"wol": {"mac": "…", "relay": "http://unraid:9009"}`; statt
des Relays geht auch ein Befehl, z. B.
`"command": "ssh root@unraid ether-wake -i br0 {mac}"`.

**Szenario** (`macdbg scenario_new --name smoke` legt ein Gerüst an):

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

Referenzbilder liegen in `macdbg-scenarios/ref/` (beim ersten Lauf angelegt,
`--update-refs` erneuert sie). Friert der Mac ein (Agent antwortet nicht
mehr), wird das erkannt und mit `auto_power_cycle` (Projekt) bzw.
`power.auto` (Ziel) der Strom aus- und eingeschaltet; der Lauf wartet, bis
der Agent wieder da ist. `"video": "doc"` oder `"bench"` nimmt den Lauf auf (`true` nur mit Capture-Karte).

**In-App-Autotest der Ports (seit 0.3.2):** Die Ports (JA2, Mana, S4,
Thief, RA2 PPC) haben einen eigenen Skript-Runner (`options.cfg`:
`autotest=<Datei>`, Ergebnis `result=pass|fail` im `*AUTOTEST.log`,
`<name>.bmp` je `shot`). `macdbg project_autotest --script X` lädt Skript
und `options.cfg` (mit `--overrides KEY=VALUE`) in `mac_dir`, löscht alte
Logs und Screenshots, lädt den Build hoch, startet ihn über den Agent,
wartet aufs Ende (schreibt die App `result=` und bleibt offen, wird sie nach
30 s beendet), holt Logs, Autotest-Log und Screenshots (als PNG) und stellt
die normale `options.cfg` wieder her. `ok` nur bei `result=pass`; Ergebnis
im Run-Record. Projektfelder dafür: `autotest_log`, `options`, `outputs`
(Profile, Traces), `sync` (Port-Datendateien, die bei anderer Größe
hochgeladen werden). Die Ports rufen es über `tools/machw.py autotest` auf
und ersetzen damit den alten Weg über das classic-mac-hardware-MCP mit
RumpusFTP und LaunchAPPLServer.

**Playtest-Kopie (ab 0.3.3):** `macdbg project_playtest` baut den Port
(Projektfeld `build_cmd`, sonst `cmake --build` des Build-Ordners) und
kopiert App und Spieledaten in einen eigenen Ordner pro Port auf dem Mac —
getrennt von `mac_dir`, in dem Autotests und `project_run` Logs und
`options.cfg` umschreiben. Ordner (erster Treffer): Projektfeld
`playtest_dirs[Ziel]`; auf dem eigenen Ziel des Projekts Feld
`playtest_dir`; `<playtest_root des Ziels>/<Projektname>`; auf dem eigenen
Ziel `/<Volume von mac_dir>/Playtest/<Projektname>`; sonst
`/<root des Ziels>/<Projektname>`. **Playtest-Ordner pro Mac:** beim
Anlegen eines Ziels mit Agent fragt die TUI den Agent nach dem
Startvolume (das erste in `SITE INFO`) und bietet
`/<Startvolume>/Playtests` an (Unterordner änderbar, leer = oberste Ebene,
Esc = keiner); gespeichert als Zielfeld `playtest_root`. Ohne TUI:
`macdbg target_playtest_root --target <id>` (oder `--folder` für einen
eigenen Pfad). Auf einen anderen Mac: `--target <id>` (die TUI fragt nach
dem Ziel, vorbelegt mit dem markierten Rechner, und nach dem Ordner dort;
eine Abweichung wird per Projekt in `playtest_dirs` gemerkt, ebenso
`--folder`). Spieledaten: das
Build-Bundle (Feld `data` relativ zum Build-Ordner, sonst `<app> Bundle`
neben dem Build) über dem Original-Spieleordner (Feld `game_dir`, steht nur
lokal in `targets.json`, nie im Repo). Kopiert wird nur, was die Liste des
Ports nennt: `macdbg-playtest.txt` im Port-Repo (oder Feld
`playtest_files`), ein Muster pro Zeile, `Ordner/` = ganzer Ordner, `!`
schließt aus, Groß-/Kleinschreibung egal. Vor dem Start prüft macdbg, ob
jede Zeile der Liste mindestens eine Datei findet (`macdbg playtest_check`).
Ist kein `game_dir` eingetragen, fragt die TUI bzw. die CLI im Terminal
danach (oder `--game-dir PFAD`); fehlen Daten, startet die Kopie nur nach
Rückfrage bzw. mit `--force true`. Braucht ein Port später weitere Daten,
gehören sie sofort in seine Liste. Dateien
mit gleicher Größe werden übersprungen (abgebrochene Kopien laufen weiter),
Namen über 31 Zeichen bekommen den HFS-Kurznamen der Ports, Dateien in
`playtest_keep` (Einstellungen, Spielstände) werden nie überschrieben,
sobald sie auf dem Mac liegen. `Playtest-Build.txt` im Ordner nennt Commit
und Datum. Optionen: `--build false` (nur kopieren), `--data false` (nur
die App), `--launch true` (danach starten), `--dry-run true`. Läuft als
Hintergrund-Job; in der TUI Taste `b`.

Ab 0.3.5: **Schon kopierte Daten** erkennt macdbg an `Playtest-Data.txt`
im Playtest-Ordner (Fingerabdruck von Pfad, Größe und Datum der gewählten
Daten, nach jeder vollständigen Kopie geschrieben). Passt er noch, kopiert
der Job nur die App; TUI und CLI fragen vorher („nur die App
aktualisieren?“ bzw. bei geänderten Daten „Änderungen mitkopieren?“).
`--full true` vergleicht trotzdem jede Datei (etwa wenn auf dem Mac Daten
gelöscht wurden), `playtest_check --mac true` zeigt den Stand. **Freier
Platz:** Vor dem Kopieren vergleicht der Job, was zu kopieren ist (neue
Dateien ganz, ersetzte um ihren Zuwachs, plus App; Zuschlag 5 % + 2 MB),
mit dem freien Platz des Volumes laut `SITE INFO` und bricht ab, bevor
etwas kopiert wird; `--force true` kopiert trotzdem. Volumes über 2 GB
meldet Mac OS 9 über diese Abfrage höchstens mit 2 GB, dort gibt es nur
einen Hinweis. **Fortschritt:** jede Datei als `[x/y]` mit MB von MB im
Log, `job_status` liefert `progress` (Dateien und Bytes fertig/gesamt,
aktuelle Datei, nach jedem 32-KB-Block), TUI und CLI zeigen einen
Fortschrittsbalken. **Alias auf dem Schreibtisch:** `--desktop-alias true`
legt nach dem Kopieren einen Finder-Alias der App auf den Schreibtisch des
Macs (Name: Projektname oder `--alias-name`; ein Alias gleichen Namens
wird ersetzt). Einzeln: `macdbg alias --path <Datei/Ordner> [--alias Name]`.
Der Alias trägt das Symbol des Programms als eigenes Symbol, so stimmt es
sofort, auch bevor der Finder das frisch kopierte Programm kennt.

```bash
macdbg project_playtest --project s4 --launch true
macdbg project_playtest --project ra2 --target powermacG4 --desktop-alias true \
    --alias-name "Alarmstufe Rot 2 PPC"
macdbg project_edit --name s4 --game-dir ~/Coding/Siedler4-PPC/game_files \
    --playtest-keep Config/GameSettings.cfg
macdbg playtest_check --project s4      # Daten laut Liste vollständig?
macdbg target_playtest_root --target iMacG3          # /<Startvolume>/Playtests
macdbg project_playtest --project s4 --target iMacG3
```

**Autostart:** `macdbg project_autostart` lässt den Agent die Projekt-App
beim Hochfahren starten (nach `--delay` s, mit Absturzerkennung);
`--enabled false` schaltet es ab, `--now` startet sofort zum Ausprobieren.
Agent-Neustarts und -Updates starten die App nicht erneut. Der Zustand
steht in `project_status`.

**Uhr (ab 0.3.1):** Das Kontrollfeld „Datum & Uhrzeit“ nimmt aktuelle
Jahreszahlen nicht an, die Uhr selbst läuft aber bis 06.02.2040.
`macdbg clock` zeigt Mac- und Host-Zeit, `macdbg clock --set true` stellt die
Mac-Uhr auf die Host-Ortszeit (oder `--value "YYYY-MM-DD HH:MM:SS"`).
QEMU übernimmt bei jedem Start die Host-Uhr, echte Macs behalten die Zeit.

**LaunchAPPLServer:** Der Agent-Listener ersetzt ihn. Läuft er trotzdem und
belegt Port 1984: `macdbg site --command "PREF launchappl_takeover 1"`
lässt den Agent ihn beenden.

### Bildschirm und Ton aufnehmen

```bash
macdbg video_start --mode doc        # Doku/Playtest: bis 30 Bilder/s mit Ton
macdbg video_start --mode bench      # Benchmark: 2 Bilder/s, höchstens 0,5 % der Zeit
macdbg video_stop                    # MP4 in <Projekt>/.macdbg/video/, mit Messwerten daneben (.json)
macdbg project_run --record doc      # ganzen Lauf aufnehmen; auch project_autotest --record bench,
                                     # project_playtest --launch true --record true (endet mit video_stop)
macdbg video_list
macdbg video_import --use chat                                        # höchstens 10 MB + Übersichtsbild
macdbg video_import --use milestone --milestone M7 --title "Erster Kampf" --start 12 --end 40
macdbg video_import --use chat --source ~/handy.mp4                   # auch fremde Videos
```

| | `doc` | `bench` |
|---|---|---|
| Wofür | Doku, Playtest, Fehler zeigen | sehen, was während einer Messung lief |
| Bilder/s (höchstens) | 30 | 2 |
| Ton | ja | nein |
| Zeit fürs Bildholen (höchstens) | 30 % | 0,5 % |
| Netzwerk während der Aufnahme | ja | nein, alles bleibt bis `video_stop` im RAM (bis 16 MB) |

Nach jedem Bild pausiert der Rekorder, bis sein Zeitanteil wieder unter der
Grenze liegt: Auf einem langsamen Mac sinkt die Bildrate, nicht das Spiel
unter die Grenze. `load_percent` im Ergebnis ist der gemessene Anteil fürs
Bildholen; das Senden im Modus `doc` kommt dazu. Zahlen für eine Messreihe
trotzdem ohne Aufnahme oder mit Capture-Karte nehmen: Auch im Modus `bench`
verzögert das einzelne Bild den Frame, in dem es entsteht (`worst_ms`).

**Gemessen auf dem iMac G3 400 MHz** (2027-01-01, Bildschirm 800×600 in Millionen Farben,
`tests/macapp` mit `show`; fps des Spiels, in Klammern aufgenommene Bilder/s):

| Spielbild | ohne | `bench` | `doc` |
|---|---|---|---|
| 640×480, ein Balken bewegt sich | 39,7–40,0 | 39,7 (1,4) | 34,4 (29,4) |
| 640×480, jedes Pixel ändert sich | 40,5 | 40,3 (1,0) | 24,5 (16,2) |
| 320×240, jedes Pixel ändert sich | 166,5 | 165,7 (1,6) | 98,8 (25,2) |
| 640×480, ohne `MDB_Frame` | 39,8 | 39,5 (0,1) | 33,1 (1,6) |

Im Modus `doc` begrenzt bei viel Bewegung das Senden (rund 2,5 MB/s), nicht das Bildholen (3–7 ms);
einzelne Bilder dauern dann bis 145 ms. Ohne `MDB_Frame` kostet ein Bild rund 100 ms, in Scheiben verteilt.

**Woher die Bilder kommen** (`--source auto|capture|agent`):

1. **Capture-Karte am Host** (Zielfeld `video`, wird bevorzugt): kostet den Mac nichts,
   für Benchmarks die beste Wahl. Ton über das Feld `audio`:
   `"video": {"input": ["-f","v4l2","-i","/dev/video0"], "audio": ["-f","pulse","-i","<Quelle>"]}`.
2. **Der Port selbst** (Client-Bibliothek): gibt sein fertiges Bild aus dem RAM und seinen Ton ab.
   Nur so sind per Software flüssige Aufnahmen mit Ton möglich.
   ```c
   MDB_Frame(buffer, rowBytes, 640, 480, 16);   // direkt nach dem Anzeigen
   MDB_Audio(pcm, frames, 22050, 2, 16);        // was an den Sound Manager ging, auch im Callback
   ```
   Ohne laufende Aufnahme kostet beides einen Vergleich.
3. **Der Agent liest den Bildschirm**: geht mit jedem Spiel ohne Änderung, aber ohne Ton und
   langsam, denn Lesen aus dem Grafikspeicher ist auf diesen Macs teuer, und der Agent kommt nur dran,
   wenn das Spiel `WaitNextEvent` aufruft. Ton geht hier über ein Kabel vom Kopfhörerausgang
   zum Host (Zielfeld `audio` wie oben, direkt am Ziel).

Bilder über 400 Pixel Breite werden halbiert (`--scale 1`: volle Auflösung, 4× so viele Daten).
Gesendet werden nur geänderte 16-Pixel-Blöcke. Friert der Mac ein, bleibt im Modus `doc`
alles bis dahin erhalten. Setzt der Benutzer das Häkchen „I am using this Mac“, endet die Aufnahme einer Session;
eine, die er selbst im Terminal gestartet hat, läuft weiter.

**Import:** `--use chat` legt neben das MP4 ein Übersichtsbild mit 12 Bildern, das Claude direkt
sieht (Videos kann Claude nicht abspielen). `--use milestone` schreibt nach
`<Repo>/docs/media/<Meilenstein>/`, trägt das Video in `docs/media/README.md` ein
und liefert die Markdown-Zeile für die Meilenstein-Doku; committet wird nichts.

## CLI

```bash
macdbg status --target pbg3
macdbg put --local build/S4PPC.bin --remote "/Macintosh HD/S4/"      # .bin -> beide Forks + Typ/Creator
macdbg app_launch --path "/Macintosh HD/S4/S4PPC"
macdbg tail --path "/Macintosh HD/S4/S4PPC-Debug.log" --offset 0
macdbg screenshot --local shot.png
macdbg click --x 512 --y 384 --count 2
macdbg key --code 13 --char w --mods cmd
macdbg app_quit --who S4PPC
macdbg launchappl_run --binary build/App.bin                          # Retro68-kompatibel, ohne Timeout-Sperre
macdbg run_mark --result pass --notes "Intro + Menü ok"
macdbg commit --message "Fix palette fade" --add-all                  # mit Tested-on-Trailer
macdbg ftpd_serve --root ./share --port 2100                          # eigener Host-FTP-Server
```

`macdbg --help` listet alle Befehle, `macdbg <befehl> --help` ihre
Parameter (ohne Installation: `python3 -m macdbg` im Repo oder
`PYTHONPATH=/pfad/zum/repo`).

## MCP (Claude Code)

```bash
claude mcp add --scope user macdbg --env PYTHONPATH=/pfad/zum/macppc-debug-interface -- python3 -m macdbg mcp
```

Im Repo-Ordner selbst reicht die mitgelieferte `.mcp.json`. Jeder
CLI-Befehl ist ein Tool (gleiche Parameter). Nach einem Update von macdbg
startet sich der MCP-Server selbst neu (siehe „Projekte und Updates“). Lange Läufe
(`launchappl_run`, `wait_exit`, `shell --background`) liefern eine Job-ID →
`job_wait`. `screenshot` gibt das PNG auch direkt als Bild zurück.

## Agent bauen

```bash
tools/build-agent.sh      # agent/build/MacDbgAgent.bin
tools/package.sh          # dist/MacDbgAgent-<version>.bin
tools/emu-os9.sh start    # Mac OS 9.2.2 in QEMU mit Agent (Ports 12121, 2122-2129, 11984); stop / cycle
# zweiter Emulator daneben: EMU_ADDR=127.0.0.2 EMU_WORK_DIR=<eigener Ordner>
```

## Tests

```bash
python3 -m unittest discover tests
```

Aufnahme (2027-01-01, Branch `feature/screen-recording`, QEMU und iMac G3,
Messwerte oben): Test-App in QEMU mit 640×480: 29,8 Bilder/s mit Ton (440 Hz exakt) im Modus `doc`,
2,0 im Modus `bench` (0,2 % der Zeit); alle Pixel bewegt 28 Bilder/s;
Wechsel der Bildgröße, 32 Bit, voller Speicher, Absturz der App und
Stromausfall während der Aufnahme (nur QEMU). Nicht geprüft: die anderen
Macs, echte Spiele, Capture-Karte mit echtem Gerät (nur ffmpeg-Testbild),
Ton über Kabel, Ende der Aufnahme durch das Häkchen, 8-Bit-Bildschirme.

Stand 0.4.1 (2026-12-31, noch nicht veröffentlicht): 108 Host-Unit-Tests,
davon einer rot (`test_result_of_a_job_is_not_lost`, schon vorher; einzeln
grün, in der Gesamtsuite stören ihn Jobs anderer Tests).
**Neu: Sherlock-Indizierung aus, solange der Agent läuft.** In QEMU (Mac OS
9.2.2): Zeitplaner beim Hochfahren beendet, laufende Indizierung von selbst
und mit `stop` abgebrochen (meist 5 – 10 s, einmal 43 s), auch hinter dem
Finder; über Mitternacht startet nichts (mit `on` startet sie um 0:01 Uhr);
nach dem Beenden des Agents läuft der Zeitplaner wieder. iMac G3: Ablauf an
einer echten Indizierung von Hand ermittelt, danach Update 0.4.0 → 0.4.1 und
gestarteter Zeitplaner beendet. Nicht getestet: Mac OS 8.6 – 9.1, Classic,
Häkchen während einer Indizierung, Spiel im Vordergrund.

Stand 0.4.0 (2026-12-30): 89 Host-Unit-Tests grün.
**Neu: Häkchen und Reservierungen im Agent-Fenster**, abgeglichen mit der TUI.
In QEMU (Mac OS 9.2.2) geprüft: Häkchen am Mac und in der TUI in beide
Richtungen, Abbrechen während eines Uploads, LaunchAPPL abgewiesen, Häkchen
nach Stromausfall und Agent-Update noch gesetzt. Power Mac G4: Update
0.3.9 → 0.4.0, Reservierung angezeigt; dort nicht geklickt. iMac G3: Update
0.3.9 → 0.4.0, Häkchen und Abbrechen am Mac per ferngesteuertem Klick,
Häkchen von macdbg aus.

Stand 0.3.9 (2026-12-29, nicht einzeln veröffentlicht): 63 Host-Unit-Tests grün.
**Behoben: Der Mac antwortet auf Ping, der Agent aber nicht mehr.** Kam eine
zweite Verbindung an, während der Agent eine erste annahm, blieb die erste
für immer in der Warteschlange; nach vier solchen Fällen kam niemand mehr
durch. In QEMU mit 0.3.8 nachgestellt (346 abgebrochene Verbindungen), mit
0.3.9 zweimal bestanden (357 und 362), dazu Datei hin und zurück, Netzkabel
ab und an, Stromausfall. Der Agent prüft außerdem alle 5 s, ob sein
Anschluss noch offen ist und die Adresse stimmt, und öffnet ihn sonst neu
(ein echter Adresswechsel ist nicht getestet). `status` und der Autotest
sagen unter `reach`, wie ein Mac fehlt: `refused` (Agent läuft nicht),
`deaf` (Ping geht, niemand nimmt an), `gone` (gar nichts). Nach einem
Ausfall: `macdbg agent_log --old true`. Steht der ganze Mac still, hilft
das alles nicht. Power Mac G4: Update 0.3.8 → 0.3.9, danach 6 Testläufe
eines Ports.

Stand nach 0.3.8 (2026-12-08): 60 Host-Unit-Tests grün. iBook G3 unter
OS X 10.4.6: Agent als Startobjekt in Classic (6 Classic-Starts von Hand,
dazu Classic beim Anmelden nach OS-X-Neustart), Auto-Update in Classic,
Dateien, `ps`, SimpleText starten, Text tippen, Klick auf „Nicht sichern“,
Screenshot, Classic beenden; ssh mit geteilter Verbindung (9 s für den
ersten Befehl, danach 0,08 s), `shell`, `osx_crashlogs`, `restart` über
ssh; VNC: Screenshot (1 s), TextEdit tippen, Befehl-Q, Klick; Ruhezustand
über VNC, `wake` (wach nach 6,5 s, laut `system.log` aus dem Ruhezustand);
`startup_disk` in beide Richtungen: OS 9 → OS X (erster Versuch ohne
NVRAM-Flag bootete wieder OS 9), OS X → OS 9 über `sudo nvram` und wieder
zurück, danach jeweils Classic mit Agent beim Anmelden; `systems` erkennt
das laufende System, `boot_system` OS X → OS 9 (63 s bis zur Antwort) und
OS 9 → OS X (42 s).
Unter OS 9: `SITE BLESS` liest den Systemordner und segnet denselben neu
(zwei Systeme auf einem Volume nicht getestet, `bless -folder9` unter OS X
nicht getestet). `SITE SLEEP` legt das iBook schlafen (über den Finder;
`_Sleep` direkt kehrte sofort zurück), aber es wacht unter OS 9 nach
Sekunden bis einer Minute von selbst wieder auf, auch ohne Magic Packet.
Wake-on-LAN unter OS 9 ist damit nicht prüfbar; das Netzwerk lief nach
jedem Aufwachen weiter.

Stand 0.3.8 (2026-12-07): 53 Host-Unit-Tests grün. Auf Power Mac G4 und
iBook G3: Autostart aus „Startobjekte“ nach Neustart, G4 60 min
ohne Ruhezustand (`keep_awake`), auf dem iBook Auto-Update bei `status` (0.3.7 → 0.3.8)
und der Schalter `auto_update` aus/an.

Stand 0.3.7 (2026-12-07): 50 Host-Unit-Tests grün. Auf echter Hardware
geprüft: Power Mac G4 Sawtooth und iBook G3 700 MHz (750FX) mit
`status`, `sysinfo`, Dateiliste, Download und Agent-Update 0.3.1 → 0.3.7,
auf dem iBook mit eingelegter (gesperrter) CD.

Stand 0.3.6 (2026-12-02): 50 Host-Unit-Tests grün. In QEMU geprüft:
Playtest-Kopie eines Projekts auf ein anderes Ziel als sein eigenes,
Startvolume vom Agent erkannt (`/<Startvolume>/Playtests`), zweiter Lauf
nur die App, `--folder` pro Ziel gemerkt, Start aus dem Ordner; Agent-
Prüfung läuft mit editierbarer Installation wieder. TUI: Projekt- und
Zielliste im Pseudo-Terminal. Noch nicht auf echter Hardware.

Stand 0.3.5 (2026-12-02): 44 Host-Unit-Tests grün. In QEMU geprüft:
Fortschritt `[x/y]` und `progress`, Platzprüfung gegen `SITE INFO`,
zweiter Lauf kopiert dank `Playtest-Data.txt` nur die App, `full`
vergleicht alles, geänderte Daten werden einzeln nachkopiert. TUI:
Aktionsliste passt jetzt immer (DETAILS kürzt sich, Zielliste scrollt).

Stand 0.3.4 (2026-12-01): 41 Host-Unit-Tests grün. Datenlisten der fünf
Ports gegen die echten Daten geprüft (alle vollständig), Probelauf von
`project_playtest` für JA2 in QEMU (540 Dateien, 930 MiB statt 962),
Rückfragen der CLI im Terminal getestet.

Stand 0.3.3 (2026-11-30): 38 Host-Unit-Tests grün. `project_playtest` in QEMU
geprüft (Test-App als Stand-in für einen Port): CMake-Build, Datenordner mit
Unterordner und HFS-Kurznamen, App als MacBinary, `Playtest-Build.txt`,
Start aus dem Playtest-Ordner (Log dort geschrieben), zweiter Lauf
überspringt unveränderte Daten; TUI-Taste `b`. Noch nicht auf echter
Hardware.

Stand 0.3.2 (2026-11-28): 32 Host-Unit-Tests grün. `project_autotest` in QEMU
geprüft (mit der Test-App als Stand-in für einen Port): pass, fail, App
bleibt nach `result=` offen (Beenden über den Debug-Kanal), Upload der
`sync`-Dateien, Screenshots als PNG, `options.cfg` wiederhergestellt; dazu
`tools/machw.py autotest` von S4 PPC. Behoben: Beenden einer laufenden App
versucht jetzt zuerst den Debug-Kanal (ein Quit-Apple-Event blockierte Apps
ohne Handler). Noch nicht auf echter Hardware.

Stand 0.3.1 (2026-11-28): 30 Host-Unit-Tests grün. `SITE TIME`/`clock` in
QEMU geprüft (bis 2040-02-06 06:28:15, Dateidaten danach korrekt). **Erste
echte Hardware:** PowerBook G3 Lombard, Mac OS 9.2.2 (deutsch): Agent-Update
0.3.0 → 0.3.1, Verzeichnisse, MacBinary-Up-/Download beider Forks,
Umbenennen/Verschieben, Löschen, GETINFO, PS, INFO, SHOT, Uhr auf 2026
gestellt (bleibt über Neustart), Neustart per `SITE RESTART` mit Agent in
„Startobjekte“ (nach ~80 s wieder erreichbar). Auf echter Hardware noch
nicht geprüft: `project_run`, Debug-Bibliothek, Aufnahme/Abspielen,
Profiler, Szenarien.

Stand 0.3 (2026-11-27): 29 Host-Unit-Tests grün. In QEMU geprüft:
Client-Bibliothek (Log, Checkpoints, Variablen, Befehle, Speicher),
Profiler mit Symbolnamen und Zeiten, Absturzerkennung, Szenario mit
Klick/Tasten/Variablen/Bildvergleich, Aufnahme echter Eingaben (QEMU-
Monitor `sendkey`/`mouse_button`) und exaktes Abspielen inkl. Shift,
Spielstand sichern/wiederherstellen (mit Resource-Fork), Matrix mit
erreichbarem und unerreichbarem Ziel, Video (ffmpeg), Einfrieren →
Erkennung → Power-Cycle (`tools/emu-os9.sh stop/start`) → Agent zurück,
Autostart an/aus über Neustarts, nur ein Agent bei doppeltem Startobjekt.
Nicht geprüft: Übernahme eines laufenden LaunchAPPLServers (nicht im
Image), Smart-Plugs, echte Hardware.

Stand 0.2 (2026-11-27): 20 Host-Unit-Tests grün. In QEMU geprüft:
automatisches Agent-Update 0.1 → 0.2, `project_run` (Upload in den
Projektordner, Ende erkannt, Logs im Run-Record), unveränderter Retro68-
`LaunchAPPL -e tcp` gegen den Agent-Listener (App im Projektordner, `out`
zurück, vorzeitiger Abbruch ohne Port-Sperre), `framework_update` mit
Neubau und Ausrollen. `tests/macapp/` ist eine kleine Test-App dafür.

Stand 0.1 (2026-11-27): Host-Unit-Tests (MacBinary, Host-ftpd, LaunchAPPL
gegen Fake-Server, PNG, MCP) grün. Agent in QEMU (Mac OS 9.2.2, G3) geprüft:
FTP-Transfers (1 MB binär identisch), MacBinary-Upload/Download (Forks + Typ
identisch), SETTYPE/GETINFO, ALIAS, Umbenennen/Verschieben, PS, LAUNCH, QUITAPP,
SHOT (1024×768), Maus/Klick/Doppelklick, Cmd-Tasten, SITE UPDATE,
LaunchAPPLServer per nativem Client (Retro68-AutomatedTests `Log`, `File`).
**Noch nicht auf echter Hardware** und nicht unter 8.6 / OS X getestet.

## Sicherheit

Agent, LaunchAPPLServer und Host-ftpd sind für ein vertrauenswürdiges LAN
gedacht: Der Agent gibt ohne Passwort vollen Dateisystemzugriff und startet
Programme. Passwort in `MacDbgAgent Prefs` (Systemordner/Preferences) setzen, Ports nicht ins Internet
lassen.
