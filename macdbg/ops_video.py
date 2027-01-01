"""Recording the Mac's screen and sound, and importing the videos into chats
and milestone docs. Registered into ops.OPS on import.

Two sources:
- capture: a capture card on this host (target field `video`). Costs the Mac
  nothing.
- agent: MacDbgAgent (`SITE VIDEO`), with the pictures and sound of ports that
  call MDB_Frame/MDB_Audio, else by reading the screen.
Two modes: doc (up to 30 pictures/s, sound) and bench (few pictures, at most
0.5 % of the time, no network during the run).

What records runs as a process of its own and is noted in a file, so a
recording outlives the CLI call or MCP server that started it."""

from __future__ import annotations

import base64
import ftplib
import glob
import json
import os
import re
import signal
import subprocess
import sys
import time

from . import access, config, jobs, runs, video
from . import ops_debug as dbg
from .ops import REQUIRED, TARGET, Image, OpError, Param, _has, agent, op

PACKAGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODES = ["doc", "bench"]
DEFAULTS = {"doc": {"fps": 30.0, "budget": 30.0, "play": 30}, "bench": {"fps": 2.0, "budget": 0.5, "play": 10}}


# ----------------------------------------------------------------------------------
# recordings in progress
# ----------------------------------------------------------------------------------

def _state_path(t) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(config.TARGETS_PATH)), "recordings", f"{t['id']}.json")


