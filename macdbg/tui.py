"""`macdbg tui`: set up targets, ping them, run a self-test, deploy the agent,
take screenshots and run the host FTP server, in a terminal UI (curses)."""

from __future__ import annotations

import curses
import json
import os
import posixpath
import re
import threading
import time
import traceback

from . import __version__, access, config, ftpd, ops, update

ACTIONS = [
    ("p", "Ping / status", "status"),
    ("w", "Watch all targets", "watch"),
    ("h", "I use this Mac", "in_use"),
    ("y", "Cancel claims", "free"),
    ("t", "Run self-test", "selftest"),
    ("i", "System info", "sysinfo"),
    ("o", "Processes", "ps"),
    ("s", "Screenshot", "screenshot"),
    ("d", "Deploy / update agent", "deploy"),
    ("l", "List projects", "projects"),
    ("g", "Select project", "pselect"),
    ("a", "Add/edit project", "pedit"),
    ("r", "Run project", "prun"),
    ("b", "Playtest copy", "playtest"),
    ("u", "Update framework", "fupdate"),
    ("n", "New target", "new"),
    ("e", "Edit target", "edit"),
    ("x", "Delete target", "delete"),
    ("m", "Import machines.json", "import"),
    ("f", "Host FTP server on/off", "ftpd"),
    ("c", "SITE command", "site"),
    ("q", "Quit", "quit"),
]


