Deutsch | [English](PROTOCOL.en.md)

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
| `SITE ALIAS ziel[<TAB>alias]` | `alias=/pfad` und `target= type= creator= icon=custom\|finder` — Finder-Alias (`NewAlias`, Flag `kIsAlias`; Programm → `adrp`/Creator des Programms, Ordner `fdrp`, Volume `disk`). `alias`: Name auf dem Schreibtisch (Standard: Name des Ziels), sonst Pfad (vorhandener Ordner: darin unter dem Namen des Ziels). Ein Alias gleichen Namens wird ersetzt, eine andere Datei nicht. Das Symbol des Ziels (eigenes Symbol, sonst aus `BNDL`/`FREF`) kommt als eigenes Symbol in den Alias, weil der Finder ein per FTP kopiertes Programm noch nicht in der Desktop-Datenbank hat |
| `SITE PS` | je Prozess: `psn type creator size_kb free_kb active_s launched_s front(*) name` |
| `SITE LAUNCH pfad` | `200 PSN hi.lo` (`LaunchApplication`, blockiert nicht) |
| `SITE QUITAPP psn\|name` | Apple Event `aevt/quit` |
| `SITE FRONT psn\|name` | `SetFrontProcess` |
| `SITE SHOT [pfad]` | `200 WxHxD /pfad` — Hauptbildschirm als MDSH-Datei (Standard: `MacDbgShot` im Preferences-Ordner) |
| `SITE MOUSE x y` | Zeiger bewegen (Cursor Device Manager, sonst Low-Memory) |
| `SITE CLICK x y [ticks] [n]` | n Klicks, Taste je `ticks`/60 s gedrückt; wartet ≤ 4 Ticks, bis das System die Zeigerposition übernommen hat; Loslassen im Time-Manager-Task |
| `SITE BUTTON DOWN\|UP` | Maustaste halten/lösen (Ziehen: `MOUSE` dazwischen) |
| `SITE KEY code [char] [mods]` | keyDown+keyUp-Event (mods: cmd 256, shift 512, option 2048, control 4096); `char` 0 = aus dem Tastaturlayout (`KeyTranslate`) |
| `SITE KEYDOWN code [char] [mods]` / `KEYUP …` | Taste halten/lösen; Modifier (Codes 54–63) ändern nur die `KeyMap`, andere Tasten posten zusätzlich ein Event |
| `SITE TYPE text` | Text tippen (US-Keycodes, 1 Zeichen alle 2 Ticks) |
| `SITE INFO` | `system= machine= cpu= clock_mhz= ram_mb= opentransport= screen= volume=…` |
| `SITE FLUSH` | alle Volumes flushen |
| `SITE QUIET s` | Agent wacht `s` Sekunden lang nur alle 2 s auf |
| `SITE INDEXING [STOP\|OFF\|ON]` | (ab 0.4.1) `indexing=off\|on scheduler=running\|stopped\|none indexer=running\|stopping\|none` — Sherlock-Indizierung. `OFF` (Standard, Einstellung `stop_indexing 1`): Zeitplaner (`fbcb`) und Indizierung (`fbca`) werden beendet, solange der Agent läuft; `ON`: erlaubt, der Zeitplaner startet wieder; `STOP`: eine laufende jetzt abbrechen (versucht es bis zu 3 min), unabhängig von Einstellung und Häkchen. Antwortet sofort, das Beenden folgt |
| `SITE RESTART YES` / `SHUTDOWN YES` | flusht Volumes, dann Neustart/Ausschalten |
| `SITE UPDATE pfad` | ersetzt den Agent durch die App unter `pfad` und startet sie (alte Kopie: `MacDbgAgent.old`) |
| `SITE PROJECT` | aktuelles Projekt: `name= dir= app= launchappl_port=… <status>` |
| `SITE PROJECT dir<TAB>app<TAB>name` | Projekt wählen (in `MacDbgAgent Prefs` gespeichert); `dir` = Agent-Pfad, `-` = Agent-Ordner |
| `SITE PREF key wert` | eine Einstellung ändern und speichern: `pasv_low pasv_high password idle_sleep launchappl_port launchappl_takeover autostart autostart_delay autostart_path keep_awake stop_indexing` (`keep_awake 1`, Standard: Mac bleibt wach, solange der Agent läuft; der Bildschirm darf schlafen) |
| `SITE AUTOSTART [ON [pfad]\|OFF\|NOW]` | `autostart=on\|off delay=s path=…` — App beim Hochfahren starten (Standard: Projekt-App), `NOW` startet sie sofort |
| `SITE BOOTDEV [SET device]` | Open-Firmware-`boot-device` (Startvolume) lesen/setzen, z. B. `mac-io/ata-4@1f000/@0:9,\\:tbxi`; schreibt ins NVRAM (Name Registry, `kRegPropertyValueIsSavedToNVRAM`); in Classic `550` |
| `SITE BLESS [/Vol/Ordner]` | `/Vol/Ordner dirID=N` — gesegneten Systemordner zeigen (ohne Pfad: den des Startvolumes) oder setzen (Finder-Info 0 und 3 des Volumes; Ordner muss eine Datei `System` vom Typ `zsys` enthalten); für mehrere Systeme auf einem Volume; in Classic `550` |
| `SITE SLEEP YES` | Mac in den Ruhezustand (Apple Event `fndr/slep` an den Finder, wie Spezial → Ruhezustand); in Classic `550` |
| `SITE TIME [SET YYYY-MM-DD HH:MM:SS]` | `YYYY-MM-DD HH:MM:SS secs=N` — Uhr lesen/stellen (Ortszeit, 1904–2040, `SetDateTime`; umgeht die Jahresgrenze des Kontrollfelds) |
| `SITE DBG …` | Debug-Bereich, siehe unten |
| `SITE REC START\|STOP\|DUMP [ab]` | Eingaben aufnehmen, siehe unten |
| `SITE VIDEO …` | Bildschirm und Ton aufnehmen, siehe unten |
| `SITE VERSION` | `MacDbgAgent <version> build <id> PPC OpenTransport` (`id` = Hash der Agent-Quellen) |
| `SITE ACCESS` | (ab 0.4.0) wer den Mac benutzt: `id=` (diese Agent-Einstellungen), `user=` 0/1 (Häkchen), `rev=` (gezeigte Liste), `cancelled=` je am Mac abgebrochener Reservierung. Geht auch bei gesetztem Häkchen; steht nicht im Protokoll |
| `SITE ACCESS USER` | diese Verbindung ist die des Benutzers: das Häkchen gilt für sie nicht |
| `SITE ACCESS TICK alt neu` | Häkchen setzen, nur wenn es noch `alt` ist (sonst 550) |
| `SITE ACCESS LIST rev n` | neue Liste mit n Reservierungen (0 = keine) folgt |
| `SITE ACCESS CLAIM last⇥id⇥left⇥since⇥who⇥note` | eine Reservierung, höchstens 6; `left`/`since` in Sekunden, `left=0` = bis der Job endet; `last=1` zeigt die Liste. Alles andere bekommt bei gesetztem Häkchen `450 MACDBG-IN-USE …`, nach „Cancel“ auf bestehenden Verbindungen `450 MACDBG-CANCELLED …` |
| `SITE LOG [OLD]` | das Protokoll seit dem Start; `OLD` (ab 0.3.9): was der Agent vor seinem letzten Start auf die Platte schrieb (`MacDbgAgent Log.old` in „Preferences“: Programmstarts und -enden, Abstürze, Netzänderungen, `still running, no connection for N min`), übersteht einen Absturz |
| `SITE BEEP` / `EXIT` / `HELP` | |