def active(t) -> dict | None:
    try:
        with open(_state_path(t), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _save(t, rec: dict):
    os.makedirs(os.path.dirname(_state_path(t)), exist_ok=True)
    with open(_state_path(t), "w", encoding="utf-8") as handle:
        json.dump(rec, handle, indent=2)


def _started_at(pid: int) -> str | None:
    """Start time of a process: a pid alone may belong to another one by now."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as handle:
            fields = handle.read().rsplit(")", 1)[1].split()
        return None if fields[0] == "Z" else fields[19]
    except (OSError, IndexError):
        return None


def _spawn(command: list[str], log: str) -> dict:
    with open(log, "wb") as handle:
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=handle, stderr=handle,
                                start_new_session=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                    [PACKAGE, *filter(None, [os.environ.get("PYTHONPATH")])])})
    return {"pid": proc.pid, "born": _started_at(proc.pid), "log": log}


def _runs(proc: dict) -> bool:
    try:
        os.waitpid(proc["pid"], os.WNOHANG)
    except ChildProcessError:
        pass
    return proc["born"] is not None and _started_at(proc["pid"]) == proc["born"]


def _end(proc: dict, sig=None, patience: float = 15.0) -> bool:
    """Waits for the process to end, after `sig` if given; kills it when it does not."""
    if sig and _runs(proc):
        os.kill(proc["pid"], sig)
    deadline = time.time() + patience
    while _runs(proc):
        if time.time() > deadline:
            os.kill(proc["pid"], signal.SIGKILL)
            return False
        time.sleep(0.1)
    return True


def _tail(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()[-500:].strip()
    except OSError:
        return ""


def _forget(t, rec: dict):
    for path in (_state_path(t), *(rec[k]["log"] for k in ("worker", "sound") if rec.get(k))):
        if os.path.exists(path):
            os.remove(path)


# ----------------------------------------------------------------------------------
# start and stop
# ----------------------------------------------------------------------------------

def video_start(t, local: str, mode: str = "doc", source: str = "auto", fps: float | None = None,
                scale: int = 0, budget: float | None = None, audio: bool = True, memory_mb: int = 0) -> dict:
    video.need_ffmpeg()
    if mode not in MODES:
        raise OpError(f"mode {mode!r}: doc or bench")
    if active(t):
        raise OpError(f"video already recording on {t['id']} (video_stop ends it)")
    cfg = t.get("video")
    if source == "auto":
        source = "capture" if cfg else "agent"
    if source == "capture" and not cfg:
        raise OpError(f"target {t['id']} has no 'video' entry "
                      "(e.g. {\"input\": [\"-f\", \"v4l2\", \"-i\", \"/dev/video0\"]})")
    if source == "agent" and not _has(t, "agent"):
        raise OpError(f"target {t['id']} has no agent and no 'video' entry: nothing can record it")
    fps = fps or DEFAULTS[mode]["fps"]
    budget = budget or DEFAULTS[mode]["budget"]
    local = os.path.abspath(local)
    os.makedirs(os.path.dirname(local), exist_ok=True)
    base = os.path.splitext(local)[0]
    rec = {"target": t["id"], "file": local, "mode": mode, "source": source, "fps": fps, "started": time.time()}
    line_in = (cfg or {}).get("audio") or t.get("audio")

    if source == "capture":
        command = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *cfg["input"]]
        if audio and line_in:
            command += line_in
        command += cfg.get("output", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p"])
        rec["worker"] = _spawn([*command, local], base + ".log")
        time.sleep(1.0)
        if not _runs(rec["worker"]):
            text = _tail(rec["worker"]["log"])
            _forget(t, rec)
            raise OpError("ffmpeg ended: " + text)
        _save(t, rec)
        return {"recording": local, "mode": mode, "source": source, "sound": bool(audio and line_in)}

    rec["raw"] = base + ".mdr"
    with_sound = audio and mode == "doc"
    command = (f"VIDEO START mode={mode} fps100={round(fps * 100)} budget={max(1, round(budget * 10))} step={scale} "
               f"audio={int(with_sound)}" + (f" mem={memory_mb * 1024}" if memory_mb else ""))
    with agent(t) as a:
        try:
            reply = a.site(command)
        except ftplib.error_perm as error:
            if str(error).startswith("502"):
                raise OpError(f"the agent on {t['id']} cannot record yet (agent_update)") from None
            raise
    rec["started"] = time.time()
    if mode == "doc":
        rec["worker"] = _spawn([sys.executable, "-m", "macdbg.video_receiver", t["id"], rec["raw"],
                                *(["user"] if access.is_user() else [])], base + ".log")
        if with_sound and line_in:
            rec["line_in"] = base + "-line-in.wav"
            rec["sound"] = _spawn(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *line_in, rec["line_in"]],
                                  base + "-sound.log")
            rec["line_in_offset"] = time.time() - rec["started"]
    _save(t, rec)
    return {"recording": local, "mode": mode, "source": source, "agent": reply}


def _stats(reply: str) -> dict:
    return {k: int(v) if v.isdigit() else v for k, v in re.findall(r"(\w+)=(\S+)", reply)}


def recording_stop(t, progress=None) -> dict:
    """Ends the recording and brings everything to this host. What follows
    (finish) needs no Mac any more."""
    rec = active(t)
    if not rec:
        return {"recording": None}
    say = progress or (lambda text: None)
    rec["ended"] = time.time()
    if rec["source"] == "capture":
        _end(rec["worker"], signal.SIGINT)  # ffmpeg finishes the file cleanly
        _forget(t, rec)
        return rec
    try:
        with agent(t, probe=True) as a:
            rec["stats"] = _stats(a.site("VIDEO STOP"))
        if rec["mode"] == "bench":
            say(f"fetching {rec['stats'].get('pending', 0)} bytes")
            with agent(t) as a, open(rec["raw"], "wb") as out:
                a.ftp.retrbinary("SITE VIDEO STREAM", out.write)
    except (OSError, EOFError, ftplib.Error, access.MacInUse) as error:
        rec["error"] = f"{type(error).__name__}: {error}"  # a frozen Mac: what is here already still counts
    if rec.get("worker"):
        _end(rec["worker"], signal.SIGTERM if rec.get("error") else None, 120)
        rec["receiver"] = _tail(rec["worker"]["log"])
    if rec.get("sound"):
        _end(rec["sound"], signal.SIGINT)
    if not rec.get("error"):
        try:
            with agent(t) as a:
                a.site("VIDEO FREE")
        except (OSError, EOFError, ftplib.Error, access.MacInUse):
            pass
    _forget(t, rec)
    return rec


def finish(rec: dict, keep_raw: bool = False, progress=None, **about) -> dict:
    """Makes the MP4 and its description (<name>.json)."""
    if not rec.get("file"):
        return rec
    out = {"file": rec["file"], "mode": rec["mode"], "source": rec["source"], "target": rec["target"],
           "recorded": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(rec["started"]))}
    out.update({k: v for k, v in about.items() if v})
    if rec.get("error"):
        out["error"] = rec["error"]
    if rec["source"] == "capture":
        out["seconds"] = round(rec["ended"] - rec["started"], 1)
        out["bytes"] = os.path.getsize(rec["file"]) if os.path.exists(rec["file"]) else 0
        out["load_percent"] = 0.0
    else:
        stats = rec.get("stats", {})
        if not os.path.exists(rec["raw"]) or not os.path.getsize(rec["raw"]):
            raise OpError("nothing was recorded: " + (rec.get("error") or rec.get("receiver") or "no data"))
        try:
            out.update(video.convert(rec["raw"], rec["file"], DEFAULTS[rec["mode"]]["play"], rec.get("line_in"),
                                     rec.get("line_in_offset", 0.0), progress))
        except video.VideoError as error:
            raise OpError(f"{error} (raw recording kept: {rec['raw']})") from None
        if stats.get("elapsed_ms"):
            out["load_percent"] = round(stats["cost_us"] / stats["elapsed_ms"] / 10, 2)
            out["worst_ms"] = round(stats["worst_us"] / 1000, 1)
            out["dropped"] = stats["dropped"]
            if stats.get("full"):
                out["note"] = "the memory for the recording was full before the end (memory_mb, fps, scale)"
        if stats.get("audio_lost"):
            out["audio_lost_bytes"] = stats["audio_lost"]
        for path in (rec["raw"], rec.get("line_in")):
            if path and not keep_raw and os.path.exists(path):
                os.remove(path)
    with open(os.path.splitext(rec["file"])[0] + ".json", "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=2)
    return out


def video_stop(t, keep_raw: bool = False, progress=None, **about) -> dict:
    return finish(recording_stop(t, progress), keep_raw, progress, **about)


def stop_quietly(t, progress=None, **about) -> dict:
    """For runs that record on the side: a failed video never fails the run."""
    try:
        return video_stop(t, progress=progress, **about)
    except (OpError, video.VideoError, OSError) as error:
        return {"error": str(error)}


def _folder(repo=None) -> str:
    return os.path.join(runs.project_dir(repo or dbg._project_repo()), ".macdbg", "video")


def default_file(t, repo=None) -> str:
    return os.path.join(_folder(repo), f"{time.strftime('%Y%m%d-%H%M%S')}-{t['id']}.mp4")


@op("video", "Record the Mac's screen (and sound) into an MP4. mode doc: up to 30 pictures/s with sound, for "
    "documentation and playtests; bench: 2 pictures/s, no sound, kept in the Mac's RAM until video_stop and at "
    "most 0.5 percent of the time, for benchmarks. source capture = capture card on this host (target field 'video': "
    "ffmpeg input args, sound: field 'audio'), costs the Mac nothing; agent = MacDbgAgent, smooth and with sound "
    "for ports that call MDB_Frame/MDB_Audio, slow for others. Goes on until video_stop.",
    target=TARGET, local=Param(str, None, "output file (default: <project>/.macdbg/video/<time>-<target>.mp4)"),
    mode=Param(str, "doc", "doc or bench", MODES),
    source=Param(str, "auto", "auto = capture if the target has 'video', else agent", ["auto", "capture", "agent"]),
    fps=Param(float, None, "pictures per second at most (agent; default 30 doc, 2 bench)"),
    scale=Param(int, 0, "agent: every n-th pixel and line; 0 = 1 up to 400 pixels width, else 2"),
    budget=Param(float, None, "agent: percent of the Mac's time recording may take (default 30 doc, 0.5 bench)"),
    audio=Param(bool, True, "with sound (doc mode)"),
    memory_mb=Param(int, 0, "agent: RAM for the recording (default up to 4 doc, 16 bench)"))
def op_video_start(target=None, local=None, mode="doc", source="auto", fps=None, scale=0, budget=None,
                   audio=True, memory_mb=0):
    t = dbg.dbg_target(target)
    return video_start(t, local or default_file(t), mode, source, fps, scale, budget, audio, memory_mb)


@op("video", "Stop the recording; a background job then makes the MP4 (job_wait). Its result names the file, "
    "the pictures per second reached and load_percent, the share of the Mac's time taking the pictures took (sending them in doc mode comes on top).",
    target=TARGET, keep_raw=Param(bool, False, "keep the raw recording (.mdr)"),
    wait=Param(float, 20.0, "seconds to block for the job"))
def op_video_stop(target=None, keep_raw=False, wait=20.0):
    t = dbg.dbg_target(target)
    rec = recording_stop(t)
    if not rec.get("file"):
        return rec
    job = jobs.start("video", "", finish, rec, keep_raw)  # no target: the Mac is free again
    if wait:
        jobs.wait(job.id, wait)
    return {"file": rec["file"], "job": job.as_dict()}


@op("video", "Recordings of the project, newest first, and what records right now.",
    project=Param(str, None, "project id (default: the current one)"), limit=Param(int, 20, "how many"))
def op_video_list(project=None, limit=20):
    repo = config.project(project).get("repo") if project else None
    root = os.path.dirname(_folder(repo))
    found = []
    for path in glob.glob(os.path.join(root, "video", "*.json")) + glob.glob(os.path.join(root, "runs", "*", "*.json")):
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("recorded") and os.path.exists(data.get("file", "")):
            found.append(data)
    found.sort(key=lambda d: d["recorded"], reverse=True)
    running = [r for r in map(active, config.all_targets().values()) if r]
    return {"recording_now": [{k: r[k] for k in ("target", "file", "mode", "source")} for r in running],
            "recordings": found[:limit]}


# ----------------------------------------------------------------------------------
# import
# ----------------------------------------------------------------------------------

def _slug(text: str) -> str:
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.lower().replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60]


INDEX_HEAD = "# Videos\n\nImported with `macdbg video_import`.\n"


@op("video", "Import a video for a chat or a milestone: a recording (default: the newest) or any video file, "
    "e.g. one filmed with a phone. use=chat: MP4 of at most 10 MB plus a contact sheet (PNG with 12 pictures, "
    "returned as an image, since Claude cannot play videos), both in .macdbg/video/chat/. use=milestone: MP4 of "
    "at most 25 MB plus a preview picture in <repo>/docs/media/<milestone>/, an entry in docs/media/README.md "
    "and the Markdown for the milestone doc; nothing is committed.",
    use=Param(str, REQUIRED, "chat or milestone", ["chat", "milestone"]),
    source=Param(str, None, "video file (default: newest recording of the project)"),
    title=Param(str, None, "what it shows (required for a milestone)"),
    milestone=Param(str, None, "milestone, e.g. M7 (required for a milestone)"),
    start=Param(float, 0.0, "cut: from second"), end=Param(float, None, "cut: to second"),
    max_mb=Param(float, None, "size limit in MB (default 10 chat, 25 milestone)"),
    project=Param(str, None, "project id (default: the current one)"))
def op_video_import(use="", source=None, title=None, milestone=None, start=0.0, end=None, max_mb=None, project=None):
    repo = runs.project_dir(config.project(project).get("repo") if project else dbg._project_repo())
    if not source:
        newest = op_video_list(project, 1)["recordings"]
        if not newest:
            raise OpError("no recording in this project: pass source")
        source = newest[0]["file"]
    source = os.path.abspath(source)
    if not os.path.isfile(source):
        raise OpError(f"no such file: {source}")
    about = {}
    try:
        with open(os.path.splitext(source)[0] + ".json", encoding="utf-8") as handle:
            about = json.load(handle)
    except (OSError, ValueError):
        pass
    stem = os.path.splitext(os.path.basename(source))[0]
    try:
        if use == "chat":
            base = os.path.join(repo, ".macdbg", "video", "chat", _slug(title or "") or stem)
            out = video.export(source, base + ".mp4", start, end, max_mb or 10.0)
            out["sheet"] = video.sheet(out["file"], base + ".png")
            with open(out["sheet"], "rb") as handle:
                return Image(out, png_base64=base64.b64encode(handle.read()).decode())
        if not title or not milestone or not _slug(title) or not _slug(milestone):
            raise OpError("a milestone video needs milestone and title")
        day = (about.get("recorded") or time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(source))))[:10]
        media = os.path.join(repo, "docs", "media")
        name = f"{day}-{_slug(title)}"
        base = os.path.join(media, _slug(milestone), name)
        if os.path.exists(base + ".mp4"):
            raise OpError(f"{base}.mp4 exists already: choose another title")
        out = video.export(source, base + ".mp4", start, end, max_mb or 25.0)
        out["preview"] = video.still(out["file"], base + ".jpg", out["seconds"] / 3)
    except video.VideoError as error:
        raise OpError(str(error)) from None
    rel = f"{_slug(milestone)}/{name}"
    facts = [day, f"{out['seconds']:.0f} s"]
    if about.get("target"):
        known = config.all_targets().get(about["target"], {})
        facts.append(known.get("name", about["target"]))
    if about.get("mode"):
        facts.append(f"{about['mode']} mode")
    index = os.path.join(media, "README.md")
    text = INDEX_HEAD
    if os.path.exists(index):
        with open(index, encoding="utf-8") as handle:
            text = handle.read()
    with open(index, "w", encoding="utf-8") as handle:
        handle.write(text.rstrip("\n") + f"\n\n## {milestone}: {title}\n\n[![{title}]({rel}.jpg)]({rel}.mp4)\n\n"
                     + ", ".join(facts) + "\n")
    out["index"] = index
    out["markdown"] = f"[![{title}](media/{rel}.jpg)](media/{rel}.mp4)"
    out["markdown_for"] = "files in docs/"
    return out
