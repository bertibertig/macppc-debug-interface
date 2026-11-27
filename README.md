# macppc-debug-interface

Testen, debuggen, fernsteuern, committen und Dateien übertragen für Ports auf
PowerPC-Macs: **Mac OS 8.6 – 9.2.2** und **Mac OS X bis 10.4.11** — per CLI
oder als **MCP-Server** für Claude Code.

| Teil | Was |
|---|---|
| `macdbg/` | Host-Werkzeug (Python ≥ 3.10, keine Abhängigkeiten): CLI, MCP-Server, TUI, natives Retro68-LaunchAPPL-Protokoll, FTP-Client, eigener Host-FTP-Server, ssh für OS X, Run-Records + Commits |
| `agent/` | **MacDbgAgent** (C, Retro68, PowerPC, Open Transport): eigener FTP-Server für Classic Mac OS mit `SITE`-Erweiterungen für Prozesse, Screenshots, Maus/Tastatur, Systeminfo, Selbst-Update |
| `dist/MacDbgAgent-0.1.0.bin` | Das Paket für den Mac (MacBinary II) |
| `tools/macdbg-setup` | Host-Setup: prüft Voraussetzungen, baut den Agent, öffnet die TUI |
| `docs/CONCEPT.md` | Konzept, Architektur, Fahrplan |
| `docs/PROTOCOL.md` | Agent-Protokoll (FTP + SITE), LaunchAPPL-Protokoll, Bildformat |

![TUI](docs/screenshots/tui.png)

![MacDbgAgent unter Mac OS 9.2.2 (QEMU), per `macdbg screenshot` aufgenommen](docs/screenshots/agent-qemu-os922.png)

## Schnellstart

Host (Linux):

```bash
tools/macdbg-setup
```

Prüft Python, Retro68, ssh, baut den Agent bei Bedarf und öffnet die TUI:
Ziel anlegen (`n`) oder die bestehende `classic-mac-hardware`-Konfiguration
importieren (`m`), pingen (`p`/`w`), Self-Test (`t`), Agent ausrollen (`d`),
Host-FTP-Server (`f`).

Mac (OS 8.6 – 9.2.2):

1. `dist/MacDbgAgent-0.1.0.bin` auf den Mac bringen — eine der Varianten:
   - per laufendem LaunchAPPLServer: `macdbg agent_deploy --method launchappl`
     (startet den Agent direkt; LaunchAPPL bleibt belegt, solange er läuft),
   - per RumpusFTP/anderem FTP: `macdbg agent_deploy --method ftp`, dann auf
     dem Mac mit StuffIt Expander dekodieren,
   - Diskette/CD/Fetch: die `.bin` übertragen und mit StuffIt Expander öffnen.
2. `MacDbgAgent` starten (am besten einen Alias in „Startobjekte“ legen).
   Beim ersten Start legt er `MacDbgAgent Prefs` an (Port 2121, Passiv-Ports
   2122–2129, optional Passwort).
3. Danach aktualisiert sich der Agent selbst: `macdbg agent_deploy --method agent`.

OS X 10.x: „Entfernte Anmeldung“ (sshd) einschalten, `ssh`-Eintrag im Ziel
anlegen (`"legacy": true` für die alten Algorithmen von 10.2–10.4).

## Ziele

`~/.config/macdbg/targets.json` (Beispiel: `examples/targets.example.json`).
Passwörter als `${VAR}` aus der Umgebung. Fehlt die Datei, wird
`~/.config/classic-mac-hardware/machines.json` gelesen.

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

`macdbg --help` listet alle Befehle (`python3 -m macdbg`, ohne Installation:
`PYTHONPATH=/pfad/zum/repo`). Installation: `pip install -e .`.

## MCP (Claude Code)

```bash
claude mcp add --scope user macdbg --env PYTHONPATH=/home/brk/Coding/macppc-debug-interface -- python3 -m macdbg mcp
```

Jeder CLI-Befehl ist ein Tool (gleiche Parameter). Lange Läufe
(`launchappl_run`, `wait_exit`, `shell --background`) liefern eine Job-ID →
`job_wait`. `screenshot` gibt das PNG auch direkt als Bild zurück.

## Agent bauen

```bash
tools/build-agent.sh      # agent/build/MacDbgAgent.bin
tools/package.sh          # dist/MacDbgAgent-<version>.bin
tools/emu-os9.sh run      # Mac OS 9.2.2 in QEMU mit Agent (Ports 12121, 2122-2129, 11984)
```

## Tests

```bash
python3 -m unittest discover tests
```

Stand 0.1 (2026-11-27): Host-Unit-Tests (MacBinary, Host-ftpd, LaunchAPPL
gegen Fake-Server, PNG, MCP) grün. Agent in QEMU (Mac OS 9.2.2, G3) geprüft:
FTP-Transfers (1 MB binär identisch), MacBinary-Upload/Download (Forks + Typ
identisch), SETTYPE/GETINFO, Umbenennen/Verschieben, PS, LAUNCH, QUITAPP,
SHOT (1024×768), Maus/Klick/Doppelklick, Cmd-Tasten, SITE UPDATE,
LaunchAPPLServer per nativem Client (Retro68-AutomatedTests `Log`, `File`).
**Noch nicht auf echter Hardware** und nicht unter 8.6 / OS X getestet.

## Sicherheit

Agent, LaunchAPPLServer und Host-ftpd sind für ein vertrauenswürdiges LAN
gedacht: Der Agent gibt ohne Passwort vollen Dateisystemzugriff und startet
Programme. Passwort in `MacDbgAgent Prefs` setzen, Ports nicht ins Internet
lassen.