class TUI:
    def __init__(self, screen):
        self.screen = screen
        self.log: list[tuple[str, int]] = []
        self.lock = threading.Lock()
        self.targets: dict[str, dict] = {}
        self.state: dict[str, dict] = {}
        self.access: dict[str, dict] = {}  # access.view per target, read for every picture
        self.selected = 0
        self.closing = False
        self.busy = ""
        self.job = None  # background job whose progress the footer shows
        self.watch = False
        self.reload()
        curses.curs_set(0)
        curses.start_color()
        curses.use_default_colors()
        for index, colour in enumerate((curses.COLOR_GREEN, curses.COLOR_RED, curses.COLOR_YELLOW,
                                        curses.COLOR_CYAN, curses.COLOR_BLUE, curses.COLOR_MAGENTA), 1):
            curses.init_pair(index, colour, -1)
        curses.init_pair(7, curses.COLOR_BLACK, curses.COLOR_CYAN)
        curses.init_pair(8, curses.COLOR_WHITE, curses.COLOR_BLUE)
        self.screen.timeout(250)
        self.say(f"macdbg {__version__} - config: {self.source or config.TARGETS_PATH}", 4)
        if not self.targets:
            self.say("No targets yet: press n (new) or m (import classic-mac-hardware machines.json).", 3)

    # ------------------------------------------------------------------ data
    def reload(self):
        raw, self.source = config.load_raw()
        self.raw = raw
        self.targets = config.all_targets()
        self.names = sorted(self.targets)
        self.selected = min(self.selected, max(0, len(self.names) - 1))

    @property
    def current(self) -> str | None:
        return self.names[self.selected] if self.names else None

    def say(self, text: str, colour: int = 0):
        with self.lock:
            for line in str(text).splitlines() or [""]:
                self.log.append((line, colour))
            del self.log[:-500]

    def run(self, label: str, func, *args):
        if self.busy:
            self.say(f"busy with {self.busy}", 3)
            return

        def worker():
            self.busy = label
            try:
                func(*args)
            except Exception as error:
                self.say(f"{label}: {type(error).__name__}: {error}", 2)
                self.say(traceback.format_exc(limit=2), 2)
            finally:
                self.busy = ""
        threading.Thread(target=worker, daemon=True).start()

    # --------------------------------------------------------------- drawing
    def draw(self):
        s = self.screen
        s.erase()
        height, width = s.getmaxyx()
        if height < 20 or width < 70:
            s.addstr(0, 0, "Terminal too small (need 70x20)")
            s.refresh()
            return
        try:
            self.access = {name: access.view(t) for name, t in self.targets.items()}
        except (OSError, ValueError) as error:
            self.access = {}
            self.say(f"access.json: {error}", 2)
        title = f" macdbg {__version__}  PowerPC Mac test & debug "
        s.addstr(0, 0, title.ljust(width), curses.color_pair(8) | curses.A_BOLD)
        ftp = ftpd.BACKGROUND.status()
        try:
            project = config.project()["id"]
        except config.ConfigError:
            project = "-"
        right = f"project {project}  " + (f"ftpd {ftp['address']} " if ftp.get("running") else "ftpd off ") + \
            ("watch on " if self.watch else "") + (f"[{self.busy}]" if self.busy else "")
        s.addstr(0, max(len(title), width - len(right) - 1), right, curses.color_pair(8))

        left = 38
        s.addstr(2, 1, "TARGETS", curses.A_BOLD)
        action_rows = (len(ACTIONS) + 1) // 2
        # target rows: at most 12 and never so many that ACTIONS loses rows;
        # the list scrolls to keep the selected target visible
        shown = max(1, min(len(self.names), 12, (height - 2) - 4 - 1 - action_rows))
        first = min(max(0, self.selected - shown + 1), max(0, len(self.names) - shown))
        for row, name in enumerate(self.names[first:first + shown]):
            t = self.targets[name]
            st = self.state.get(name, {})
            mark, colour = "?", 3
            if st:
                up = st.get("agent", {}).get("open") or st.get("launchappl", {}).get("open") \
                    or st.get("ftp", {}).get("open") or st.get("ssh", {}).get("open")
                mark, colour = ("●", 1) if up else (("◐", 3) if st.get("ping") else ("○", 2))
            attr = curses.color_pair(7) if first + row == self.selected else 0
            box = "[x]" if self.access.get(name, {}).get("user") else "[ ]"
            label = f" {box} {name[:18]:<18} {('OS ' + t.get('os', ''))[:10]:<10}"
            s.addstr(3 + row, 1, mark, curses.color_pair(colour))
            s.addstr(3 + row, 2, label[:left - 3], attr)
        top = 4 + shown
        # ACTIONS must always fit: DETAILS gets only the rows left above it
        room = (height - 2) - top - 1 - action_rows  # rows for DETAILS incl. header and gap
        if self.current and room >= 2:
            t = self.targets[self.current]
            st = self.state.get(self.current, {})
            s.addstr(top, 1, "DETAILS", curses.A_BOLD)
            lines = [f"host   {t.get('host', '')}"]
            use = self.access.get(self.current, {})
            if use.get("user"):
                lines.append("in use by you: no session gets on")
            lines += use.get("claims", [])
            lines += [f"waits  {who}" for who in use.get("waiting", [])]
            for backend, default in (("agent", 2121), ("launchappl", 1984), ("ftp", 21), ("ssh", 22)):
                if isinstance(t.get(backend), dict):
                    port = t[backend].get("port", default)
                    state = st.get(backend, {})
                    flag = "" if not st else (" open" if state.get("open") else " closed")
                    lines.append(f"{backend:<10} :{port}{flag}")
            if st:
                lines.append(f"ping   {'ok' if st.get('ping') else 'no answer'}")
                if st.get("agent", {}).get("version"):
                    lines.append(st["agent"]["version"][:left - 3])
            gap = 1 if room >= 2 + min(len(lines), 8) else 0
            lines = lines[:min(8, room - 1 - gap)]
            for offset, line in enumerate(lines):
                colour = 1 if line.endswith("open") or line.endswith(" ok") else \
                    2 if line.endswith("closed") or line.endswith("no answer") else 0
                s.addstr(top + 1 + offset, 2, line[:left - 3], curses.color_pair(colour))
            top += 1 + gap + len(lines)
        s.addstr(top, 1, "ACTIONS", curses.A_BOLD)
        for row, (key, label, _) in enumerate(ACTIONS):
            y = top + 1 + row // 2
            x = 2 + (row % 2) * 18
            if y >= height - 2:
                break
            s.addstr(y, x, key, curses.color_pair(6) | curses.A_BOLD)
            s.addstr(y, x + 2, label[:15])

        for y in range(1, height - 1):
            s.addch(y, left, curses.ACS_VLINE)
        s.addstr(2, left + 2, "OUTPUT", curses.A_BOLD)
        with self.lock:
            visible = self.log[-(height - 5):]
        for row, (line, colour) in enumerate(visible):
            s.addstr(3 + row, left + 2, line[:width - left - 3], curses.color_pair(colour))
        footer = " ↑↓ target  space: I use this Mac  keys: action  q quit "
        bar = self.progress_bar(width - len(footer) - 2)
        if bar:
            footer = f" {bar}"
        s.addstr(height - 1, 0, footer.ljust(width - 1)[:width - 1], curses.color_pair(8))
        s.refresh()

    def progress_bar(self, room: int) -> str:
        """'copy 12/340 files  45.1/800.0 MB [#####-----] 6% current-file'
        of the running job, or '' without one."""
        job = self.job
        prog = job and job.finished is None and job.progress
        if not prog or not prog.get("files_total") and not prog.get("current"):
            return ""
        total = prog.get("bytes_total") or 0
        done = min(prog.get("bytes_done") or 0, total)
        share = done / total if total else 1.0
        head = (f"{self.busy or job.kind} {prog.get('files_done', 0)}/{prog.get('files_total', 0)} "
                f"files  {done / 1048576:.1f}/{total / 1048576:.1f} MB ")
        cells = 20
        fill = int(share * cells)
        text = f"{head}[{'#' * fill}{'-' * (cells - fill)}] {int(share * 100)}%"
        current = prog.get("current") or ""
        if current and len(text) + 2 < room:
            text += "  " + current[-(room - len(text) - 2):]
        return text

    # ----------------------------------------------------------------- input
    def prompt(self, question: str, default: str = "") -> str | None:
        s = self.screen
        height, width = s.getmaxyx()
        s.timeout(-1)
        curses.curs_set(1)
        text = default
        try:
            while True:
                s.addstr(height - 1, 0, (f" {question} [{default}]: " if default else f" {question}: ")
                         .ljust(width - 1)[:width - 1], curses.color_pair(7))
                shown = f" {question}" + (f" [{default}]" if default else "") + ": "
                s.addstr(height - 1, len(shown), text[:width - len(shown) - 2], curses.color_pair(7))
                s.refresh()
                key = s.get_wch()
                if key in ("\n", "\r", curses.KEY_ENTER):
                    return text
                if key == "\x1b":
                    return None
                if key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                    text = text[:-1]
                elif isinstance(key, str) and key.isprintable():
                    text += key
        finally:
            curses.curs_set(0)
            s.timeout(250)

    # --------------------------------------------------------------- actions
    def choose(self, title: str, items: list[tuple[str, str]], default: str = "") -> str | None:
        """Pick one of items [(key, label)] from a list in a box: arrow keys
        (and page up/down), Enter takes it, Esc cancels; typing jumps to the first key that
        starts with the typed letters. Returns the key or None."""
        if not items:
            return None
        s = self.screen
        keys = [k for k, _ in items]
        index = keys.index(default) if default in keys else 0
        typed = ""
        s.timeout(-1)
        try:
            while True:
                height, width = s.getmaxyx()
                rows = max(1, min(len(items), height - 6))
                box_w = min(width - 2, max(len(title) + 4, *(len(k) + len(l) + 8 for k, l in items)))
                top, left = max(1, (height - rows - 2) // 2), max(0, (width - box_w) // 2)
                first = min(max(0, index - rows + 1), max(0, len(items) - rows))
                win = curses.newwin(rows + 2, box_w, top, left)
                win.box()
                win.addstr(0, 2, f" {title} "[:box_w - 4], curses.A_BOLD)
                for row, (key, label) in enumerate(items[first:first + rows]):
                    text = f" {key:<12} {label}" if label else f" {key}"
                    attr = curses.color_pair(7) if first + row == index else 0
                    win.addstr(1 + row, 1, text.ljust(box_w - 2)[:box_w - 2], attr)
                hint = " ↑↓ Enter  Esc "
                if box_w > len(hint) + 4:
                    win.addstr(rows + 1, box_w - len(hint) - 2, hint)
                win.refresh()
                key = s.get_wch()
                if key in ("\n", "\r", curses.KEY_ENTER):
                    return keys[index]
                if key == "\x1b":
                    return None
                if key in (curses.KEY_UP,):
                    index, typed = max(0, index - 1), ""
                elif key in (curses.KEY_DOWN,):
                    index, typed = min(len(items) - 1, index + 1), ""
                elif key == curses.KEY_PPAGE:
                    index = max(0, index - rows)
                elif key == curses.KEY_NPAGE:
                    index = min(len(items) - 1, index + rows)
                elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                    typed = typed[:-1]
                elif isinstance(key, str) and key.isprintable():
                    typed += key.lower()
                    match = [i for i, k in enumerate(keys) if k.lower().startswith(typed)]
                    if match:
                        index = match[0]
                    else:
                        typed = key.lower()
                        match = [i for i, k in enumerate(keys) if k.lower().startswith(typed)]
                        index = match[0] if match else index
        finally:
            s.timeout(250)
            s.touchwin()
            self.draw()

    def choose_project(self, title: str, new: bool = False) -> str | None:
        """A registered project from a list (new=True adds '+ new project')."""
        projects = config.all_projects()
        items = [(key, f"{p.get('name') or ''}  [{p.get('target', '')}]")
                 for key, p in sorted(projects.items())]
        if new:
            items.append(("+ new", "register a new project"))
        if not items:
            self.say("no projects yet: a = add", 3)
            return None
        choice = self.choose(title, items, self.current_project())
        if choice == "+ new":
            return self.prompt("new project id (e.g. s4)") or None
        return choice

    def need_target(self) -> str | None:
        if not self.current:
            self.say("no target selected", 2)
        return self.current

    def do_status(self, name=None):
        name = name or self.need_target()
        if not name:
            return
        result = ops.op_status(name)
        self.state[name] = result
        self.say(f"{name}: " + json.dumps({k: v for k, v in result.items() if k not in ('target',)}), 1)

    def watch_loop(self):
        while self.watch:
            for name in list(self.names):
                if self.access.get(name, {}).get("user"):
                    continue  # nothing disturbs the user there
                try:
                    self.state[name] = ops.op_status(name)
                except Exception as error:
                    self.say(f"{name}: {error}", 2)
            for _ in range(20):
                if not self.watch:
                    return
                time.sleep(0.5)

    def access_loop(self):
        """Keeps tick and claims in step with the Macs: changes made at a Mac
        show up here. A reserved Mac is asked rarely (it may be measuring), one
        that is off or has an old agent more rarely still."""
        due: dict[str, float] = {}
        while not self.closing:
            for key, t in {access.mac_key(t): t for t in list(self.targets.values())}.items():
                if self.closing:
                    return
                if time.time() < due.get(key, 0):
                    continue
                try:
                    result = access.exchange(key, timeout=2.0)
                    view = access.view(t)
                    wait = {"away": 30, "old": 300}.get(result, 15 if view["claims"] and not view["user"] else 5)
                except Exception as error:
                    self.say(f"{key}: {error}", 2)
                    wait = 60
                due[key] = time.time() + wait
            time.sleep(0.5)

    def publish(self, t):
        threading.Thread(target=access.publish, args=(t,), daemon=True).start()

    def do_in_use(self):
        """The user's tick on this Mac (all targets on the same Mac show it)."""
        name = self.need_target()
        if not name:
            return
        t = self.targets[name]
        on = not access.user_has(t)
        access.set_user(t, on)
        self.publish(t)
        self.say(f"{name}: in use by you - sessions, scripts and jobs are kept off, running ones stop"
                 if on else f"{name}: free for sessions again", 3 if on else 1)

    def do_free(self):
        name = self.need_target()
        if name:
            count = access.release(self.targets[name], everyone=True)
            self.publish(self.targets[name])
            self.say(f"{name}: {count} claim(s) taken away, their sessions stop", 3)

    def do_selftest(self):
        name = self.need_target()
        if not name:
            return
        t = self.targets[name]
        results = []

        def step(label, func):
            start = time.time()
            try:
                detail = func()
                results.append(True)
                self.say(f"  PASS {label} ({time.time() - start:.1f}s) {detail or ''}", 1)
                return True
            except Exception as error:
                results.append(False)
                self.say(f"  FAIL {label}: {type(error).__name__}: {error}", 2)
                return False

        self.say(f"self-test {name}", 4)
        status = ops.op_status(name)
        self.state[name] = status
        step("ping", lambda: None if status["ping"] else (_ for _ in ()).throw(RuntimeError("no reply")))
        if isinstance(t.get("agent"), dict):
            if step("agent port", lambda: None if status["agent"]["open"] else
                    (_ for _ in ()).throw(RuntimeError("closed"))):
                info = {}

                def sysinfo():
                    text = ops.op_sysinfo(name)
                    for line in text.splitlines():
                        info.update(re.findall(r"(\w+)=(.*?)(?= \w+=|$)", line))
                    return f"Mac OS {info.get('system')} {info.get('cpu')} {info.get('ram_mb')} MB"
                step("sysinfo", sysinfo)
                volume = {}

                def listing():
                    entries = ops.op_ls(name, "/")
                    volume["name"] = entries[0]["name"]
                    return ", ".join(e["name"] for e in entries)
                step("list volumes", listing)
                if volume:
                    base = f"/{volume['name']}/macdbg-selftest"

                    def roundtrip():
                        payload = os.urandom(65536)
                        tmp = os.path.join(os.path.expanduser("~/.cache"), "macdbg-selftest.bin")
                        os.makedirs(os.path.dirname(tmp), exist_ok=True)
                        with ops.agent(t) as a:
                            saved, a.root = a.root, ""
                            a.put(payload, base)
                            back = a.get(base)
                            a.site(f"SETTYPE {base} TEST MDbA")
                            info_text = a.site(f"GETINFO {base}")
                            a.delete(base)
                            a.root = saved
                        if back != payload:
                            raise RuntimeError("data differs")
                        if "type=TEST" not in info_text:
                            raise RuntimeError("SETTYPE not applied")
                        return "64 KB up/down, type/creator ok"
                    step("file round trip", roundtrip)
                step("process list", lambda: f"{len(ops.op_ps(name).splitlines())} processes")
                step("screenshot", lambda: ops.op_screenshot(name)["local"])
        if isinstance(t.get("launchappl"), dict):
            step("LaunchAPPL port", lambda: None if status["launchappl"]["open"] else
                 (_ for _ in ()).throw(RuntimeError("closed (LaunchAPPLServer not running?)")))
        if isinstance(t.get("ftp"), dict):
            step("FTP port", lambda: None if status["ftp"]["open"] else
                 (_ for _ in ()).throw(RuntimeError("closed")))
        if isinstance(t.get("ssh"), dict):
            step("ssh", lambda: ops.op_shell(name, "sw_vers").strip().replace("\n", " "))
        passed = sum(results)
        self.say(f"self-test {name}: {passed}/{len(results)} passed", 1 if passed == len(results) else 2)

    def edit_target(self, name: str | None):
        existing = self.raw.get("targets", {}).get(name, {}) if name else {}
        key = name or self.prompt("target id (e.g. pbg3)")
        if not key:
            return
        fields = {}
        for label, path, default in (
                ("name", ("name",), existing.get("name", "")),
                ("Mac OS version (8.6 ... 10.4.11)", ("os",), existing.get("os", "9.2.2")),
                ("host / IP", ("host",), existing.get("host", "")),
                ("agent port (empty: none)", ("agent", "port"), str(existing.get("agent", {}).get("port", 2121))),
                ("LaunchAPPL port (empty: none)", ("launchappl", "port"),
                 str(existing.get("launchappl", {}).get("port", 1984))),
                ("legacy FTP user (empty: no FTP)", ("ftp", "user"), existing.get("ftp", {}).get("user", "")),
                ("ssh user (OS X; empty: none)", ("ssh", "user"), existing.get("ssh", {}).get("user", "")),
                ("project root on the Mac (optional)", ("root",), existing.get("root", ""))):
            answer = self.prompt(label, default)
            if answer is None:
                self.say("cancelled", 3)
                return
            fields[path] = answer or ""
        entry = {k: v for k, v in existing.items() if k not in ("agent", "launchappl", "ftp", "ssh")}
        for path, value in fields.items():
            if len(path) == 1:
                if value:
                    entry[path[0]] = value
                else:
                    entry.pop(path[0], None)
            elif value:
                backend = dict(existing.get(path[0], {}))
                backend[path[1]] = int(value) if path[1] == "port" else value
                entry[path[0]] = backend
        if "ftp" in entry:
            entry["ftp"].setdefault("password", "${CLASSIC_MAC_FTP_PASSWORD}")
        if "agent" in entry:
            entry["agent"].setdefault("password", "${MACDBG_AGENT_PASSWORD}")
        if "ssh" in entry:
            entry["ssh"].setdefault("legacy", True)
        raw = config.load_for_write()
        raw.setdefault("targets", {})[key] = config.strip_legacy(key, entry)
        raw.setdefault("default", key)
        path = config.save_raw(raw)
        self.say(f"saved {key} to {path}", 1)
        self.reload()
        if key in self.names:
            self.selected = self.names.index(key)
        if "agent" in entry:
            self.ask_playtest_root(key, existing.get("playtest_root", ""))

    def ask_playtest_root(self, key: str, current: str):
        """Where playtest copies go on this Mac: /<startup volume>/<subfolder>,
        the volume asked from the agent (first one in SITE INFO)."""
        from . import ops_playtest
        if current:
            answer = self.prompt("playtest folder on this Mac (empty: none)", current)
            if answer is None or answer.rstrip("/") == current:
                return
            folder = answer
        else:
            self.say(f"{key}: asking the agent for the startup volume ...", 3)
            try:
                volume = ops_playtest.detect_playtest_root(self.targets[key], "")
            except Exception as error:
                self.say(f"{key}: cannot ask the agent ({error})", 3)
                folder = self.prompt("playtest folder on this Mac (/Volume/Folder, empty: none)", "")
            else:
                sub = self.prompt(f"playtest copies to {volume}: subfolder "
                                  f"(empty: top level, Esc: none)", "Playtests")
                if sub is None:
                    return
                folder = f"{volume}/{sub.strip().strip('/')}" if sub.strip() else volume
            if not folder:
                return
        try:
            folder = ops_playtest.set_playtest_root(key, folder)
        except ops.OpError as error:
            self.say(str(error), 2)
            return
        self.reload()
        self.say(f"{key}: playtest copies go to {folder or '(nothing set)'}/<project>", 1)

    def do_deploy(self):
        name = self.need_target()
        if not name:
            return
        method = self.prompt("method: a = update running agent, l = via LaunchAPPLServer, f = via FTP", "a")
        if method is None:
            return
        method = {"a": "agent", "l": "launchappl", "f": "ftp"}.get(method[:1].lower(), "agent")
        binary, why = update.current_agent_bin(build=False)
        if not binary:
            binary = ops.default_agent_bin()
            self.say(f"note: {why}; using {binary}", 3)
        if not os.path.exists(binary):
            self.say(f"no agent build at {binary}: run tools/build-agent.sh", 2)
            return
        self.run("deploy", lambda: self.say(json.dumps(ops.op_agent_deploy(name, method, binary),
                                                      default=str)[:2000], 1))

    def current_project(self) -> str:
        try:
            return config.project()["id"]
        except config.ConfigError:
            return ""

    def do_projects(self):
        projects = config.all_projects()
        if not projects:
            self.say("no projects yet: a = add", 3)
            return
        current = self.current_project()
        for key, p in sorted(projects.items()):
            self.say(f"{'*' if key == current else ' '} {key:<10} {p.get('target', '')}: "
                     f"{p.get('mac_dir') or '(mac_dir not set)'} / {p.get('app', '')}",
                     1 if key == current else 0)
            self.say(f"    repo {p.get('repo', '-')}  build {p.get('build', '-')}  logs {', '.join(p['logs']) or '-'}")

    def do_project_edit(self):
        name = self.choose_project("add/edit project", new=True)
        if not name:
            return
        existing = config.load_for_write().get("projects", {}).get(name, {})
        fields = {}
        for key in ("target", "mac_dir", "app", "repo", "build", "logs", "launch", "game_dir"):
            value = existing.get(key, self.current if key == "target" else "")
            shown = ", ".join(value) if isinstance(value, list) else str(value or "")
            answer = self.prompt(f"{key} ({config.PROJECT_FIELDS[key][:40]})", shown)
            if answer is None:
                return
            answer = answer or shown
            fields[key] = [x.strip() for x in answer.split(",") if x.strip()] if key == "logs" else answer
        try:
            func = ops.OPS["project_edit" if existing else "project_add"].func
            func(name=name, **fields)
            self.say(f"saved project {name}", 1)
        except Exception as error:
            self.say(str(error), 2)

    def do_playtest(self):
        from . import ops_playtest
        project = self.choose_project("playtest copy of project")
        if not project:
            return
        try:
            p = config.project(project)
        except config.ConfigError as error:
            self.say(str(error), 2)
            return
        # default: the target selected in the list when it is another Mac than
        # the project's (the same host under another entry keeps the project's)
        target = p.get("target") or ""
        chosen = self.targets.get(self.current or "")
        if chosen and chosen.get("host") != self.targets.get(target, {}).get("host"):
            target = chosen["id"]
        target = self.choose(f"copy {project} to target",
                             [(k, self.targets[k].get("name", "")) for k in self.names], target)
        if not target:
            return
        t = self.targets[target]
        try:
            folder = ops_playtest.playtest_dir(p, t)
        except ops.OpError:
            folder = ""
        if ops_playtest._foreign(p, t):
            answer = self.prompt(f"playtest folder on {target} (/Volume/Folder)", folder)
            if not answer:
                return
            if answer.rstrip("/") != folder:
                try:
                    p = ops_playtest.set_playtest_dir(p, t, answer)
                    folder = ops_playtest.playtest_dir(p, t)
                except ops.OpError as error:
                    self.say(str(error), 2)
                    return
            self.say(f"{project}: playtest folder on {target} = {folder} (remembered)", 1)
        elif not folder:
            self.say(f"project {project}: no playtest folder (set playtest_dir or mac_dir)", 2)
            return
        binary = p.get("build") or ""
        data, full = True, False
        try:
            self.say(f"{project}: looking at {folder} on {target} ...", 3)
            state = ops_playtest.peek(project, target)
        except Exception as error:  # no connection: decide during the copy
            self.say(f"{project}: cannot look on the Mac ({error})", 3)
            state = {"copied": False}
        if state.get("current"):
            answer = self.prompt(f"game data already on the Mac (copy of {state['copied_at']}, "
                                 f"unchanged) - only update the app? (y/n)", "y")
            if answer is None:
                return
            data = full = answer[:1].lower() == "n"  # n: compare every data file
        elif state.get("copied"):
            answer = self.prompt(f"game data on the Mac (copy of {state['copied_at']}) differs "
                                 f"from the local data - copy the changes too? (y = data + app, "
                                 f"n = only the app)", "y")
            if answer is None:
                return
            data = answer[:1].lower() != "n"
        else:
            self.say(f"{project}: no game data in {folder} yet - full copy", 3)
        force = False
        if data and not p.get("game_dir"):
            self.say(f"{project}: no original game folder registered (stored locally only)", 3)
            game_dir = self.prompt("original game folder (empty: skip)", "")
            if game_dir is None:
                return
            if game_dir:
                try:
                    p = ops_playtest.set_game_dir(p, game_dir)
                    self.say(f"{project}: game_dir = {p['game_dir']}", 1)
                except ops.OpError as error:
                    self.say(str(error), 2)
                    return
        if data:
            check = ops_playtest.check_data(p, binary)
            if not check["complete"]:
                self.say(ops_playtest.describe_check(p, check), 2)
                answer = self.prompt("game data incomplete - force start anyway? (y/n)", "n")
                if not answer or answer[:1].lower() not in ("y", "j"):
                    self.say("cancelled", 3)
                    return
                force = True
            else:
                self.say(f"{project}: game data complete ({check['files']} files, "
                         f"{check['bytes'] // 1048576} MB, list {check['list'] or 'none'})", 1)
        else:
            self.say(f"{project}: only the app will be copied", 1)
        build = self.prompt("compile first? (y/n)", "y")
        if build is None:
            return
        launch = self.prompt(f"start it in {folder} afterwards? (y/n)", "n")
        if launch is None:
            return

        def playtest():
            out = ops.OPS["project_playtest"].func(project=project, target=target,
                                                   build=build[:1].lower() != "n",
                                                   launch=launch[:1].lower() == "y", force=force,
                                                   data=data, full=full)
            job, seen = out["job"], 0
            from . import jobs
            handle = jobs.get(job["id"])
            self.job = handle
            while True:
                alive = handle.thread.is_alive()
                new = min(handle.said - seen, len(handle.log))
                for line in handle.log[len(handle.log) - new:]:
                    self.say(f"  {line}")
                seen = handle.said
                if not alive:
                    break
                handle.thread.join(1)
            result = handle.as_dict()
            if result["state"] == "done":
                r = result["result"]
                copied = r.get("data")
                summary = (f"{copied['uploaded']} files ({copied['bytes'] // 1048576} MB) copied, "
                           f"{copied['unchanged']} unchanged" if isinstance(copied, dict)
                           else str(copied or "-"))
                space = r.get("space") or {}
                if space.get("free_mb") is not None:
                    summary += f"; {space['volume']} had {space['free_mb']} MB free"
                self.say(f"{project}: playtest copy in {r['folder']}: {summary}", 1)
                self.say("  " + r["build_info"].replace("\n", " | "), 1)
            else:
                self.say(f"{project}: playtest failed: {result['error']}", 2)
        self.run("playtest", playtest)

    def do_ftpd(self):
        if ftpd.BACKGROUND.status().get("running"):
            ftpd.BACKGROUND.stop()
            self.say("host ftpd stopped", 3)
            return
        root = self.prompt("folder to serve", os.path.abspath("ftp-share"))
        if root is None:
            return
        port = self.prompt("port", "2100")
        if port is None:
            return
        address = ftpd.BACKGROUND.start(root, "0.0.0.0", int(port or 2100))
        self.say(f"host ftpd serving {root} on {address[0]}:{address[1]} (anonymous)", 1)

    def handle(self, key):
        if key in (curses.KEY_UP, "k"):
            self.selected = max(0, self.selected - 1)
            return True
        if key in (curses.KEY_DOWN, "j"):
            self.selected = min(max(0, len(self.names) - 1), self.selected + 1)
            return True
        action = "in_use" if key == " " else next((a[2] for a in ACTIONS if a[0] == key), None)
        if action == "quit":
            return False
        name = self.current
        if action == "status":
            self.run("status", self.do_status)
        elif action == "watch":
            self.watch = not self.watch
            self.say(f"watch {'on' if self.watch else 'off'}", 3)
            if self.watch:
                threading.Thread(target=self.watch_loop, daemon=True).start()
        elif action == "in_use":
            self.do_in_use()
        elif action == "free":
            self.do_free()
        elif action == "selftest":
            self.run("self-test", self.do_selftest)
        elif action == "sysinfo" and self.need_target():
            self.run("sysinfo", lambda: self.say(ops.op_sysinfo(name)))
        elif action == "ps" and self.need_target():
            self.run("ps", lambda: self.say(ops.op_ps(name)))
        elif action == "screenshot" and self.need_target():
            self.run("screenshot", lambda: self.say("saved " + ops.op_screenshot(name)["local"], 1))
        elif action == "deploy":
            self.do_deploy()
        elif action == "new":
            self.edit_target(None)
        elif action == "edit" and self.need_target():
            self.edit_target(name)
        elif action == "delete" and self.need_target():
            if self.prompt(f"delete target {name}? type yes") == "yes":
                raw = config.load_for_write()
                raw.get("targets", {}).pop(name, None)
                config.save_raw(raw)
                self.say(f"deleted {name}", 3)
                self.reload()
        elif action == "import":
            try:
                result = ops.op_targets_import(overwrite=False)
                self.say(f"imported {', '.join(result['targets'])}", 1)
            except Exception as error:
                self.say(str(error), 2)
            self.reload()
        elif action == "ftpd":
            self.do_ftpd()
        elif action == "projects":
            self.do_projects()
        elif action == "pselect":
            project = self.choose_project("select project")
            if project:
                self.run("select", lambda: self.say(json.dumps(ops.OPS["project_select"].func(name=project),
                                                               default=str)[:1500], 1))
        elif action == "pedit":
            self.do_project_edit()
        elif action == "prun":
            project = self.choose_project("run project (upload, launch, collect logs)")
            if project:
                def run_project():
                    out = ops.OPS["project_run"].func(project=project, wait=900)
                    job = out["job"]
                    self.say(f"{project}: run {out['run']} {job['state']} "
                             f"{json.dumps(job['result'], default=str)[:1200]}",
                             1 if job["state"] == "done" else 2)
                self.run("run", run_project)
        elif action == "playtest":
            self.do_playtest()
        elif action == "fupdate":
            if self.prompt("pull, test, rebuild and roll out the agent? type yes") == "yes":
                self.run("update", lambda: self.say(json.dumps(ops.OPS["framework_update"].func(),
                                                               indent=1, default=str)[:3000], 1))
        elif action == "site" and self.need_target():
            command = self.prompt("SITE command (HELP lists them)", "HELP")
            if command:
                self.run("site", lambda: self.say(ops.op_site(name, command)))
        return True

    def loop(self):
        threading.Thread(target=self.access_loop, daemon=True).start()
        while True:
            self.draw()
            try:
                key = self.screen.get_wch()
            except curses.error:
                continue
            if key == curses.KEY_RESIZE:
                continue
            if not self.handle(key):
                self.watch = False
                self.closing = True
                return


def main() -> int:
    os.environ.setdefault("ESCDELAY", "50")
    access.ACT_AS_USER = True
    curses.wrapper(lambda screen: TUI(screen).loop())
    return 0
