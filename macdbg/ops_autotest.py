"""In-app autotest scripts of the ports (JA2, Mana, S4, Thief, RA2 PPC).

The ports carry their own script runner (`<port>_autotest.c`): options.cfg
names a script (`autotest=<file>`), the app plays it (wait, click, key, shot,
expect ...), writes `<PORT>AUTOTEST.log` with a `result=pass|fail|...` line
and `<name>.bmp` per `shot`, then quits. This module drives one such run
through MacDbgAgent: upload script + options.cfg into the project's mac_dir,
delete old outputs, upload and launch the build, wait for the end (or the
result line), fetch logs and screenshots (as PNG), restore options.cfg.

It replaces the ports' old `tools/machw.py` flow over the classic-mac-hardware
MCP and LaunchAPPLServer (no 45 s client limit, no port 1984 lock).
Registered into ops.OPS on import.
"""

from __future__ import annotations

import contextlib
import ftplib
import os
import re
import subprocess
import time

from . import access, image, jobs, runs
from .ops import REACH, REQUIRED, OpError, Param, _has, _target, agent, op, reach
from .ops_projects import (PROJECT, _auto_update, _project, _rpath, crash_info, launch_project,
                           quit_app)

RESULT = re.compile(r"result=(\S+)")
OUT_SUFFIXES = (".png", ".bmp", ".log", ".csv", ".txt", ".mp4")


def hfs_ok(name: str) -> bool:
    return len(name.encode("mac_roman", "replace")) <= 31 and ":" not in name


def build_options(base_text: str, overrides: list[tuple[str, str]]) -> str:
    """options.cfg with `key=value` lines replaced or appended (LF endings:
    Retro68's stdio reads the file as it is)."""
    lines, keys = [], {}
    for line in base_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        key = line.split("=", 1)[0].strip()
        if line and not line.startswith(("#", ";")) and "=" in line:
            keys[key] = len(lines)
        lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
    for key, value in overrides:
        if key in keys:
            lines[keys[key]] = f"{key}={value}"
        else:
            keys[key] = len(lines)
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def parse_overrides(items) -> list[tuple[str, str]]:
    out = []
    for item in items or []:
        if "=" not in item:
            raise OpError(f"override {item!r}: expected KEY=VALUE")
        key, value = item.split("=", 1)
        out.append((key.strip(), value))
    return out


def options_base(p, binary: str) -> str | None:
    """The bundle's options.cfg: project field `options`, else
    `<build folder>/<app> Bundle/options.cfg`, else `<repo>/retro68/options.cfg`."""
    candidates = []
    if p.get("options"):
        candidates.append(p["options"] if os.path.isabs(p["options"])
                          else os.path.join(p.get("repo", ""), p["options"]))
    candidates.append(os.path.join(os.path.dirname(binary), f"{p['app']} Bundle", "options.cfg"))
    if p.get("repo"):
        candidates.append(os.path.join(p["repo"], "retro68", "options.cfg"))
    return next((c for c in candidates if os.path.isfile(c)), None)


def autotest_log(p) -> str:
    if p.get("autotest_log"):
        return p["autotest_log"]
    found = [name for name in p["logs"] if name.upper().endswith("AUTOTEST.LOG")]
    if not found:
        raise OpError(f"project {p['id']}: set autotest_log (e.g. S4AUTOTEST.log)")
    return found[0]


@contextlib.contextmanager
def _nothing():
    yield None


def _psns(a) -> list[str]:
    return [line.split()[0] for line in a.site("PS").splitlines() if line.strip()]


def _read_text(a, remote) -> str | None:
    try:
        data = a.get(remote)
    except ftplib.error_perm:
        return None
    return data.decode("mac_roman", "replace").replace("\r\n", "\n").replace("\r", "\n")


def _start_capture(t, path, seconds):
    from . import ops_video
    if t.get("video"):
        return ("macdbg", ops_video.video_start(t, path, source="capture"))
    device = os.environ.get("MACDBG_VIDEO_DEVICE", "/dev/video0")
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "v4l2", "-framerate", "30",
         "-video_size", "1024x768", "-i", device, "-t", str(seconds), "-an",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", path])
    return ("ffmpeg", proc)


