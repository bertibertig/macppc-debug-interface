"""Playtest copies: build a port and put it, together with its game data, into
a folder of its own on the Mac (one per port, apart from the development
folder mac_dir the autotests and project_run use), so it can be played there
by hand. Registered into ops.OPS on import."""

from __future__ import annotations

import fnmatch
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


LIST_NAME = "macdbg-playtest.txt"


def read_patterns(p) -> tuple[list[str], str | None]:
    """The port's list of playtest data: field playtest_files (a list of
    patterns, or a file relative to the repo), else <repo>/macdbg-playtest.txt.
    One pattern per line, '#' comments, '!' excludes; no list = everything."""
    spec = p.get("playtest_files")
    if isinstance(spec, list):
        return spec, None
    path = spec or LIST_NAME
    if not os.path.isabs(path):
        path = os.path.join(p.get("repo") or "", path)
    if not os.path.isfile(path):
        if spec:
            raise OpError(f"playtest list not found: {path}")
        return [], None
    with open(path, encoding="utf-8") as handle:
        return handle.read().splitlines(), path


def _matches(pattern: str, rel: str) -> bool:
    pattern = pattern.strip().lstrip("/")
    if pattern.endswith("/"):
        return rel.lower().startswith(pattern.lower())
    return fnmatch.fnmatch(rel.lower(), pattern.lower())


def selected(rel: str, patterns: list[str]) -> bool:
    """Include lines (if any) choose, '!' lines then drop; case-insensitive
    like HFS and the games' Windows file names."""
    lines = [x.split(" #")[0].strip() for x in patterns]
    lines = [x for x in lines if x and not x.startswith("#")]
    includes = [x for x in lines if not x.startswith("!")]
    if includes and not any(_matches(x, rel) for x in includes):
        return False
    return not any(_matches(x[1:], rel) for x in lines if x.startswith("!"))


def collect(sources: list[str], patterns=(), skip_top=()) -> dict[str, str]:
    """relative path -> local file over several data roots; a later root wins
    (the build bundle with generated files over the original game folder)."""
    files: dict[str, str] = {}
    for root in sources:
        for base, dirs, names in os.walk(root, followlinks=True):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            rel = os.path.relpath(base, root)
            rel = "" if rel == "." else rel.replace(os.sep, "/")
            if rel and not [n for n in names if not n.startswith(".")] and not dirs \
                    and (not patterns or selected(rel + "/", patterns)):
                files.setdefault(rel + "/", "")  # empty folder (Save/): created on the Mac
            for name in names:
                if name.startswith(".") or (not rel and name in skip_top):
                    continue
                relname = f"{rel}/{name}" if rel else name
                if patterns and not selected(relname, patterns):
                    continue
                # same file under another case in an earlier root: replace it
                for other in [k for k in files if k.lower() == relname.lower() and k != relname]:
                    del files[other]
                files[relname] = os.path.join(base, name)
    return dict(sorted(files.items()))


def upload_tree(a, files: dict[str, str], remote, keep=(), dry_run=False, progress=None) -> dict:
    """Uploads {relative path: local file} into `remote` (HFS short names for
    long ones); skips files whose remote size already matches and, in `keep`,
    files that exist on the Mac at all (the playtester's settings and saves)."""
    say = progress or (lambda text: None)
    sent, skipped, kept, total, renamed = [], 0, [], 0, 0
    listings: dict[str, dict] = {}
    for relname, path in files.items():
        rel, name = posixpath.split(relname)
        rdir = remote + ("/" + "/".join(hfs_name(x) for x in rel.split("/")) if rel else "")
        if not name:  # empty folder
            if rdir not in listings and _listing(a, rdir) is None and not dry_run:
                a.mkdir(rdir)
            listings.setdefault(rdir, {})
            continue
        if rdir not in listings:
            existing = _listing(a, rdir)
            if existing is None:
                if not dry_run:
                    a.mkdir(rdir)
                existing = {}
            listings[rdir] = existing
        size = os.path.getsize(path)
        short = hfs_name(name)
        renamed += short != name
        entry = listings[rdir].get(short)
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
            "hfs_short_names": renamed, "selected": len([x for x in files.values() if x]),
            "selected_bytes": sum(os.path.getsize(x) for x in files.values() if x),
            "files": sent[:100]}


