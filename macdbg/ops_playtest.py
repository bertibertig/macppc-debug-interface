"""Playtest copies: build a port and put it, together with its game data, into
a folder of its own on the Mac (one per port, apart from the development
folder mac_dir the autotests and project_run use), so it can be played there
by hand. Registered into ops.OPS on import."""

from __future__ import annotations

import fnmatch
import ftplib
import hashlib
import os
import posixpath
import re
import subprocess
import time

from . import config, jobs
from .ops import OpError, Param, _has, _target, agent, make_alias, op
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


def _foreign(p, t) -> bool:
    """t is another Mac than the project's own target."""
    return bool(t and p.get("target") and t["id"] != p["target"])


def playtest_dir(p, t=None) -> str:
    """The project's playtest folder on target t (default: the project's
    target), first match of: project field playtest_dirs[t]; on the
    project's own target its field playtest_dir; the target's playtest_root
    (set when the target is added: /<startup volume>/Playtests) +
    /<project name>; on the own target /<volume of mac_dir>/Playtest/<name>;
    on another target /<root of that target>/<name>."""
    name = _hfs_folder_name(p.get("name") or p["id"])
    if t and (p.get("playtest_dirs") or {}).get(t["id"]):
        return p["playtest_dirs"][t["id"]].rstrip("/")
    if not _foreign(p, t) and p.get("playtest_dir"):
        return p["playtest_dir"].rstrip("/")
    if t and (t.get("playtest_root") or "").strip("/"):
        return f"/{t['playtest_root'].strip('/')}/{name}"
    if _foreign(p, t):
        if (t.get("root") or "").strip("/"):
            return f"/{t['root'].strip('/')}/{name}"
        raise OpError(f"project {p['id']}: no playtest folder on target {t['id']} "
                      f"(target_playtest_root --target {t['id']} sets one for the Mac, "
                      f"folder='/Volume/Folder' one for this project)")
    if p.get("playtest_dir"):
        return p["playtest_dir"].rstrip("/")
    if not p.get("mac_dir"):
        raise OpError(f"project {p['id']}: neither playtest_dir nor mac_dir set "
                      f"(project_edit --name {p['id']} --playtest-dir '/Volume/Playtest/Name')")
    volume = [part for part in p["mac_dir"].split("/") if part][0]
    return f"/{volume}/Playtest/{name}"


def startup_volume(info: str) -> str | None:
    """The startup volume from the agent's SITE INFO: Mac OS mounts it first,
    so it is the first volume listed (locked ones, CDs, skipped)."""
    for line in info.splitlines():
        m = re.search(r"volume=(.*?) size_mb=\d+ free_mb=\d+( locked)?", line)
        if m and not m.group(2):
            return m.group(1)
    return None


def detect_playtest_root(t, subfolder="Playtests") -> str:
    """/<startup volume>[/<subfolder>] of target t, asked from its agent."""
    if not _has(t, "agent"):
        raise OpError(f"target {t['id']} has no agent: give the folder yourself")
    with agent(t, probe=True) as a:
        volume = startup_volume(a.site("INFO"))
    if not volume:
        raise OpError(f"target {t['id']}: no writable volume in SITE INFO")
    sub = (subfolder or "").strip().strip("/")
    return f"/{volume}/{sub}" if sub else f"/{volume}"


def set_playtest_root(target_id, folder) -> str:
    """Save the target's playtest_root (empty string removes it)."""
    folder = (folder or "").strip().rstrip("/")
    if folder and (not folder.startswith("/") or ":" in folder):
        raise OpError(f"playtest folder {folder!r}: give /Volume or /Volume/Folder")
    raw = config.load_for_write()
    entry = raw.get("targets", {}).get(target_id)
    if entry is None:
        raise OpError(f"unknown target {target_id!r} (only targets.json entries can be changed)")
    if folder:
        entry["playtest_root"] = folder
    else:
        entry.pop("playtest_root", None)
    config.save_raw(raw)
    return folder


@op("projects", "Set the folder on a Mac where playtest copies go (target field playtest_root; "
    "each project gets <folder>/<project name> there, unless the project sets playtest_dir or "
    "playtest_dirs). Without folder it asks the agent for the startup volume and uses "
    "/<startup volume>/<subfolder>.",
    target=Param(str, None, "target id (default: $MACDBG_TARGET or 'default')"),
    subfolder=Param(str, "Playtests", "folder on the startup volume (empty: its top level)"),
    folder=Param(str, None, "full path instead of detecting (/Volume/Folder; '' removes it)"))
