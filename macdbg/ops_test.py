"""Test scenarios, screenshot comparison, save/restore of game state,
multi-Mac matrix runs, video capture and power cycling.
Registered into ops.OPS on import."""

from __future__ import annotations

import ftplib
import glob
import json
import os
import posixpath
import re
import shlex
import signal
import subprocess
import threading
import time
import urllib.request

from . import access, config, image, jobs, runs, update, wol
from . import ops_debug as dbg
from .ops import REQUIRED, TARGET, OpError, Param, _has, _target, agent, op
from .ops_projects import (PROJECT, _auto_update, _collect_logs, _project, _rpath, crash_info,
                           launch_project)


def _scenario_dir(p) -> str:
    return os.path.join(p.get("repo") or ".", p.get("scenarios", "macdbg-scenarios"))


def load_scenarios(p, names=None) -> list[dict]:
    folder = _scenario_dir(p)
    out = []
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        name = os.path.splitext(os.path.basename(path))[0]
        if names and name not in names:
            continue
        with open(path, encoding="utf-8") as handle:
            scenario = json.load(handle)
        scenario.setdefault("name", name)
        scenario["_file"] = path
        out.append(scenario)
    missing = set(names or []) - {s["name"] for s in out}
    if missing:
        raise OpError(f"scenarios not found in {folder}: {sorted(missing)}")
    return out


# ----------------------------------------------------------------------------------
# screenshots
# ----------------------------------------------------------------------------------

def screenshot_rows(t, local: str) -> tuple[int, int, list[bytes]]:
    with agent(t) as a:
        remote = a.site("SHOT").strip().split(" ", 1)[1]
        a.root = ""
        blob = a.get(remote)
        a.delete(remote)
    width, height, rows = image.decode_mdsh(blob)
    image.write_png(local, width, height, rows)
    return width, height, rows


def compare_reference(t, reference: str, local: str, region=None, tolerance=0.01, threshold=24,
                      update_ref=False) -> dict:
    width, height, rows = screenshot_rows(t, local)
    if update_ref or not os.path.exists(reference):
        os.makedirs(os.path.dirname(reference), exist_ok=True)
        image.write_png(reference, width, height, rows)
        return {"ok": True, "reference": reference, "created_reference": True, "shot": local}
    rw, rh, ref_rows = image.read_png(reference)
    if (rw, rh) != (width, height):
        return {"ok": False, "reason": f"size {width}x{height} vs reference {rw}x{rh}",
                "shot": local, "reference": reference}
    fraction, diff_rows = image.compare(ref_rows, rows, width, height, region, threshold)
    diff = os.path.splitext(local)[0] + "-diff.png"
    image.write_png(diff, width, height, diff_rows)
    return {"ok": fraction <= tolerance, "different": round(fraction, 4), "tolerance": tolerance,
            "shot": local, "reference": reference, "diff": diff}


@op("test", "Screenshot and compare with a reference PNG (created when missing): fraction of "
    "differing pixels in `region` must stay <= tolerance; writes a diff image.", target=TARGET,
    reference=Param(str, REQUIRED, "reference PNG"), local=Param(str, None, "where to keep the shot"),
    region=Param(list, None, "x y w h"), tolerance=Param(float, 0.01, "allowed fraction"),
    threshold=Param(int, 24, "per channel difference that counts"),
    update_ref=Param(bool, False, "replace the reference"))
def op_screen_compare(target=None, reference="", local=None, region=None, tolerance=0.01,
                      threshold=24, update_ref=False):
    t = dbg.dbg_target(target)
    if not local:  # never next to the references: those are committed
        folder = os.path.join(runs.project_dir(dbg._project_repo()), ".macdbg", "shots")
        os.makedirs(folder, exist_ok=True)
        local = os.path.join(folder, os.path.splitext(os.path.basename(reference))[0] +
                             time.strftime("-%Y%m%d-%H%M%S.png"))
    return compare_reference(t, reference, local, [int(x) for x in region] if region else None,
                             tolerance, threshold, update_ref)


