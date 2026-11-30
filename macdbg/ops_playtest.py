"""Playtest copies: build a port and put it, together with its game data, into
a folder of its own on the Mac (one per port, apart from the development
folder mac_dir the autotests and project_run use), so it can be played there
by hand. Registered into ops.OPS on import."""

from __future__ import annotations

import ftplib
import os
import posixpath
import subprocess
import time

from . import config, jobs
from .ops import OpError, Param, _has, _target, agent, op
from .ops_projects import PROJECT, _app_psns, _auto_update, _project, quit_app

# Files of a data bundle that never go to the Mac: the app itself (it is
# uploaded as MacBinary separately) and build bookkeeping.
SKIP_SUFFIXES = (".bin", ".APPL")
BUILD_INFO = "Playtest-Build.txt"


def hfs_name(name: str) -> str:
    """The name a file gets on HFS (31 bytes at most): longer names keep their
    start and extension (<= 4 characters after the dot) with '#' and 4 hex
    digits of the FNV-1a hash of the lower-cased name in between. The ports'
    platform layer (HfsName) computes the same, so the game finds the file
    under its Windows name."""
    raw = name.encode("latin-1", "replace")
    if len(raw) <= 31:
        return name
    dot = raw.rfind(b".")
    extension = raw[dot:] if dot >= 0 and len(raw) - dot <= 5 else b""
    value = 0x811C9DC5
    for byte in raw:
        if 0x41 <= byte <= 0x5A:
            byte += 0x20
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    keep = 31 - 5 - len(extension)
    return (raw[:keep] + b"#%04X" % (value & 0xFFFF) + extension).decode("latin-1")


def _hfs_folder_name(text: str) -> str:
    return text.replace(":", "-").replace("/", "-")[:31].strip()


def playtest_dir(p) -> str:
    """The project's playtest folder: field playtest_dir, else
    /<volume of mac_dir>/Playtest/<project name>."""
    if p.get("playtest_dir"):
        return p["playtest_dir"].rstrip("/")
    if not p.get("mac_dir"):
        raise OpError(f"project {p['id']}: neither playtest_dir nor mac_dir set "
                      f"(project_edit --name {p['id']} --playtest-dir '/Volume/Playtest/Name')")
    volume = [part for part in p["mac_dir"].split("/") if part][0]
    return f"/{volume}/Playtest/{_hfs_folder_name(p.get('name') or p['id'])}"


def data_dir(p, binary: str) -> str | None:
    """Folder with the port's game data: field data (relative to the build
    folder), else '<app> Bundle' next to the build."""
    folder = os.path.dirname(binary)
    rel = p.get("data") or f"{p['app']} Bundle"
    path = rel if os.path.isabs(rel) else os.path.join(folder, rel)
    return path if os.path.isdir(path) else None


def build_command(p, binary: str) -> tuple[list[str] | str, str]:
    """(command, cwd): field build_cmd (shell, run in the repo), else
    `cmake --build <build folder>` when that folder is a CMake build."""
    if p.get("build_cmd"):
        return p["build_cmd"], p.get("repo") or os.path.dirname(binary)
    folder = os.path.dirname(binary)
    if os.path.isfile(os.path.join(folder, "CMakeCache.txt")):
        return ["cmake", "--build", folder, f"-j{os.cpu_count() or 2}"], folder
    raise OpError(f"project {p['id']}: no build_cmd and {folder} is no CMake build folder "
                  f"(project_edit --name {p['id']} --build-cmd '...', or build=false)")


def _git(repo, *args) -> str:
    try:
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                              timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def build_info(p, binary) -> str:
    repo = p.get("repo") or os.path.dirname(binary)
    commit = _git(repo, "rev-parse", "--short", "HEAD") or "?"
    dirty = " (uncommitted changes)" if _git(repo, "status", "--porcelain", "--untracked-files=no") else ""
    subject = _git(repo, "log", "-1", "--format=%s")
    built = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(binary)))
    return (f"{p.get('name', p['id'])} playtest build\r"
            f"commit {commit}{dirty}\r{subject}\r"
            f"built {built}, copied {time.strftime('%Y-%m-%d %H:%M')}\r")


def run_build(p, binary, progress=None) -> dict:
    command, cwd = build_command(p, binary)
    say = progress or (lambda text: None)
    say(f"building: {command if isinstance(command, str) else ' '.join(command)}")
    start = time.time()
    proc = subprocess.run(command, cwd=cwd, shell=isinstance(command, str), capture_output=True,
                          text=True, errors="replace", timeout=3600)
    output = (proc.stdout + proc.stderr)[-4000:]
    if proc.returncode != 0:
        raise OpError(f"build failed (exit {proc.returncode}):\n{output}")
    if not os.path.isfile(binary):
        raise OpError(f"build finished but {binary} is missing")
    say(f"build ok ({round(time.time() - start)}s)")
    return {"seconds": round(time.time() - start), "tail": output[-800:]}


def _listing(a, remote) -> dict | None:
    try:
        return {e.name: e for e in a.list(remote)}
    except ftplib.error_perm:
        return None