def op_target_playtest_root(target=None, subfolder="Playtests", folder=None):
    t = _target(target)
    root = folder if folder is not None else detect_playtest_root(t, subfolder)
    return {"target": t["id"], "playtest_root": set_playtest_root(t["id"], root) or None}


def set_playtest_dir(p, t, folder) -> dict:
    """Remember the playtest folder of project p on target t (playtest_dirs)."""
    from .ops_projects import _write_project
    folder = folder.strip()
    if not folder.startswith("/") or len(folder.strip("/").split("/")) < 2:
        raise OpError(f"playtest folder {folder!r}: give /Volume/Folder")
    dirs = {**(p.get("playtest_dirs") or {}), t["id"]: folder.rstrip("/")}
    _write_project(p["id"], {"playtest_dirs": dirs}, create=False)
    return _project(p["id"], need_mac_dir=False)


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


def _mb(size: int) -> str:
    return f"{size / 1048576:.1f} MB"


def _meter_of(progress):
    """The job's set_progress when `progress` is a job's say, else None."""
    return getattr(getattr(progress, "__self__", None), "set_progress", None)


def plan_upload(a, files: dict[str, str], remote, keep=()) -> dict:
    """Lists the Mac folders once and decides for each file of {relative path:
    local file}: send it (new or other size), leave it (same size) or keep it
    (in `keep` and already on the Mac: the playtester's settings and saves).
    Names longer than 31 bytes get their HFS short name. Changes nothing."""
    send, unchanged, kept, renamed, folders = [], 0, [], 0, []
    listings: dict[str, dict] = {}
    for relname, path in files.items():
        rel, name = posixpath.split(relname)
        rdir = remote + ("/" + "/".join(hfs_name(x) for x in rel.split("/")) if rel else "")
        if rdir not in listings:
            existing = _listing(a, rdir)
            if existing is None:
                folders.append(rdir)
            listings[rdir] = existing or {}
        if not name:  # empty folder (Save/)
            continue
        size = os.path.getsize(path)
        short = hfs_name(name)
        renamed += short != name
        entry = listings[rdir].get(short)
        if entry and (relname in keep or short in keep):
            kept.append(relname)
        elif entry and entry.size == size:
            unchanged += 1
        else:
            send.append({"rel": relname, "local": path, "remote": posixpath.join(rdir, short),
                         "size": size, "old": entry.size if entry else 0})
    return {"send": send, "folders": folders, "unchanged": unchanged, "kept": kept,
            "renamed": renamed, "selected": len([x for x in files.values() if x]),
            "selected_bytes": sum(os.path.getsize(x) for x in files.values() if x)}


def upload_tree(a, plan: dict, dry_run=False, progress=None, meter=None) -> dict:
    """Sends what plan_upload chose. Each file is logged as [x/y] with the MB
    done of the total; `meter` (a job's set_progress) gets the counters after
    every 32 KB block, for job_status and the TUI's progress bar."""
    say = progress or (lambda text: None)
    meter = meter or (lambda **fields: None)
    send = plan["send"]
    count, all_bytes, done = len(send), sum(x["size"] for x in send), 0
    meter(files_done=0, files_total=count, bytes_done=0, bytes_total=all_bytes, current="")
    if not dry_run:
        for folder in plan["folders"]:
            a.mkdir(folder)
    for index, item in enumerate(send, 1):
        meter(current=item["rel"])
        if not dry_run:
            sent = [0]

            def block(n, base=done):
                sent[0] += n
                meter(bytes_done=base + sent[0])
            a.put(item["local"], item["remote"], callback=block)
        done += item["size"]
        meter(files_done=index, bytes_done=done, current="")
        say(f"[{index}/{count}] {'would put' if dry_run else 'put'} {item['rel']} "
            f"({_mb(item['size'])}) - {_mb(done)} of {_mb(all_bytes)}")
    return {"uploaded": count, "bytes": all_bytes, "unchanged": plan["unchanged"],
            "kept": plan["kept"], "hfs_short_names": plan["renamed"],
            "selected": plan["selected"], "selected_bytes": plan["selected_bytes"],
            "files": [x["rel"] for x in send[:100]]}