@op("test", "Series of screenshots every `interval` seconds into a folder (+ animated GIF/MP4 via "
    "ffmpeg when installed), as background job.", target=TARGET,
    count=Param(int, 10, "shots"), interval=Param(float, 2.0, "seconds"),
    local_dir=Param(str, None, "folder"), wait=Param(float, 0.0, "seconds to block"))
def op_screen_series(target=None, count=10, interval=2.0, local_dir=None, wait=0.0):
    t = dbg.dbg_target(target)
    folder = local_dir or os.path.join(runs.project_dir(dbg._project_repo()), ".macdbg", "series",
                                       time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, exist_ok=True)

    def work(progress=None):
        shots = []
        for index in range(count):
            started = time.time()
            path = os.path.join(folder, f"shot-{index:04d}.png")
            screenshot_rows(t, path)
            shots.append(path)
            if progress:
                progress(f"shot {index + 1}/{count}")
            time.sleep(max(0.0, interval - (time.time() - started)))
        out = {"folder": folder, "shots": len(shots)}
        if _which("ffmpeg"):
            gif = os.path.join(folder, "series.gif")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-framerate", str(1 / interval),
                            "-i", os.path.join(folder, "shot-%04d.png"), "-vf", "scale=640:-1", gif],
                           timeout=300)
            out["gif"] = gif if os.path.exists(gif) else None
        return out
    job = jobs.start("screen_series", t["id"], work)
    if wait:
        jobs.wait(job.id, wait)
    return job.as_dict()


def _which(name):
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if os.access(os.path.join(folder, name), os.X_OK):
            return os.path.join(folder, name)
    return None


# ----------------------------------------------------------------------------------
# game state snapshots
# ----------------------------------------------------------------------------------

def _state_dir(p, name) -> str:
    return os.path.join(p.get("repo") or ".", ".macdbg", "state", name)


def _state_paths(p, paths=None) -> list[str]:
    paths = paths or p.get("state") or []
    if not paths:
        raise OpError(f"project {p['id']}: no state paths (project_edit --state 'Saves' 'Prefs')")
    return [x if x.startswith("/") else _rpath(p, x) for x in paths]


def state_save(t, p, name, paths=None, progress=None) -> dict:
    folder = _state_dir(p, name)
    manifest, count = [], 0
    with agent(t) as a:
        a.root = ""

        def kind(remote):
            """True = folder, False = file, None = missing (MLSD of a file lists the file)."""
            parent, name = posixpath.split(remote.rstrip("/"))
            try:
                for entry in a.list(parent or "/"):
                    if entry.name == name:
                        return entry.is_dir
            except ftplib.error_perm:
                pass
            return None

        def walk(remote, local, is_dir=None):
            nonlocal count
            if is_dir is None:
                is_dir = kind(remote)
            if is_dir is None:
                manifest.append({"remote": remote, "missing": True})
                return
            if is_dir:
                os.makedirs(local, exist_ok=True)
                manifest.append({"remote": remote, "dir": True})
                for entry in a.list(remote):
                    walk(posixpath.join(remote, entry.name), os.path.join(local, entry.name), entry.is_dir)
                return
            os.makedirs(os.path.dirname(local), exist_ok=True)
            try:
                a.get(remote, local + ".bin", fork="MACB")
            except ftplib.error_perm:
                manifest.append({"remote": remote, "missing": True})
                return
            manifest.append({"remote": remote, "dir": False})
            count += 1
            if progress:
                progress(f"saved {remote}")

        for remote in _state_paths(p, paths):
            walk(remote, os.path.join(folder, remote.strip("/").replace("/", os.sep)))
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump({"saved": time.strftime("%Y-%m-%dT%H:%M:%S"), "entries": manifest}, handle, indent=1)
    return {"state": name, "folder": folder, "files": count}