def upload_tree(a, local, remote, skip_top=(), keep=(), dry_run=False, progress=None) -> dict:
    """Uploads a local folder into `remote` (HFS short names for long ones);
    skips files whose remote size already matches and, in `keep`, files that
    exist on the Mac at all (the playtester's settings and saves)."""
    say = progress or (lambda text: None)
    sent, skipped, kept, total, renamed = [], 0, [], 0, 0
    for base, dirs, names in os.walk(local, followlinks=True):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rel = os.path.relpath(base, local)
        rel = "" if rel == "." else rel.replace(os.sep, "/")
        rdir = remote + ("/" + "/".join(hfs_name(x) for x in rel.split("/")) if rel else "")
        existing = _listing(a, rdir)
        if existing is None:
            if not dry_run:
                a.mkdir(rdir)
            existing = {}
        for name in sorted(names):
            if name.startswith(".") or (not rel and name in skip_top):
                continue
            path = os.path.join(base, name)
            size = os.path.getsize(path)
            short = hfs_name(name)
            renamed += short != name
            entry = existing.get(short)
            relname = f"{rel}/{name}" if rel else name
            if entry and (relname in keep or short in keep):
                kept.append(relname)
                continue
            if entry and entry.size == size:
                skipped += 1
                continue
            if not dry_run:
                a.put(path, posixpath.join(rdir, short))
            sent.append(relname)
            total += size
            say(f"put {relname} ({size} bytes)")
    return {"uploaded": len(sent), "bytes": total, "unchanged": skipped, "kept": kept,
            "hfs_short_names": renamed, "files": sent[:100]}


def playtest_deploy(t, p, binary, build=True, data=True, launch=False, dry_run=False,
                    progress=None) -> dict:
    say = progress or (lambda text: None)
    folder = playtest_dir(p)
    out = {"project": p["id"], "target": t["id"], "folder": folder}
    if build:
        out["build"] = run_build(p, binary, progress=say)
    if not os.path.isfile(binary):
        raise OpError(f"build not found: {binary}")
    bundle = data_dir(p, binary) if data else None
    if data and not bundle:
        out["data"] = (f"no data folder ({p.get('data') or p['app'] + ' Bundle'} next to the build); "
                       "set the project's data field")
    with agent(t) as a:
        a.root = ""
        running = _app_psns(a, p["app"])
        if running and not dry_run:
            say(f"quitting running {p['app']} ({', '.join(running)})")
            for psn in running:
                quit_app(a, psn)
            for _ in range(20):
                time.sleep(1)
                if not _app_psns(a, p["app"]):
                    break
            else:
                raise OpError(f"{p['app']} is still running; quit it on the Mac first")
        if not dry_run:
            a.mkdir(folder)
        if bundle:
            say(f"game data {bundle} -> {folder}")
            skip = {p["app"], *(f"{p['app']}{s}" for s in SKIP_SUFFIXES)}
            out["data"] = upload_tree(a, bundle, folder, skip_top=skip,
                                      keep=set(p.get("playtest_keep", [])), dry_run=dry_run,
                                      progress=say)
        app = posixpath.join(folder, p["app"])
        if not dry_run:
            with open(binary, "rb") as handle:
                a.put(handle.read(), app, fork="MACB")
            a.put(build_info(p, binary).encode("mac_roman", "replace"),
                  posixpath.join(folder, BUILD_INFO))
            try:
                a.site(f"SETTYPE {posixpath.join(folder, BUILD_INFO)} TEXT ttxt")
            except ftplib.error_perm:
                pass
        say(f"app -> {app}")
        out["app"] = app
        out["build_info"] = build_info(p, binary).replace("\r", "\n").strip()
        if launch and not dry_run:
            out["psn"] = a.site(f"LAUNCH {app}").split()[-1]
            say(f"launched {app} (psn {out['psn']})")
    out["dry_run"] = dry_run
    return out


@op("projects", "Playtest copy: build the port (project field build_cmd, else cmake --build of "
    "the build folder), then copy the app and its game data (field data, default '<app> Bundle' "
    "next to the build) into a folder of its own on the Mac (field playtest_dir, default "
    "/<volume>/Playtest/<project name>), apart from the development folder. Data files whose "
    "size already matches are skipped (resumable); files named in playtest_keep (settings, "
    "saves) are never overwritten once on the Mac. Writes Playtest-Build.txt (commit, date). "
    "Background job.",
    project=PROJECT, target=Param(str, None, "override the project's target"),
    build=Param(bool, True, "compile first"), data=Param(bool, True, "copy the game data"),
    launch=Param(bool, False, "start the copy afterwards"),
    binary=Param(str, None, "override the project's build"),
    dry_run=Param(bool, False, "only report what would be copied (still builds)"),
    wait=Param(float, 0.0, "seconds to block for the job"))
def op_project_playtest(project=None, target=None, build=True, data=True, launch=False,
                        binary=None, dry_run=False, wait=0.0):
    p = _project(project, need_mac_dir=False)
    t = _target(target or p["target"])
    if not _has(t, "agent"):
        raise OpError(f"project_playtest needs MacDbgAgent on {t['id']}")
    binary = os.path.abspath(binary or p.get("build") or "")
    if not binary or (not build and not os.path.isfile(binary)):
        raise OpError(f"build not found: {binary} (set the project's build or pass binary)")
    playtest_dir(p)  # fail early without a folder
    if build:
        build_command(p, binary)
    note = _auto_update(t)  # before the job: the job itself would block it
    job = jobs.start("project_playtest", t["id"], playtest_deploy, t, p, binary, build, data,
                     launch, dry_run)
    if wait:
        jobs.wait(job.id, wait)
    return {"agent_update": note, "folder": playtest_dir(p), "job": job.as_dict()}