# PBHGetVInfo (what SITE INFO uses) pins volumes above 2 GB to 2 GB: the free
# space it reports there is only a lower bound.
PINNED_MB = 1984
SPACE_MARGIN = 0.05, 2 * 1048576  # 5 % (allocation blocks) + 2 MB


def volume_space(a, folder) -> dict | None:
    """{volume, size_mb, free_mb, pinned} of the volume `folder` is on, from
    the agent's SITE INFO, or None when it is not listed there."""
    volume = [x for x in folder.split("/") if x][0]
    for line in a.site("INFO").splitlines():
        m = re.search(r"volume=(.*?) size_mb=(\d+) free_mb=(\d+)", line)
        if m and m.group(1).lower() == volume.lower():
            size_mb, free_mb = int(m.group(2)), int(m.group(3))
            return {"volume": m.group(1), "size_mb": size_mb, "free_mb": free_mb,
                    "pinned": size_mb >= PINNED_MB}
    return None


def check_space(a, folder, need: int, force=False) -> dict:
    """Is there room on the Mac for `need` bytes (plus margin)? Raises when
    clearly not; a volume above 2 GB (pinned report) or force=true only notes it."""
    space = volume_space(a, folder)
    want = int(need * (1 + SPACE_MARGIN[0])) + SPACE_MARGIN[1] if need > 0 else 0
    out = {"need_bytes": need, "need_with_margin_bytes": want}
    if space is None:
        out["note"] = f"free space unknown: volume of {folder} not in SITE INFO"
        return out
    out.update(space)
    free = space["free_mb"] * 1048576
    out["enough"] = free >= want
    if out["enough"]:
        return out
    short = (f"the copy needs {_mb(want)} (incl. 5 % + 2 MB margin), "
             f"{space['volume']} has {_mb(free)} free")
    if space["pinned"]:
        out["note"] = (f"{short} - but the volume is larger than 2 GB and the Mac reports at "
                       f"most 2 GB, so the real free space is unknown; copying anyway")
    elif force:
        out["note"] = f"{short}; copying anyway (force)"
    else:
        raise OpError(f"not enough space on the Mac: {short}. Free some space or set another "
                      f"playtest_dir (project_edit --playtest-dir ...); force=true copies anyway")
    return out


DATA_MARK = "Playtest-Data.txt"


def data_sources(p, binary) -> list[str]:
    """Original game folder and build bundle that exist (later one wins)."""
    game = p.get("game_dir")
    if game and not os.path.isdir(game):
        raise OpError(f"game_dir not found: {game}")
    return [x for x in (game, data_dir(p, binary)) if x]


def local_files(p, binary) -> dict[str, str]:
    sources = data_sources(p, binary)
    if not sources:
        return {}
    patterns, _ = read_patterns(p)
    skip = {p["app"], *(f"{p['app']}{s}" for s in SKIP_SUFFIXES)}
    return collect(sources, patterns, skip_top=skip)


def fingerprint(files: dict[str, str]) -> str:
    """Hash over the selected data (path, size, mtime): equal = same data."""
    digest = hashlib.sha1()
    for rel, path in files.items():
        st = os.stat(path) if path else None
        digest.update(f"{rel}\t{st.st_size if st else '-'}\t{st.st_mtime_ns if st else '-'}\n"
                      .encode("utf-8", "replace"))
    return digest.hexdigest()[:16]


def _mark_text(files, fp) -> bytes:
    real = [x for x in files.values() if x]
    return (f"macdbg playtest data\rfingerprint {fp}\rfiles {len(real)}\r"
            f"bytes {sum(os.path.getsize(x) for x in real)}\r"
            f"copied {time.strftime('%Y-%m-%d %H:%M')}\r").encode("mac_roman", "replace")


def mac_data_state(a, folder, fp) -> dict:
    """What the Mac's playtest folder holds, from its Playtest-Data.txt
    (written after every complete data copy): copied (any data copy so far),
    current (fingerprint equals the local data now), copied_at, files."""
    try:
        text = a.get(posixpath.join(folder, DATA_MARK)).decode("mac_roman", "replace")
    except ftplib.error_perm:
        return {"copied": False, "current": False, "copied_at": None, "files": None}
    field = lambda key: (re.search(rf"{key} ([^\r\n]*)", text) or [None, None])[1]  # noqa: E731
    return {"copied": True, "current": field("fingerprint") == fp,
            "copied_at": field("copied"), "files": field("files")}