def state_restore(t, p, name, progress=None) -> dict:
    folder = _state_dir(p, name)
    try:
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)["entries"]
    except OSError:
        raise OpError(f"no saved state {name!r} ({folder})") from None
    restored = 0
    with agent(t) as a:
        a.root = ""
        tops = [e for e in manifest if not any(e["remote"].startswith(o["remote"] + "/")
                                               for o in manifest if o is not e)]
        for entry in tops:  # remove what is there now
            try:
                a.delete(entry["remote"], recursive=True)
            except ftplib.error_perm:
                pass
        for entry in manifest:
            local = os.path.join(folder, entry["remote"].strip("/").replace("/", os.sep))
            if entry.get("missing"):
                continue
            if entry["dir"]:
                a.mkdir(entry["remote"])
            else:
                with open(local + ".bin", "rb") as handle:
                    a.put(handle.read(), entry["remote"], fork="MACB")
                restored += 1
                if progress:
                    progress(f"restored {entry['remote']}")
    return {"state": name, "files": restored}


@op("test", "Save the project's game state (project field `state`: files/folders in mac_dir, "
    "e.g. save games and prefs) with forks into <repo>/.macdbg/state/<name>/.",
    project=PROJECT, name=Param(str, REQUIRED, "snapshot name"),
    paths=Param(list, None, "override the project's state paths"))
def op_state_save(project=None, name="", paths=None):
    p = _project(project)
    return state_save(_target(p["target"]), p, name, paths)


@op("test", "Restore a saved game state (deletes the current files first).", project=PROJECT,
    name=Param(str, REQUIRED, "snapshot name"))
def op_state_restore(project=None, name=""):
    p = _project(project)
    return state_restore(_target(p["target"]), p, name)


@op("test", "Saved game states of the project.", project=PROJECT)
def op_state_list(project=None):
    p = _project(project, need_mac_dir=False)
    root = os.path.join(p.get("repo") or ".", ".macdbg", "state")
    out = {}
    for path in sorted(glob.glob(os.path.join(root, "*", "manifest.json"))):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        out[os.path.basename(os.path.dirname(path))] = {
            "saved": data["saved"], "files": sum(1 for e in data["entries"] if not e.get("dir"))}
    return out


# ----------------------------------------------------------------------------------
# video capture (capture card / webcam via ffmpeg)
# ----------------------------------------------------------------------------------

_VIDEO: dict[str, dict] = {}


def video_start(t, local: str) -> dict:
    cfg = t.get("video")
    if not cfg:
        raise OpError(f"target {t['id']} has no 'video' entry "
                      "(e.g. {\"input\": [\"-f\", \"v4l2\", \"-i\", \"/dev/video0\"]})")
    if not _which("ffmpeg"):
        raise OpError("ffmpeg not installed")
    if t["id"] in _VIDEO:
        raise OpError(f"video already recording on {t['id']}")
    os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
    command = ["ffmpeg", "-loglevel", "error", "-y", *cfg["input"],
               *cfg.get("output", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                                   "-pix_fmt", "yuv420p"]), local]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    _VIDEO[t["id"]] = {"proc": proc, "file": local, "started": time.time()}
    time.sleep(1.0)
    if proc.poll() is not None:
        _VIDEO.pop(t["id"])
        raise OpError("ffmpeg ended: " + proc.stderr.read().decode(errors="replace")[-500:])
    return {"recording": local}


def video_stop(t) -> dict:
    rec = _VIDEO.pop(t["id"], None)
    if not rec:
        return {"recording": None}
    proc = rec["proc"]
    try:
        proc.stdin.write(b"q")  # ffmpeg finishes the file cleanly
        proc.stdin.flush()
        proc.wait(15)
    except (OSError, subprocess.TimeoutExpired):
        proc.send_signal(signal.SIGINT)
        proc.wait(10)
    return {"file": rec["file"], "seconds": round(time.time() - rec["started"], 1),
            "bytes": os.path.getsize(rec["file"]) if os.path.exists(rec["file"]) else 0}


@op("test", "Start recording the Mac's screen with ffmpeg (target entry 'video': ffmpeg input "
    "args, e.g. a Cam Link on /dev/video0).", target=TARGET, local=Param(str, None, "output file"))