def _stop_capture(t, capture):
    from . import ops_video
    kind, handle = capture
    if kind == "macdbg":
        return ops_video.stop_quietly(t)
    try:
        handle.wait(timeout=30)
    except subprocess.TimeoutExpired:
        handle.terminate()
    return {"file": handle.args[-1]}


def wait_for_app(t, psn, log_remote=None, max_wait=900.0, grace=30.0, progress=None) -> dict:
    """Polls until the process `psn` is gone. With log_remote, a `result=` line
    there also ends the wait: the app gets `grace` seconds to quit by itself,
    then the agent quits it. After max_wait the app is asked to quit too.
    Ten unanswered polls in a row count as a freeze."""
    say = progress or (lambda text: None)
    start, misses, result_at, last_check = time.time(), 0, None, 0.0
    out = {"end": "exited"}
    while True:
        now = time.time()
        try:
            with agent(t, probe=True) as a:
                a.root = ""
                alive = psn in _psns(a)
                if alive and log_remote and result_at is None and now - last_check >= 10:
                    last_check = now
                    text = _read_text(a, log_remote) or ""
                    if RESULT.search(text):
                        result_at = now
                        say("result line written; waiting for the app to quit")
                if alive and ((result_at and now - result_at > grace)
                              or (max_wait and now - start > max_wait)):
                    out["end"] = "quit by macdbg" if result_at else f"timeout after {int(max_wait)} s"
                    say(f"{out['end']}: asking the app to quit")
                    out["quit_via"] = quit_app(a, psn)
                    for _ in range(15):
                        time.sleep(1)
                        if psn not in _psns(a):
                            break
                    else:
                        out["still_running"] = True
                    break
            misses = 0
            if not alive:
                break
        except (OSError, ftplib.Error, EOFError):
            misses += 1
            say(f"agent not answering ({misses})")
            if misses >= 10:
                out["end"] = "freeze (agent unreachable)"
                a = t["agent"]
                out["reach"] = reach(a.get("host", t["host"]), a.get("port", 2121))
                say(f"{out['reach']}: {REACH[out['reach']]}")
                break
        time.sleep(3)
    out["seconds"] = round(time.time() - start)
    return out


def run_autotest(t, p, script, binary, *args, **kwargs) -> dict:
    """_run_autotest with the Mac reserved meanwhile (the ports' tools/machw.py
    calls this without a job)."""
    with access.using(t, f"autotest {os.path.basename(script)}"):
        return _run_autotest(t, p, script, binary, *args, **kwargs)


