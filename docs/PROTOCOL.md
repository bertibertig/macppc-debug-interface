# Protokolle

## MacDbgAgent (TCP 2121)

Standard-FTP (RFC 959) mit Passiv-Modus. Begrüßung:
`220 MacDbgAgent <version> ready` — daran erkennt `macdbg` den Agent.

### Pfade

- `/` listet die gemounteten Volumes als Ordner.
- `/Volume/Ordner/Datei` entspricht dem HFS-Pfad `Volume:Ordner:Datei`.
- Namen sind Mac-Roman-Bytes (der Host kodiert/dekodiert), max. 31 Zeichen,
  kein `:`; HFS-Gesamtpfad max. 255 Bytes.

### Standardbefehle

`USER PASS QUIT NOOP SYST FEAT PWD CWD CDUP TYPE MODE STRU OPTS ALLO PASV
EPSV REST LIST NLST MLSD RETR STOR APPE SIZE MDTM DELE MKD RMD RNFR RNTO
ABOR STAT HELP SITE`. Kein aktiver Modus (`PORT` → 502).

- `LIST`: Unix-Format; bei Dateien stehen **Typ und Creator** in den
  Owner/Group-Spalten (`-rw-r--r-- 1 APPL MDbA 12345 Nov 27  2026 Name`).
- `MLSD`: `type=file;size=<data>;x.rsrc=<rsrc>;x.type=TYPE;x.creator=CREA;modify=YYYYMMDDHHMMSS; Name`.
- Passiv-Ports kommen aus `pasv_low`…`pasv_high` (rotierend).
- Neue Dateien im DATA-Modus: `TEXT/ttxt` bei Text-Endungen, sonst `????/????`.
- `STOR` auf vorhandene Datei im DATA-Modus ersetzt nur den Data-Fork
  (Resource-Fork und Finder-Info bleiben).

### SITE-Befehle

| Befehl | Antwort |
|---|---|
| `SITE FORK DATA\|RSRC\|MACB` | Fork für RETR/STOR/SIZE dieser Sitzung. `MACB`: RETR liefert MacBinary II, STOR dekodiert MacBinary I/II/III (CRC geprüft) in beide Forks + Typ/Creator/Flags/Daten |
| `SITE GETINFO pfad` | `kind= type= creator= flags= data= rsrc= locked= created= modified=` |
| `SITE SETTYPE pfad TYPE CREA` | `200 OK` |
| `SITE PS` | je Prozess: `psn type creator size_kb free_kb active_s launched_s front(*) name` |
| `SITE LAUNCH pfad` | `200 PSN hi.lo` (`LaunchApplication`, blockiert nicht) |
| `SITE QUITAPP psn\|name` | Apple Event `aevt/quit` |
| `SITE FRONT psn\|name` | `SetFrontProcess` |
| `SITE SHOT [pfad]` | `200 WxHxD /pfad` — Hauptbildschirm als MDSH-Datei (Standard: `MacDbgShot` im Agent-Ordner) |
| `SITE MOUSE x y` | Zeiger bewegen (Cursor Device Manager, sonst Low-Memory) |
| `SITE CLICK x y [ticks] [n]` | n Klicks, Taste je `ticks`/60 s gedrückt; Loslassen im Time-Manager-Task |
| `SITE KEY code [char] [mods]` | keyDown+keyUp-Event (mods: cmd 256, shift 512, option 2048, control 4096) |
| `SITE KEYDOWN code` / `KEYUP code` | Taste halten/lösen (Event + `KeyMap`) |
| `SITE TYPE text` | Text tippen (US-Keycodes, 1 Zeichen alle 2 Ticks) |
| `SITE INFO` | `system= machine= cpu= clock_mhz= ram_mb= opentransport= screen= volume=…` |
| `SITE FLUSH` | alle Volumes flushen |
| `SITE QUIET s` | Agent wacht `s` Sekunden lang nur alle 2 s auf |
| `SITE RESTART YES` / `SHUTDOWN YES` | flusht Volumes, dann Neustart/Ausschalten |
| `SITE UPDATE pfad` | ersetzt den Agent durch die App unter `pfad` und startet sie (alte Kopie: `MacDbgAgent.old`) |
| `SITE PROJECT` | aktuelles Projekt: `name= dir= app= launchappl_port=… <status>` |
| `SITE PROJECT dir<TAB>app<TAB>name` | Projekt wählen (in `MacDbgAgent Prefs` gespeichert); `dir` = Agent-Pfad, `-` = Agent-Ordner |
| `SITE VERSION` | `MacDbgAgent <version> build <id> PPC OpenTransport` (`id` = Hash der Agent-Quellen) |
| `SITE LOG` / `BEEP` / `EXIT` / `HELP` | |

Mehrzeilige Antworten: `200-TITEL`, Zeilen mit führendem Leerzeichen, `200 End`.

### MDSH-Bildformat (SITE SHOT)

Big Endian: `'MDSH'`, u16 Version (1), u16 Breite, u16 Höhe, u16 Bits/Pixel,
u32 Bytes/Zeile, u16 Farbanzahl n, n × (u16 R, G, B), dann die Zeilen wie im
Framebuffer (16 bpp: xRRRRRGGGGGBBBBB, 32 bpp: xRGB). `macdbg/image.py`
wandelt in PNG.

## Retro68 LaunchAPPL (TCP 1984)

Siehe `Retro68/LaunchAPPL/Common/ServerProtocol.h` und
`Client/StreamBasedLauncher.cc`; nachgebaut in `macdbg/launchappl.py`:

```
Client: u8 cmd (1 launch, 2 upgradeLauncher) | type[4] | creator[4]
        | u32 dataLen | u32 rsrcLen | data | rsrc          (Big Endian)
Server: u32 result | wenn 0: u32 outLen | Inhalt der Datei "out"
```

### Listener im MacDbgAgent (ab 0.2)

Der Agent spricht dasselbe Protokoll auf `launchappl_port` (Prefs, Standard
1984, `0` = aus). Unterschiede zu LaunchAPPLServer:

- Die App wird in den Ordner des gewählten Projekts (`SITE PROJECT`) unter
  dessen App-Namen geschrieben (ohne Projekt: Agent-Ordner, `Retro68App`);
  `out` liegt daneben.
- Alles nicht blockierend: Trennt der Client vorzeitig, läuft die App weiter
  und der Port nimmt sofort die nächste Verbindung an. Während eine App
  läuft, werden weitere Verbindungen abgewiesen.
- `upgradeLauncher` (Befehl 2) mit Creator `MDbA` ersetzt den Agent selbst
  (wie `SITE UPDATE`); andere Creator werden abgelehnt.
- Ist der Port belegt (LaunchAPPLServer läuft), versucht der Agent es alle
  10 s erneut.

### LaunchAPPLServer

Der Server schreibt seine Antwort blockierend (`OpenTptStream::write`).
Trennt der Client vor dem App-Ende, hängt LaunchAPPLServer bis zum
TCP-Timeout (in den Ports beobachtet: 8–12 min Port zu). `macdbg` hält die
Verbindung deshalb bis zum Ende offen und führt Läufe als Hintergrund-Job.