def op_video_start(target=None, local=None):
    t = dbg.dbg_target(target)
    local = local or os.path.join(runs.project_dir(dbg._project_repo()), ".macdbg", "video",
                                  f"{t['id']}-{time.strftime('%Y%m%d-%H%M%S')}.mp4")
    return video_start(t, local)


@op("test", "Stop the screen recording.", target=TARGET)
def op_video_stop(target=None):
    return video_stop(dbg.dbg_target(target))


# ----------------------------------------------------------------------------------
# power (smart plug / command) for frozen Macs
# ----------------------------------------------------------------------------------

def _http(url: str):
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read().decode(errors="replace")[:200]


def power(t, action: str) -> str:
    access.check(t)
    cfg = t.get("power")
    if not cfg:
        raise OpError(f"target {t['id']} has no 'power' entry")
    kind, host = cfg.get("type"), cfg.get("host", "")
    if kind == "command":
        command = cfg.get(action)
        if command is None and action == "cycle":
            return power(t, "off") + " / " + (time.sleep(cfg.get("off_seconds", 5)) or power(t, "on"))
        if command is None:
            raise OpError(f"power entry has no '{action}' command")
        argv = shlex.split(command) if isinstance(command, str) else command
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, cwd=update.REPO)
        return (proc.stdout + proc.stderr).strip()[:200] or f"exit {proc.returncode}"
    if action == "cycle":
        out = power(t, "off")
        time.sleep(cfg.get("off_seconds", 5))
        return out + " / " + power(t, "on")
    on = action == "on"
    if kind == "shelly":
        return _http(f"http://{host}/relay/{cfg.get('relay', 0)}?turn={'on' if on else 'off'}")
    if kind == "shelly2":
        return _http(f"http://{host}/rpc/Switch.Set?id={cfg.get('relay', 0)}&on={'true' if on else 'false'}")
    if kind == "tasmota":
        return _http(f"http://{host}/cm?cmnd=Power%20{'On' if on else 'Off'}")
    raise OpError(f"unknown power type {kind!r} (shelly, shelly2, tasmota, command)")


def power_cycle(t, progress=None) -> dict:
    if progress:
        progress(f"power cycling {t['id']}")
    reply = power(t, "cycle")
    timeout = t.get("power", {}).get("boot_seconds", 240)
    back = update.wait_for_agent(lambda: dbg.site(t, "VERSION"), None, timeout, progress) \
        if _has(t, "agent") else None
    return {"power": reply, "agent_back": bool(back)}


@op("test", "Switch the Mac's power (target entry 'power': shelly/shelly2/tasmota smart plug or "
    "command). cycle waits until the agent answers again. Needs confirm=YES.", target=TARGET,
    action=Param(str, "cycle", "on, off or cycle", ["on", "off", "cycle"]),
    confirm=Param(str, REQUIRED, "type YES"))
def op_power(target=None, action="cycle", confirm=""):
    if confirm != "YES":
        raise OpError("pass confirm=YES (hard power-off can damage open files)")
    t = _target(target)
    return power_cycle(t) if action == "cycle" else {"power": power(t, action)}


def _reachable(t) -> list[str]:
    """Which of the target's services answer right now."""
    from .ops import _port_open
    found = []
    if _has(t, "agent") and _port_open(t["host"], t["agent"].get("port", 2121)):
        found.append("agent")
    if _has(t, "ssh") and _port_open(t["ssh"].get("host", t["host"]), t["ssh"].get("port", 22)):
        found.append("ssh")
    if _has(t, "ftp") and _port_open(t["host"], t["ftp"].get("port", 21)):
        found.append("ftp")
    return found


@op("test", "Wake a sleeping Mac with a Wake-on-LAN magic packet (target entry 'wol': mac, "
    "optional broadcast/port, relay URL of tools/wol-relay or command) and wait until the "
    "agent or ssh answers. Only wakes from sleep; most PowerPC Macs ignore it when off.",
    target=TARGET, wait=Param(int, 90, "seconds to wait for the Mac (0 = just send)"))