Mehrzeilige Antworten: `200-TITEL`, Zeilen mit führendem Leerzeichen, `200 End`.

### Dateien des Agents (ab 0.3)

`MacDbgAgent Prefs`, `MacDbgProfile` und `MacDbgShot` liegen im
Preferences-Ordner des Systems, nicht mehr neben dem Agent: Der liegt in
Startobjekte, und der Finder öffnet beim Hochfahren jedes Dokument dort
(SimpleText hielt dann die Prefs offen, Änderungen gingen verloren). Der
Agent verschiebt alte Prefs beim Start und löscht die übrigen Dateien.
Prefs werden nach jedem Schreiben geflusht (überstehen hartes Ausschalten).

Es läuft immer nur ein Agent: Ein zweiter (z. B. ein übrig gebliebenes
`MacDbgAgent.old` in Startobjekte) wartet 6 s und beendet sich, wenn der
ältere Prozess dann noch läuft. Bei einem Update beendet sich der alte
Agent vorher selbst. `MacDbgAgent.old` wird 10 s nach dem Start gelöscht.

### Debug-Bereich (`SITE DBG`, ab 0.3)

Der Agent legt beim ersten Start nach dem Hochfahren einen Speicherblock im
System-Heap an und meldet ihn als Gestalt `'MDbg'` (Aufbau:
`client/mdbshared.h`). Apps mit der Client-Bibliothek (`client/macdbg.c`)
schreiben hinein, der Agent liest — ohne Netzwerkcode in der App. Der Block
überlebt App-Abstürze und Agent-Updates.