def playtest_deploy(t, p, binary, build=True, data=True, launch=False, dry_run=False,
                    progress=None) -> dict:
    say = progress or (lambda text: None)
    folder = playtest_dir(p)
    out = {"project": p["id"], "target": t["id"], "folder": folder}
    if build:
        out["build"] = run_build(p, binary, progress=say)
    if not os.path.isfile(binary):
        raise OpError(f"build not found: {binary}")
    sources = []
    if data:
        game = p.get("game_dir")
        if game and not os.path.isdir(game):
            raise OpError(f"game_dir not found: {game}")
        bundle = data_dir(p, binary)
        sources = [x for x in (game, bundle) if x]
        if not sources:
            out["data"] = (f"no data: neither game_dir nor {p.get('data') or p['app'] + ' Bundle'} "
                           "next to the build (project_edit --game-dir ...)")
    patterns, list_path = read_patterns(p) if sources else ([], None)
    if sources:
        out["data_sources"] = sources
        out["list"] = list_path or ("project field" if patterns else "none (everything)")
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
        if sources:
            skip = {p["app"], *(f"{p['app']}{s}" for s in SKIP_SUFFIXES)}
            files = collect(sources, patterns, skip_top=skip)
            say(f"game data: {len(files)} files from {', '.join(sources)} -> {folder}")
            out["data"] = upload_tree(a, files, folder, keep=set(p.get("playtest_keep", [])),
                                      dry_run=dry_run, progress=say)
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


class GameDataMissing(OpError):
    """The data check failed; `check` holds the details (game_dir, missing)."""

    def __init__(self, message, check):
        super().__init__(message)
        self.check = check


def _include_lines(patterns) -> list[str]:
    lines = [x.split(" #")[0].strip() for x in patterns]
    return [x for x in lines if x and not x.startswith(("#", "!"))]


def check_data(p, binary) -> dict:
    """Is the game data the port's list names all there (build bundle and
    original game folder together)? Every include line of the list must
    match at least one file; without a list, some data must exist."""
    game = p.get("game_dir")
    bundle = data_dir(p, binary)
    out = {"game_dir": game, "game_dir_set": bool(game), "bundle": bundle}
    if game and not os.path.isdir(game):
        out["game_dir_error"] = f"game_dir not found: {game}"
        game = None
    sources = [x for x in (game, bundle) if x]
    patterns, list_path = read_patterns(p)
    skip = {p["app"], *(f"{p['app']}{s}" for s in SKIP_SUFFIXES)}
    files = collect(sources, patterns, skip_top=skip) if sources else {}
    rels = list(files)
    missing = [x for x in _include_lines(patterns)
               if not any(_matches(x, rel) for rel in rels)]
    if not patterns and not files:
        missing = ["(any game data)"]
    out.update(sources=sources, list=list_path or ("project field" if patterns else None),
               files=len([x for x in files.values() if x]),
               bytes=sum(os.path.getsize(x) for x in files.values() if x),
               missing=missing, complete=not missing)
    return out


def describe_check(p, check) -> str:
    lines = []
    if not check["game_dir_set"]:
        lines.append(f"no original game folder registered for {p['id']} "
                     f"(project_edit --name {p['id']} --game-dir /path/to/game, local only)")
    if check.get("game_dir_error"):
        lines.append(check["game_dir_error"])
    if check["missing"]:
        lines.append(f"game data incomplete: {len(check['missing'])} entr"
                     f"{'y' if len(check['missing']) == 1 else 'ies'} of "
                     f"{check['list'] or 'the data'} not found in "
                     f"{', '.join(check['sources']) or '(no data folder)'}:")
        lines += [f"  {x}" for x in check["missing"][:40]]
    return "\n".join(lines)