def op_wake(target=None, wait=90):
    t = _target(target)
    cfg = t.get("wol")
    if not isinstance(cfg, dict) or not cfg.get("mac"):
        raise OpError(f"target {t['id']} has no 'wol' entry with a 'mac'")
    before = _reachable(t)
    try:
        reply = wol.send(cfg, cwd=update.REPO)
    except (OSError, ValueError, RuntimeError) as err:
        raise OpError(f"wake failed: {err}") from err
    out = {"wol": reply, "was_up": before}
    if wait <= 0:
        return out
    start = time.time()
    resend = start + 20
    while time.time() - start < wait:
        up = _reachable(t)
        if up:
            out.update(up=up, seconds=round(time.time() - start, 1))
            return out
        time.sleep(2)
        if time.time() >= resend:  # a NIC still settling into sleep can miss the first
            resend += 20
            wol.send(cfg, cwd=update.REPO)
    out.update(up=[], seconds=wait,
               hint="no answer: is 'wake for network access' on (OS X: pmset -g shows womp 1)? "
                    "Off/hibernating Macs, many PowerBooks on battery and routed networks "
                    "(use a relay) are not reached.")
    return out


# ----------------------------------------------------------------------------------
# scenarios
# ----------------------------------------------------------------------------------

class Scenario:
    """Runs one scenario on one target; every step hook returns {ok: ...}."""

    def __init__(self, t, p, scenario, folder, update_refs=False, progress=None):
        self.t, self.p, self.s, self.folder = t, p, scenario, folder
        self.update_refs, self.progress = update_refs, progress
        self.ref_dir = os.path.join(os.path.dirname(scenario["_file"]), "ref")
        self.log_offset = 0

    def say(self, text):
        if self.progress:
            self.progress(f"[{self.s['name']}] {text}")

    # -- step hooks -----------------------------------------------------------
    def wait_checkpoint(self, step):
        r = dbg.wait_checkpoint(self.t, step["wait_checkpoint"], step.get("timeout", 60), since=self.cp_since)
        if r.get("reached"):
            self.cp_since = r["seq"] + 1
        return {"ok": bool(r.get("reached")), **{k: v for k, v in r.items() if k != "state"}}

    def wait_log(self, step):
        r = dbg.wait_log(self.t, step["wait_log"], step.get("timeout", 60), self.log_offset)
        if r.get("found"):
            self.log_offset = r["next"]
        return {"ok": bool(r.get("found")), **r}

    def cmd(self, step):
        r = dbg.command(self.t, step["cmd"], step.get("timeout", 15))
        ok = r["ok"] and (not step.get("expect") or re.search(step["expect"], r["reply"] or ""))
        return {"ok": bool(ok), **r}

    def set(self, step):
        replies = {name: dbg.site(self.t, f"DBG SET {name} {value}") for name, value in step["set"].items()}
        return {"ok": True, "replies": replies}

    def expect_var(self, step):
        bad = {}
        for name, want in step["expect_var"].items():
            got = dbg.site(self.t, f"DBG GET {name}").split("=", 1)[-1]
            if not re.fullmatch(str(want), got):
                bad[name] = got
        return {"ok": not bad, "mismatch": bad}

    def screenshot(self, step):
        local = os.path.join(self.folder, f"{step['screenshot']}.png")
        screenshot_rows(self.t, local)
        return {"ok": True, "shot": local}

    def compare(self, step):
        name = step["compare"]
        return compare_reference(self.t, os.path.join(self.ref_dir, f"{name}.png"),
                                 os.path.join(self.folder, f"{name}.png"), step.get("region"),
                                 step.get("tolerance", 0.01), step.get("threshold", 24),
                                 self.update_refs)

    def expect_running(self, step):
        st = dbg.state(self.t)
        return {"ok": st.get("state") == "running", "state": st.get("state")}

    def quit(self, step):
        r = dbg.command(self.t, "quit", 10)
        return {"ok": True, "reply": r.get("reply")}

    def hooks(self):
        names = ("wait_checkpoint", "wait_log", "cmd", "set", "expect_var", "screenshot", "compare",
                 "expect_running", "quit")

        def wrap(func):
            def run(step):
                try:
                    result = func(step)
                except (OSError, ftplib.Error, EOFError, OpError) as error:
                    result = {"ok": False, "error": str(error)}
                if not result["ok"] and not step.get("optional"):
                    result["fatal"] = True
                self.say(f"{next(iter(step))}: {'ok' if result['ok'] else 'FAILED'}")
                return result
            return run
        return {name: wrap(getattr(self, name)) for name in names}

    # -- whole scenario -------------------------------------------------------
    def run(self, binary) -> dict:
        s, t, p = self.s, self.t, self.p
        out = {"scenario": s["name"], "target": t["id"], "steps": []}
        start = time.time()
        if s.get("state"):
            self.say(f"restoring state {s['state']}")
            out["state"] = state_restore(t, p, s["state"])
        if s.get("video") and t.get("video"):
            out["video"] = video_start(t, os.path.join(self.folder, "video.mp4"))
        if s.get("profile"):
            dbg.site(t, "DBG PROF ON")
        st = dbg.safe_state(t)
        self.log_offset = log_start = st.get("log", 0)
        self.cp_since = st.get("checkpoints", 0)
        mem_since = st.get("mem", 0)
        psn = None
        if s.get("launch", True):
            self.say("launching")
            _, psn = launch_project(t, p, binary, "agent", keep_logs=s.get("keep_logs", False))
            out["psn"] = psn
        try:
            out["steps"] = dbg.run_steps(t, s.get("steps", []), os.path.dirname(s["_file"]),
                                         self.progress, self.hooks())
            out["steps_ok"] = all(r.get("ok", True) for r in out["steps"])
        except (OSError, ftplib.Error, EOFError, OpError) as error:
            out["steps_ok"] = False
            out["error"] = str(error)
        # end of the app
        probe = dbg.safe_state(t, probe=True)
        if "error" in probe:
            out["freeze"] = True  # the Mac does not answer: no further waiting
        elif psn and s.get("quit_at_end", True):
            if probe.get("state") == "running":
                try:
                    dbg.command(t, "quit", 10)
                except (OSError, ftplib.Error, EOFError, OpError):
                    pass
            deadline = time.time() + s.get("exit_timeout", 20)
            while time.time() < deadline:
                try:
                    with agent(t, probe=True) as a:
                        alive = psn in a.site("PS")
                except (OSError, ftplib.Error, EOFError):
                    out["freeze"] = True
                    break
                if not alive:
                    break
                time.sleep(1)
            else:
                try:
                    with agent(t, probe=True) as a:
                        a.site(f"QUITAPP {psn}")
                    out["forced_quit"] = True
                except (OSError, ftplib.Error, EOFError):
                    out["freeze"] = True
        if s.get("video") and t.get("video"):
            out["video"] = video_stop(t)
        st = {"error": "frozen"} if out.get("freeze") else dbg.safe_state(t, probe=True)
        if "error" in st:
            out["freeze"] = True
            if p.get("auto_power_cycle") or t.get("power", {}).get("auto"):
                out["power_cycle"] = power_cycle(t, self.progress)
        else:
            out["app_state"] = st.get("state")
            out.update(crash_info(t, psn))
            lines, _, _ = dbg.read_log(t, log_start)
            with open(os.path.join(self.folder, "debug.log"), "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
            samples, _ = dbg.memory(t, mem_since)
            out["memory"] = dbg.mem_summary(samples)
            out["asserts"] = [line for line in lines if " ASSERT failed:" in line][:20]
            out["log_lines"] = len(lines)
            if s.get("profile"):
                out["profile"] = dbg.op_profile_report(t["id"], local=os.path.join(self.folder, "profile"), top=15)
            out["expectations"] = self.expectations(lines, out)
        out["seconds"] = round(time.time() - start, 1)
        out["ok"] = bool(out.get("steps_ok")) and not out.get("freeze") and \
            all(e["ok"] for e in out.get("expectations", []))
        return out

    def expectations(self, lines, out) -> list[dict]:
        exp = {"exit": "clean", "no_asserts": True, **self.s.get("expect", {})}
        checks = []
        if exp.get("exit") == "clean" and out.get("psn"):
            checks.append({"check": "clean exit", "ok": out.get("app_state") == "exited",
                           "got": out.get("app_state")})
        if exp.get("no_asserts"):
            checks.append({"check": "no asserts", "ok": not out["asserts"]})
        for pattern in exp.get("log_present", []):
            checks.append({"check": f"log has /{pattern}/",
                           "ok": any(re.search(pattern, line) for line in lines)})
        for pattern in exp.get("log_absent", []):
            checks.append({"check": f"log lacks /{pattern}/",
                           "ok": not any(re.search(pattern, line) for line in lines)})
        if "max_seconds" in exp:
            checks.append({"check": f"<= {exp['max_seconds']} s", "ok": out.get("seconds", 0) <= exp["max_seconds"]})
        for source, limit in (("app", exp.get("min_free_percent")),):
            if limit is not None:
                got = out.get("memory", {}).get(source, {}).get("min_free_percent")
                checks.append({"check": f"{source} min free >= {limit}%", "ok": got is None or got >= limit,
                               "got": got})
        if exp.get("no_leak"):
            warn = out.get("memory", {}).get("app", {}).get("warnings", [])
            checks.append({"check": "no leak", "ok": not any("leak" in w for w in warn)})
        return checks


def run_tests(t, p, scenarios, binary, update_refs=False, progress=None, update_note=None) -> dict:
    base = p.get("repo")
    record = runs.new_run(t, "test", binary, base=base, project=p["id"],
                          scenarios=[s["name"] for s in scenarios])
    results = []
    try:
        for scenario in scenarios:
            folder = os.path.join(runs.artifact_dir(record["id"], base), scenario["name"])
            os.makedirs(folder, exist_ok=True)
            result = Scenario(t, p, scenario, folder, update_refs, progress).run(binary)
            results.append(result)
            with open(os.path.join(folder, "result.json"), "w", encoding="utf-8") as handle:
                json.dump(result, handle, indent=1, default=str)
            if result.get("freeze") and not result.get("power_cycle", {}).get("agent_back"):
                break  # the Mac is gone
        if p["logs"]:
            _collect_logs(t, p, record["id"], progress)
    except Exception as error:
        runs.update(record["id"], base, result="error", error=str(error))
        raise
    passed = sum(1 for r in results if r["ok"])
    summary = {"passed": passed, "failed": len(results) - passed, "total": len(scenarios),
               "agent_update": update_note,
               "scenarios": {r["scenario"]: ("pass" if r["ok"] else "FAIL") for r in results}}
    runs.update(record["id"], base, result="pass" if passed == len(scenarios) else "fail",
                summary=summary, ended=time.strftime("%Y-%m-%dT%H:%M:%S"))
    return {"run": record["id"], **summary,
            "failures": [{k: r.get(k) for k in ("scenario", "error", "app_state", "freeze", "expectations",
                                                "last_log")} | {"failed_steps": [s for s in r["steps"]
                                                                                 if not s.get("ok", True)]}
                         for r in results if not r["ok"]]}


@op("test", "Run the project's test scenarios (<repo>/macdbg-scenarios/*.json): restore state, "
    "launch, input steps, waits for checkpoints/log lines, commands, variable checks, "
    "screenshot comparisons, then expectations (clean exit, no asserts, log patterns, memory). "
    "Background job; results in the run record.", project=PROJECT,
    scenarios=Param(list, None, "names (default: all)"), target=Param(str, None, "override the project's target"),
    binary=Param(str, None, "override the build"), update_refs=Param(bool, False, "rewrite reference images"),
    wait=Param(float, 0.0, "seconds to block"))
def op_project_test(project=None, scenarios=None, target=None, binary=None, update_refs=False, wait=0.0):
    p = _project(project)
    p, t = _for_target(p, target)
    binary = os.path.abspath(binary or p.get("build") or "")
    if not os.path.isfile(binary):
        raise OpError(f"build not found: {binary}")
    items = load_scenarios(p, scenarios)
    if not items:
        raise OpError(f"no scenarios in {_scenario_dir(p)}")
    note = _auto_update(t)  # before the job: the job itself would block it
    job = jobs.start("project_test", t["id"], run_tests, t, p, items, binary, update_refs,
                     update_note=note)
    if wait:
        jobs.wait(job.id, wait)
    return job.as_dict()


@op("test", "Write a scenario skeleton into the project's scenario folder.", project=PROJECT,
    name=Param(str, REQUIRED, "scenario name"))
def op_scenario_new(project=None, name=""):
    p = _project(project, need_mac_dir=False)
    path = os.path.join(_scenario_dir(p), f"{name}.json")
    if os.path.exists(path):
        raise OpError(f"{path} exists")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    skeleton = {
        "description": "what this checks",
        "state": None, "video": False, "profile": False,
        "steps": [
            {"wait_checkpoint": "started", "timeout": 60},
            {"sleep": 1},
            {"click": [320, 240]},
            {"key": "return"},
            {"wait_log": "loaded", "timeout": 30},
            {"compare": "title", "region": [0, 0, 640, 480], "tolerance": 0.02},
            {"cmd": "ping", "expect": "pong"},
        ],
        "expect": {"exit": "clean", "no_asserts": True, "log_absent": ["ERROR"]},
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(skeleton, handle, indent=1)
    return {"written": path}


# ----------------------------------------------------------------------------------
# matrix: same build on several Macs
# ----------------------------------------------------------------------------------

def _for_target(p, target):
    """Project as seen on `target`: overrides from the project's `matrix`."""
    target = target or p["target"]
    if target != p["target"]:
        p = {**p, "target": target, **p.get("matrix", {}).get(target, {})}
    return p, _target(target)


@op("test", "Run the same build on several Macs at once (project field `matrix`: "
    "{target: {mac_dir: ...}}): scenarios when given/available, else a plain project run; "
    "one background job, per-target results side by side.", project=PROJECT,
    targets=Param(list, None, "targets (default: project target + matrix)"),
    scenarios=Param(list, None, "scenario names (default: all)"), wait=Param(float, 0.0, "seconds"))
def op_project_matrix(project=None, targets=None, scenarios=None, wait=0.0):
    p0 = _project(project)
    names = targets or [p0["target"], *[k for k in p0.get("matrix", {}) if k != p0["target"]]]
    binary = os.path.abspath(p0.get("build") or "")
    items = load_scenarios(p0, scenarios) if os.path.isdir(_scenario_dir(p0)) else []

    def work(progress=None):
        results, threads = {}, []

        def one(name):
            p, t = _for_target(p0, name)

            def say(text):
                if progress:
                    progress(f"{name}: {text}")
            try:
                note = _auto_update(t, say)
                if items:
                    results[name] = run_tests(t, p, items, binary, progress=say, update_note=note)
                else:
                    _, psn = launch_project(t, p, binary)
                    from .ops_projects import _watch_run
                    record = runs.new_run(t, "matrix", binary, base=p.get("repo"), project=p["id"])
                    results[name] = _watch_run(t, p, record["id"], psn, 0, say)
            except Exception as error:  # noqa: BLE001 - report per target
                results[name] = {"error": f"{type(error).__name__}: {error}"}

        for name in names:
            thread = threading.Thread(target=one, args=(name,), daemon=True)
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()
        return {"targets": names, "results": results}
    job = jobs.start("project_matrix", ",".join(names), work)
    if wait:
        jobs.wait(job.id, wait)
    return job.as_dict()