def peek(project=None, target=None, binary=None) -> dict:
    """Is the project's game data already in its playtest folder on the Mac,
    and still current? For the TUI's and CLI's 'only update the app?'."""
    p = _project(project, need_mac_dir=False)
    t = _target(target or p["target"])
    binary = os.path.abspath(binary or p.get("build") or "")
    folder = playtest_dir(p, t)
    fp = fingerprint(local_files(p, binary))
    with agent(t) as a:
        a.root = ""
        return {"folder": folder, **mac_data_state(a, folder, fp)}


def playtest_deploy(t, p, binary, build=True, data=True, launch=False, dry_run=False,
                    force=False, full=False, desktop_alias=False, alias_name=None,
                    record=False, progress=None) -> dict:
    """data=True copies the game data unless Playtest-Data.txt on the Mac says
    it is unchanged since the last copy (then only the app); full=True
    compares every data file anyway."""
    say = progress or (lambda text: None)
    meter = _meter_of(progress) or (lambda **fields: None)
    folder = playtest_dir(p, t)
    out = {"project": p["id"], "target": t["id"], "folder": folder}
    if build:
        out["build"] = run_build(p, binary, progress=say)
    if not os.path.isfile(binary):
        raise OpError(f"build not found: {binary}")
    sources = []
    if not data:
        out["data"] = "skipped (only the app)"
    if data:
        sources = data_sources(p, binary)
        if not sources:
            out["data"] = (f"no data: neither game_dir nor {p.get('data') or p['app'] + ' Bundle'} "
                           "next to the build (project_edit --game-dir ...)")
    patterns, list_path = read_patterns(p) if sources else ([], None)
    if sources:
        out["data_sources"] = sources
        out["list"] = list_path or ("project field" if patterns else "none (everything)")
    with agent(t) as a:
        a.root = ""
        plan = None
        if sources:
            skip = {p["app"], *(f"{p['app']}{s}" for s in SKIP_SUFFIXES)}
            files = collect(sources, patterns, skip_top=skip)
            fp = fingerprint(files)
            state = mac_data_state(a, folder, fp)
            out["data_state"] = state
        if sources and state["current"] and not full:
            say(f"game data unchanged since the copy of {state['copied_at']} "
                f"({DATA_MARK}): only the app is updated")
            out["data"] = f"unchanged since {state['copied_at']} (only the app updated)"
        elif sources:
            say(f"game data: {len(files)} files from {', '.join(sources)} -> {folder}")
            plan = plan_upload(a, files, folder, keep=set(p.get("playtest_keep", [])))
            say(f"to copy: {len(plan['send'])} files "
                f"({_mb(sum(x['size'] for x in plan['send']))}), {plan['unchanged']} unchanged, "
                f"{len(plan['kept'])} kept")
        # bytes the volume loses: new files whole, replaced ones by their growth
        need = sum(max(0, x["size"] - x["old"]) for x in (plan["send"] if plan else [])) \
            + os.path.getsize(binary)
        out["space"] = check_space(a, folder, need, force=force)
        if out["space"].get("free_mb") is not None:
            say(f"space on {out['space']['volume']}: {out['space']['free_mb']} MB free, "
                f"copy needs {_mb(need)}")
        if out["space"].get("note"):
            say(out["space"]["note"])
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
        if plan:
            out["data"] = upload_tree(a, plan, dry_run=dry_run, progress=say, meter=meter)
            if not dry_run:
                a.put(_mark_text(files, fp), posixpath.join(folder, DATA_MARK))
        app = posixpath.join(folder, p["app"])
        if not dry_run:
            meter(current=p["app"])
            with open(binary, "rb") as handle:
                a.put(handle.read(), app, fork="MACB")
            a.put(build_info(p, binary).encode("mac_roman", "replace"),
                  posixpath.join(folder, BUILD_INFO))
            try:
                a.site(f"SETTYPE {posixpath.join(folder, BUILD_INFO)} TEXT ttxt")
            except ftplib.error_perm:
                pass
            meter(current="")
        say(f"app -> {app}")
        out["app"] = app
        out["build_info"] = build_info(p, binary).replace("\r", "\n").strip()
        if desktop_alias and not dry_run:
            name = (alias_name or p.get("name") or p["app"])[:31]
            try:
                out["alias"] = make_alias(a, app, name).get("alias")
                say(f"desktop alias -> {out['alias']}")
            except (ftplib.error_perm, OpError) as exc:
                out["alias_error"] = str(exc)
                say(f"desktop alias failed: {exc} (agent without SITE ALIAS? agent_update)")
        if launch and not dry_run:
            if record:
                from . import ops_video
                out["video"] = ops_video.video_start(t, ops_video.default_file(t, p.get("repo")))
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
    "bundle or the game folder. mac=true also asks the Mac whether that data is already in the "
    "playtest folder and unchanged (Playtest-Data.txt), i.e. whether only the app needs copying.",
    project=PROJECT, binary=Param(str, None, "override the build"),
    mac=Param(bool, False, "also check the playtest folder on the Mac"),
    target=Param(str, None, "override the project's target (for mac=true)"))