def set_game_dir(p, path) -> dict:
    """Save the original game folder into the project (local targets.json)."""
    from .ops_projects import _write_project
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise OpError(f"not a folder: {path}")
    _write_project(p["id"], {"game_dir": path}, create=False)
    return _project(p["id"], need_mac_dir=False)


@op("projects", "Check a project's game data for a playtest: original game folder (game_dir) "
    "registered, and every entry of the port's list (macdbg-playtest.txt) found in the build "
    "bundle or the game folder.", project=PROJECT, binary=Param(str, None, "override the build"))
def op_playtest_check(project=None, binary=None):
    p = _project(project, need_mac_dir=False)
    binary = os.path.abspath(binary or p.get("build") or "")
    check = check_data(p, binary)
    check["message"] = describe_check(p, check) or "ok"
    return check


@op("projects", "Playtest copy: build the port (project field build_cmd, else cmake --build of "
    "the build folder), then copy the app and its game data into a folder of its own on the Mac (field playtest_dir, default "
    "/<volume>/Playtest/<project name>), apart from the development folder. Game data: the build bundle (field data, default "
    "'<app> Bundle' next to the build) over the original game folder (field game_dir, local "
    "only), filtered by the port's list (<repo>/macdbg-playtest.txt or field playtest_files: "
    "patterns, '!' excludes). Data files whose "
    "size already matches are skipped (resumable); files named in playtest_keep (settings, "
    "saves) are never overwritten once on the Mac. Writes Playtest-Build.txt (commit, date). "
    "Checks the data first: without a registered game_dir or with entries of the list missing "
    "it stops (pass game_dir to register the folder, force=true to start anyway). "
    "Background job.",
    project=PROJECT, target=Param(str, None, "override the project's target"),
    build=Param(bool, True, "compile first"), data=Param(bool, True, "copy the game data"),
    launch=Param(bool, False, "start the copy afterwards"),
    binary=Param(str, None, "override the project's build"),
    dry_run=Param(bool, False, "only report what would be copied (still builds)"),
    game_dir=Param(str, None, "register the original game folder (saved locally in the project)"),
    force=Param(bool, False, "start even if game data is missing"),
    wait=Param(float, 0.0, "seconds to block for the job"))
def op_project_playtest(project=None, target=None, build=True, data=True, launch=False,
                        binary=None, dry_run=False, game_dir=None, force=False, wait=0.0):
    p = _project(project, need_mac_dir=False)
    if game_dir:
        p = set_game_dir(p, game_dir)
    t = _target(target or p["target"])
    if not _has(t, "agent"):
        raise OpError(f"project_playtest needs MacDbgAgent on {t['id']}")
    binary = os.path.abspath(binary or p.get("build") or "")
    if not binary or (not build and not os.path.isfile(binary)):
        raise OpError(f"build not found: {binary} (set the project's build or pass binary)")
    playtest_dir(p)  # fail early without a folder
    if build:
        build_command(p, binary)
    check = check_data(p, binary) if data else None
    if check and not check["complete"] and not force:
        raise GameDataMissing(describe_check(p, check) + "\n(force=true starts anyway)", check)
    note = _auto_update(t)  # before the job: the job itself would block it
    job = jobs.start("project_playtest", t["id"], playtest_deploy, t, p, binary, build, data,
                     launch, dry_run)
    if wait:
        jobs.wait(job.id, wait)
    out = {"agent_update": note, "folder": playtest_dir(p), "job": job.as_dict()}
    if check:
        out["data_check"] = {k: check[k] for k in ("game_dir", "list", "files", "bytes", "missing")}
        if not check["game_dir_set"]:
            out["notice"] = describe_check(p, {**check, "missing": []})
    return out