def _run_autotest(t, p, script, binary, overrides=(), out_dir=None, max_wait=900.0,
                  capture=0, sync=True, progress=None, record=None) -> dict:
    """One scripted run; returns the summary (also stored in a run record)."""
    say = progress or (lambda text: None)
    base = p.get("repo")
    script_name = os.path.basename(script)
    if not hfs_ok(script_name):
        raise OpError(f"script name {script_name!r} must fit HFS (31 characters, no ':')")
    log_name = autotest_log(p)
    options_path = options_base(p, binary)
    base_text = ""
    if options_path:
        with open(options_path, encoding="latin-1") as handle:
            base_text = handle.read()
    options = build_options(base_text, [("autotest", script_name), *overrides])
    with open(script, encoding="latin-1") as handle:
        script_text = "".join(line.rstrip("\r\n") + "\n" for line in handle)
    outputs = list(dict.fromkeys([*p["logs"], log_name, *p.get("outputs", [])]))

    from . import ops_video
    record_mode, recording = record, False
    record = runs.new_run(t, "autotest", binary, base=base, project=p["id"], script=script_name,
                          overrides=[f"{k}={v}" for k, v in overrides])
    out_dir = os.path.abspath(out_dir or runs.artifact_dir(record["id"], base))
    os.makedirs(out_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(OUT_SUFFIXES):
            os.remove(os.path.join(out_dir, name))

    summary = {"run": record["id"], "project": p["id"], "target": t["id"], "script": script_name,
               "out": out_dir, "uploaded": []}
    capture_handle = None
    try:
        with agent(t) as a:
            a.root = ""
            listing = {e.name: e for e in a.list(p["mac_dir"])}
            stale = [n for n in outputs if n in listing]
            stale += [n for n in listing if n.lower().endswith(".bmp")]
            for name in stale:
                a.delete(_rpath(p, name))
            if stale:
                say(f"deleted old outputs: {', '.join(stale)}")
            if sync:
                folder = os.path.dirname(binary)
                for rel in p.get("sync", []):
                    local = rel if os.path.isabs(rel) else os.path.join(folder, rel)
                    if not os.path.isfile(local):
                        continue
                    name = os.path.basename(local)
                    entry = listing.get(name)
                    if entry and entry.size == os.path.getsize(local):
                        continue
                    say(f"uploading {name} ({os.path.getsize(local)} bytes)")
                    a.put(open(local, "rb").read(), _rpath(p, name))
                    summary["uploaded"].append(name)
            a.put(options.encode("latin-1"), _rpath(p, "options.cfg"))
            a.put(script_text.encode("latin-1"), _rpath(p, script_name))
        if capture:
            capture_handle = _start_capture(t, os.path.join(out_dir, "capture.mp4"), capture)
        if record_mode:
            ops_video.video_start(t, os.path.join(out_dir, "video.mp4"), record_mode)
            recording = True
        _, psn = launch_project(t, p, binary, "agent", keep_logs=True)
        say(f"launched {p['app']} (psn {psn})")
        runs.update(record["id"], base, psn=psn)
        summary.update(wait_for_app(t, psn, _rpath(p, log_name), max_wait, progress=say))
        frozen = summary["end"].startswith("freeze")
        if frozen and (p.get("auto_power_cycle") or t.get("power", {}).get("auto")):
            from . import ops_test
            summary["power_cycle"] = ops_test.power_cycle(t, progress=say)
            frozen = not summary["power_cycle"].get("agent_back")
        crash = {} if frozen else crash_info(t, psn)
        if crash.get("debug_state") == "crashed":
            summary["crash"] = crash

        fetched, shots = {}, []
        with (agent(t) if not frozen else _nothing()) as a:
            listing = {}
            if a is not None:
                a.root = ""
                listing = {e.name: e for e in a.list(p["mac_dir"])}
            for name in outputs:
                if name not in listing:
                    continue
                local = os.path.join(out_dir, name.replace("/", "_"))
                fetched[name] = a.get(_rpath(p, name), local)
            for name in sorted(n for n in listing if n.lower().endswith(".bmp")):
                local = os.path.join(out_dir, name)
                a.get(_rpath(p, name), local)
                png = local[:-4] + ".png"
                try:
                    image.bmp_to_png(local, png)
                    os.remove(local)
                    shots.append(png)
                except ValueError as error:
                    say(f"{name}: {error}; kept as BMP")
                    shots.append(local)
        summary["fetched"] = fetched
        summary["shots"] = shots
    finally:
        if capture_handle:
            summary["capture"] = _stop_capture(t, capture_handle)
        if recording:
            summary["video"] = ops_video.stop_quietly(t, say, project=p["id"], run=record["id"], script=script_name)
        try:
            with agent(t) as a:
                a.root = ""
                if options_path:
                    a.put(base_text.encode("latin-1"), _rpath(p, "options.cfg"))
                else:
                    a.delete(_rpath(p, "options.cfg"))
        except (OSError, ftplib.Error, EOFError) as error:
            summary["options_restore_error"] = str(error)

    log_path = os.path.join(out_dir, log_name)
    if summary["end"].startswith("freeze") and not summary.get("power_cycle", {}).get("agent_back"):
        summary["result"] = "freeze"
    elif os.path.isfile(log_path):
        with open(log_path, encoding="mac_roman", errors="replace") as handle:
            log = handle.read().replace("\r\n", "\n").replace("\r", "\n")
        match = None
        for match in RESULT.finditer(log):
            pass
        summary["result"] = match.group(1) if match else "no result line"
        summary["log_tail"] = log[-3000:]
    else:
        summary["result"] = f"no {log_name} (the app did not start the script: crash or old build?)"
    summary["ok"] = summary["result"] == "pass"
    artifacts = [os.path.join(out_dir, n.replace("/", "_")) for n in summary.get("fetched", {})]
    runs.update(record["id"], base, result="pass" if summary["ok"] else "fail",
                autotest=summary["result"], end=summary.get("end"), seconds=summary.get("seconds"),
                ended=time.strftime("%Y-%m-%dT%H:%M:%S"), crash=summary.get("crash"), video=summary.get("video"),
                artifacts=artifacts + summary.get("shots", []))
    return summary


@op("test", "Run one of the port's in-app autotest scripts on its Mac: upload the script and an "
    "options.cfg naming it (autotest=<file>, plus overrides) into mac_dir, delete old logs and "
    "screenshots, upload + launch the build, wait until the app quits (or wrote result= and "
    "lingers), fetch logs, the autotest log and every <shot>.bmp as PNG, restore options.cfg. "
    "ok=true only for result=pass. Background job; results in the run record.",
    project=PROJECT, script=Param(str, REQUIRED, "local script file (name max. 31 characters)"),
    overrides=Param(list, None, "extra options.cfg entries KEY=VALUE, e.g. skip_intros=1"),
    out=Param(str, None, "local output folder (default: the run's folder .macdbg/runs/<id>/)"),
    binary=Param(str, None, "override the project's build"),
    target=Param(str, None, "override the project's target"),
    max_wait=Param(float, 900.0, "seconds the app may run before it counts as hung"),
    capture=Param(int, 0, "record the screen in parallel for N seconds (target 'video' or /dev/video0)"),
    record=Param(str, None, "record the run into video.mp4: doc (up to 30 pictures/s + sound) or bench (few "
                 "pictures, at most 0.5 percent of the time)", ["doc", "bench"]),
    sync=Param(bool, True, "upload the project's `sync` files whose size differs"),
    wait=Param(float, 0.0, "seconds to block for the job"))
def op_project_autotest(project=None, script="", overrides=None, out=None, binary=None, target=None,
                        max_wait=900.0, capture=0, record=None, sync=True, wait=0.0):
    p = _project(project)
    t = _target(target or p["target"])
    if not _has(t, "agent"):
        raise OpError(f"project_autotest needs MacDbgAgent on {t['id']}")
    binary = os.path.abspath(binary or p.get("build") or "")
    if not os.path.isfile(binary):
        raise OpError(f"build not found: {binary} (build first or pass binary)")
    script = os.path.abspath(script)
    if not os.path.isfile(script):
        raise OpError(f"script not found: {script}")
    note = _auto_update(t)  # before the job: the job itself would block it
    job = jobs.start("project_autotest", t["id"], run_autotest, t, p, script, binary,
                     parse_overrides(overrides), out, max_wait, capture, sync, record=record)
    if wait:
        jobs.wait(job.id, wait)
    return {"agent_update": note, "job": job.as_dict()}


def run_and_fetch(t, p, binary, fetch=(), out_dir=".", max_wait=300.0, app=None, progress=None) -> dict:
    """Runs another app (a probe/test tool) from the project's Mac folder and
    fetches the files it writes there; .bmp pictures also as PNG."""
    q = dict(p, app=app or os.path.splitext(os.path.basename(binary))[0][:31])
    with agent(t) as a:
        a.root = ""
        for name in fetch:
            try:
                a.delete(_rpath(q, name))
            except ftplib.error_perm:
                pass
    _, psn = launch_project(t, q, binary, "agent", keep_logs=True)
    out = wait_for_app(t, psn, None, max_wait, progress=progress)
    os.makedirs(out_dir, exist_ok=True)
    out["fetched"] = {}
    with agent(t) as a:
        a.root = ""
        for name in fetch:
            local = os.path.join(out_dir, name)
            try:
                out["fetched"][name] = a.get(_rpath(q, name), local)
            except ftplib.error_perm:
                out["fetched"][name] = None
                continue
            if name.lower().endswith(".bmp"):
                try:
                    image.bmp_to_png(local, local[:-4] + ".png")
                except ValueError:
                    pass
    return out