def op_playtest_check(project=None, binary=None, mac=False, target=None):
    p = _project(project, need_mac_dir=False)
    binary = os.path.abspath(binary or p.get("build") or "")
    check = check_data(p, binary)
    check["message"] = describe_check(p, check) or "ok"
    if mac:
        check["mac"] = peek(p["id"], target, binary=binary)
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
    "it stops (pass game_dir to register the folder, force=true to start anyway). Before "
    "copying, the job checks the free space of the Mac volume (SITE INFO) against what is to "
    "copy (+5 percent + 2 MB) and stops if it does not fit (volumes over 2 GB report at most 2 GB: "
    "there only a note). Background job; job_status shows progress (files and bytes done/total).",
    project=PROJECT, target=Param(str, None, "override the project's target (copy to another "
                                  "Mac; its folder: playtest_dirs, else /<target root>/<name>)"),
    folder=Param(str, None, "playtest folder on that target (remembered per target in "
                 "playtest_dirs)"),
    build=Param(bool, True, "compile first"), data=Param(bool, True, "copy the game data"),
    launch=Param(bool, False, "start the copy afterwards"),
    record=Param(bool, False, "with launch: record screen and sound (doc mode) until video_stop"),
    desktop_alias=Param(bool, False, "put a Finder alias of the app on the Mac's desktop (an alias "
                        "of that name is replaced)"),
    alias_name=Param(str, None, "name of the desktop alias (default: the project's name, 31 "
                     "characters at most)"),
    full=Param(bool, False, "compare every game data file even if Playtest-Data.txt says the "
               "data is unchanged"),
    binary=Param(str, None, "override the project's build"),
    dry_run=Param(bool, False, "only report what would be copied (still builds)"),
    game_dir=Param(str, None, "register the original game folder (saved locally in the project)"),
    force=Param(bool, False, "start even if game data is missing or the Mac looks too full"),
    wait=Param(float, 0.0, "seconds to block for the job"))
def op_project_playtest(project=None, target=None, build=True, data=True, launch=False,
                        full=False, binary=None, dry_run=False, game_dir=None, force=False,
                        wait=0.0, folder=None, desktop_alias=False, alias_name=None, record=False):
    if record and not launch:
        raise OpError("record needs launch=true (or start it yourself with video_start)")
    p = _project(project, need_mac_dir=False)
    if game_dir:
        p = set_game_dir(p, game_dir)
    t = _target(target or p["target"])
    if folder:
        p = set_playtest_dir(p, t, folder)
    if not _has(t, "agent"):
        raise OpError(f"project_playtest needs MacDbgAgent on {t['id']}")
    binary = os.path.abspath(binary or p.get("build") or "")
    if not binary or (not build and not os.path.isfile(binary)):
        raise OpError(f"build not found: {binary} (set the project's build or pass binary)")
    playtest_dir(p, t)  # fail early without a folder
    if build:
        build_command(p, binary)
    check = check_data(p, binary) if data else None
    if check and not check["complete"] and not force:
        raise GameDataMissing(describe_check(p, check) + "\n(force=true starts anyway)", check)
    note = _auto_update(t)  # before the job: the job itself would block it
    job = jobs.start("project_playtest", t["id"], playtest_deploy, t, p, binary, build, data,
                     launch, dry_run, force, full, desktop_alias=desktop_alias,
                     alias_name=alias_name, record=record)
    if wait:
        jobs.wait(job.id, wait)
    out = {"agent_update": note, "target": t["id"], "folder": playtest_dir(p, t), "job": job.as_dict()}
    if check:
        out["data_check"] = {k: check[k] for k in ("game_dir", "list", "files", "bytes", "missing")}
        if not check["game_dir_set"]:
            out["notice"] = describe_check(p, {**check, "missing": []})
    return out