| Befehl | Antwort |
|---|---|
| `DBG STATE` | `app= psn= state=none\|running\|exited\|crashed attached= log= checkpoints= mem= vars= prof= cmd=a/b ticks= started= ended=` |
| `DBG LOG ab` | `200-LOG from= lost=`, Logzeilen ab Byte-Offset `ab`, Schluss `200 next=<offset>` |
| `DBG CP ab` | Checkpoints `seq tick name` ab Nummer `ab`, Schluss `200 next=` |
| `DBG MEM ab` | Speicherproben `tick app\|agent partition free maxblock` (je 1 s, höchstens 400 je Abruf), Schluss `200 next=` |
| `DBG VARS` / `GET name` / `SET name wert` | registrierte Variablen (`MDB_VAR`) |
| `DBG CMD text` | `200 SEQ N` — Befehl an den `MDB_SetCommandHandler` der App |
| `DBG RESULT N` | `200 PENDING` oder `200-RESULT N <code>`, Antworttext, `200 End` |
| `DBG PROF ON\|OFF\|DUMP` | Profiler; `DUMP` schreibt `MacDbgProfile` und meldet den Pfad |
| `DBG CLEAR` | Log/Checkpoints/Speicher leeren |

Absturzerkennung: `state=running`, aber der Prozess existiert nicht mehr →
`crashed`. Sauberes Ende über `MDB_Shutdown` (auch per `atexit`).

`MacDbgProfile` (Text): Kopfzeile
`# MacDbgProfile app= anchor=<&MDB_Init> dropped= ticks= tb0= us0= tb1= us1=`,
dann `F fn calls incl self` und `E caller callee calls incl`. 64-Bit-Werte
als `hi:lo` hex (`tb`: PowerPC-Timebase, `us`: Microseconds zur Eichung);
`fn` sind Laufzeitadressen von Transition-Vektoren, der Host rechnet sie mit
`anchor` auf die XCOFF-Symbole zurück.

### Eingabe-Recorder (`SITE REC`, ab 0.3)

Ein Time-Manager-Task tastet mit 100 Hz Maus (`0x830`), Taste (`MBState`)
und `KeyMap` ab und liest zusätzlich keyDown-Events aus der Event-Queue
(Tastendrücke kürzer als eine Abtastung). `REC DUMP ab` liefert
`tick type code h v` (type 1 move, 2 down, 3 up, 4 keydown, 5 keyup); der
Host macht daraus ein Skript (`click`, `key`, `keydown`/`keyup` …). Die
Aufnahme sieht nur echte Eingaben, nicht die synthetischen der SITE-Befehle.

### Aufnahme (`SITE VIDEO`, nach 0.4.1)

| Befehl | Wirkung |
|---|---|
| `VIDEO START [mode=doc\|bench] [fps100=N] [budget=N] [step=N] [mem=KB] [audio=0\|1]` | Aufnahme beginnen: Bilder je 100 s, Zeitanteil in Promille, jedes `step`-te Pixel (0 = automatisch), Ringgröße |
| `VIDEO STOP` / `STATE` | beenden / Stand: `on= mode= elapsed_ms= frames= same= dropped= full= cost_us= worst_us= pending= bytes= hook= audio_frames= audio_lost=` |
| `VIDEO STREAM` | nach `PASV`: die Aufnahme als Download, der mit ihr endet (im Modus `bench` erst nach `STOP` abrufen) |
| `VIDEO FREE` | Speicher freigeben |

Der Agent veröffentlicht einen kleinen Block als Gestalt `'MDrc'`
(`client/mdbrec.h`), getrennt vom Debug-Bereich, damit ältere Apps
weiterlaufen. Ring und Vergleichsbild liegen im temporären Speicher, der
Tonring im System-Heap (Schreiben im Sound-Callback). Ruft eine App
`MDB_Frame` auf, überlässt der Agent ihr die Bilder; sonst liest er den
Hauptbildschirm in Scheiben von höchstens 8 ms (`bench`: 2 ms). Eine
`doc`-Aufnahme, die 30 s niemand abholt, und eine `bench`-Aufnahme nach einer
Stunde enden von selbst.

Der Strom besteht aus Datensätzen, Big Endian, Länge immer ein Vielfaches von 32:

| Offset | Feld |
|---|---|
| 0 | `'MDRF'` |
| 4 | Typ: `V` Bild, `A` Ton, `P` Füllung, `E` Ende |
| 5 | 1 = vollständiges Bild |
| 8 | u32 Gesamtlänge, u32 Nutzlänge |
| 16 | u64 Mikrosekunden seit dem Start |
| 24 | `V`: u16 Breite, u16 Höhe, u16 `step`, u16 Kosten in 10 µs; `A`: u32 Rate, u16 Kanäle, u16 Bits; `E`: u32 Bilder, u32 ausgelassen |
| 32 | Nutzdaten |

Bild: je Zeile eine Maske aus u32 (1 Bit je 16-Pixel-Block, höchstes Bit
zuerst), dann die geänderten Blöcke zu 32 Byte (xRRRRRGGGGGBBBBB). Ton: PCM
wie übergeben (16 Bit mit Vorzeichen, 8 Bit ohne). `macdbg/video.py` macht daraus MP4.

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
