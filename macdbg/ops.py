"""The operation registry: every capability once, exposed as MCP tool and CLI
command (`macdbg <op> --param value`)."""

from __future__ import annotations

import base64
import contextlib
import ftplib
import json
import os
import posixpath
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from . import access, config, ftpd, image, jobs, launchappl, macbinary, runs
from .ftp import MacFTP, hfs_problems, local_tree
from .ssh import SSHTarget

REQUIRED = object()


@dataclass
class Param:
    type: type = str
    default: object = None
    help: str = ""
    choices: list | None = None

    @property
    def required(self) -> bool:
        return self.default is REQUIRED


@dataclass
class Op:
    name: str
    func: object
    help: str
    params: dict[str, Param] = field(default_factory=dict)
    group: str = ""


OPS: dict[str, Op] = {}
TARGET = Param(str, None, "target id from targets.json (default: $MACDBG_TARGET or 'default')")


def op(group: str, help: str, **params: Param):
    def register(func):
        OPS[func.__name__.removeprefix("op_")] = Op(func.__name__.removeprefix("op_"), func, help,
                                                    params, group)
        return func
    return register


class Image(dict):
    """Result carrying a PNG for MCP image content."""


class OpError(RuntimeError):
    pass


# ----------------------------------------------------------------------------------
# connections
# ----------------------------------------------------------------------------------

def _target(target):
    return config.target(target)


def _has(t, backend):
    return isinstance(t.get(backend), dict)


_CONTACTED: set[tuple] = set()  # agents this process has compared with the checkout


def _first_contact(t):
    """Whatever a session does first on a Mac brings its agent up to date (not
    while a job runs there: then at the next contact)."""
    from . import update
    address = (t["agent"].get("host", t.get("host")), t["agent"].get("port", 2121))
    if address in _CONTACTED or not update.checkout_present():
        return
    _CONTACTED.add(address)  # first of all: the update itself uses agent()
    try:
        with agent(t) as a:
            version, build = update.parse_version(a.site("VERSION"))
    except ftplib.error_perm:
        return  # another FTP server
    except BaseException:
        _CONTACTED.discard(address)
        raise
    if not version or build == update.agent_source_hash():
        return
    if access.job_on(t):
        _CONTACTED.discard(address)
        return
    from .ops_projects import _auto_update
    result = _auto_update(t) or {}
    if result.get("updated"):
        update.NEWS.append(f"{t['id']}: the agent on this Mac was updated ({version} build {result['from']} -> "
                           f"{result['to']}).")
    elif result.get("error") or result.get("skipped"):
        update.NEWS.append(f"{t['id']}: the agent on this Mac is not up to date: "
                           f"{result.get('error') or result['skipped']}")


@contextlib.contextmanager
def agent(t, probe=False):
    """probe=True: one short attempt (freeze detection) instead of patient retries."""
    if not _has(t, "agent"):
        raise OpError(f"target {t['id']} has no 'agent' entry")
    if not probe:
        _first_contact(t)
    a = t["agent"]
    conn = MacFTP(a.get("host", t["host"]), a.get("port", 2121), a.get("user", "macdbg"),
                  a.get("password", ""), a.get("root", t.get("root", "")),
                  timeout=8 if probe else a.get("timeout", 60), attempts=1 if probe else 3,
                  connect_timeout=8 if probe else 10)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def legacy_ftp(t):
    f = t["ftp"]
    conn = MacFTP(f.get("host", t["host"]), f.get("port", 21), f.get("user", ""),
                  f.get("password", ""), f.get("root", ""), timeout=f.get("timeout", 120))
    try:
        yield conn
    finally:
        conn.close()


def ssh(t) -> SSHTarget:
    if not _has(t, "ssh"):
        raise OpError(f"target {t['id']} has no 'ssh' entry")
    s = t["ssh"]
    return SSHTarget(s.get("host", t["host"]), s.get("user", ""), s.get("port", 22),
                     s.get("legacy", True), s.get("identity", ""), s.get("options"))


def vnc(t):
    """VNC connection (target entry 'vnc': port, password)."""
    from .vnc import VNC, VNCError
    if not _has(t, "vnc"):
        raise OpError(f"target {t['id']} has no 'vnc' entry")
    v = t["vnc"]
    try:
        return VNC(v.get("host", t["host"]), v.get("port", 5900), v.get("password", ""))
    except (OSError, VNCError) as err:
        raise OpError(f"VNC: {err}") from err


VIA = Param(str, "auto", "auto, agent or vnc: auto takes VNC when the target has a 'vnc' entry "
            "and its agent is missing or only sees Classic ('classic': true), else the agent",
            ["auto", "agent", "vnc"])


def _use_vnc(t, via: str) -> bool:
    if via == "vnc":
        return True
    if via == "agent":
        return False
    return _has(t, "vnc") and (not _has(t, "agent") or bool(t.get("classic")))


# Mac virtual key codes -> VNC key names, for op_key on VNC targets
_VK_NAMES = {36: "return", 76: "enter", 48: "tab", 49: "space", 51: "backspace", 53: "escape",
             117: "delete", 115: "home", 119: "end", 116: "pageup", 121: "pagedown",
             123: "left", 124: "right", 125: "down", 126: "up",
             122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5", 97: "f6", 98: "f7", 100: "f8",
             101: "f9", 109: "f10", 103: "f11", 111: "f12"}


def files(t):
    """Best file backend: agent, then classic FTP (Rumpus/ftpd)."""
    if _has(t, "agent"):
        return agent(t)
    if _has(t, "ftp"):
        return legacy_ftp(t)
    raise OpError(f"target {t['id']} has no file backend (agent/ftp); for ssh use shell/get/put")


def _ssh_path(t, remote):
    root = t["ssh"].get("root", t.get("root", ""))
    return posixpath.normpath(root.rstrip("/") + "/" + remote.lstrip("/")) if root else remote


def _port_open(host, port, timeout=1.5) -> bool:
    access.check_address(host, port)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


REACH = {
    "ok": "answers",
    "refused": "the Mac is up, but MacDbgAgent does not run (crashed or quit): start it again on the Mac",
    "deaf": "the Mac answers ping, but nobody takes the connection: a program that gives no time to others "
            "(loading, hung), or an agent before 0.3.9 that lost its listener: quit and start it again",
    "gone": "the Mac answers nothing: frozen, off, asleep, other address, or no program using the network is left",
}


def reach(host, port, timeout=5.0) -> str:
    """How far one gets: ok | refused | deaf | gone (see REACH)."""
    access.check_address(host, port)
    try:
        with socket.create_connection((host, port), timeout=timeout) as conn:
            conn.settimeout(timeout)
            return "ok" if conn.recv(1) else "deaf"
    except ConnectionRefusedError:
        return "refused"
    except OSError:
        return "deaf" if _ping(host) else "gone"


def _ping(host) -> bool:
    access.check_address(host)
    try:
        return subprocess.run(["ping", "-c1", "-W1", host], capture_output=True,
                              timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ----------------------------------------------------------------------------------
# targets
# ----------------------------------------------------------------------------------

@op("targets", "List configured targets (passwords redacted).")
def op_targets():
    raw, source = config.load_raw()
    return {"config": source or f"(none; create {config.TARGETS_PATH})", "default": raw.get("default"),
            "targets": {k: config.redact(v) for k, v in config.all_targets().items()}}


@op("targets", "Ping the target and probe agent, LaunchAPPL, FTP and ssh ports.", target=TARGET)
def op_status(target=None):
    t = _target(target)
    host = t["host"]
    out = {"target": t["id"], "host": host, "os": t.get("os"), "ping": _ping(host)}
    if _has(t, "agent"):
        port = t["agent"].get("port", 2121)
        out["agent"] = {"port": port, "open": _port_open(t["agent"].get("host", host), port)}
        if not out["agent"]["open"]:
            out["agent"]["reach"] = reach(t["agent"].get("host", host), port)
            out["agent"]["hint"] = REACH[out["agent"]["reach"]]
        else:
            try:
                with agent(t) as a:
                    out["agent"]["version"] = a.site("VERSION")
                    try:
                        out["agent"]["project"] = a.site("PROJECT")
                    except ftplib.error_perm:
                        pass  # agent 0.1
                from . import update
                build = update.parse_version(out["agent"]["version"])[1]
                out["agent"]["current"] = build == update.agent_source_hash()
                if not out["agent"]["current"]:
                    from .ops_projects import _auto_update
                    result = _auto_update(t)
                    if result is None:
                        out["agent"]["hint"] = "outdated; auto-update is off: agent_update"
                    else:
                        out["agent"]["auto_update"] = result
                        if result.get("updated"):
                            out["agent"]["version"] = result.get("reply", out["agent"]["version"])
                            out["agent"]["current"] = True
            except (OSError, ftplib.Error, EOFError) as error:
                out["agent"]["error"] = str(error)
    if _has(t, "launchappl"):
        port = t["launchappl"].get("port", 1984)
        out["launchappl"] = {"port": port, "open": _port_open(host, port)}
    if _has(t, "ftp"):
        port = t["ftp"].get("port", 21)
        out["ftp"] = {"port": port, "open": _port_open(t["ftp"].get("host", host), port)}
    if _has(t, "ssh"):
        port = t["ssh"].get("port", 22)
        out["ssh"] = {"port": port, "open": _port_open(t["ssh"].get("host", host), port)}
    return out


@op("targets", "Create targets.json on top of ~/.config/classic-mac-hardware/machines.json: the "
    "machines stay there (passwords included) and are merged in; targets.json holds only "
    "additions such as agent entries and projects.",
    overwrite=Param(bool, False, "replace an existing targets.json"))
def op_targets_import(overwrite=False):
    if os.path.exists(config.TARGETS_PATH) and not overwrite:
        raise OpError(f"{config.TARGETS_PATH} exists; pass overwrite")
    legacy = config._legacy_targets()
    if not legacy:
        raise OpError(f"nothing to import from {config.LEGACY_PATH}")
    raw = {"include_legacy": True, "targets": {key: {} for key in legacy}}
    return {"written": config.save_raw(raw), "targets": list(legacy)}


# ----------------------------------------------------------------------------------
# files
# ----------------------------------------------------------------------------------

@op("files", "List a remote directory ('/' lists volumes on the agent).", target=TARGET,
    path=Param(str, "/", "remote path"))
def op_ls(target=None, path="/"):
    t = _target(target)
    if not _has(t, "agent") and not _has(t, "ftp") and _has(t, "ssh"):
        return ssh(t).text(f"ls -la {json.dumps(_ssh_path(t, path))}")
    with files(t) as f:
        return [e.as_dict() for e in f.list(path)]


@op("files", "Finder info and fork sizes of a remote file (agent).", target=TARGET,
    path=Param(str, REQUIRED, "remote path"))
def op_stat(target=None, path=""):
    t = _target(target)
    with agent(t) as a:
        return a.site(f"GETINFO {a.path(path)}")


@op("files", "Download a remote file. macbinary=true fetches both forks + Finder info as .bin "
    "(agent). fork=rsrc fetches only the resource fork.", target=TARGET,
    remote=Param(str, REQUIRED, "remote path"), local=Param(str, REQUIRED, "local path"),
    macbinary=Param(bool, False, "download as MacBinary II"),
    fork=Param(str, "data", "data or rsrc", ["data", "rsrc"]))
def op_get(target=None, remote="", local="", macbinary=False, fork="data"):
    t = _target(target)
    os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
    if not _has(t, "agent") and not _has(t, "ftp") and _has(t, "ssh"):
        data = ssh(t).get(_ssh_path(t, remote) + ("/..namedfork/rsrc" if fork == "rsrc" else ""))
        with open(local, "wb") as handle:
            handle.write(data)
        return {"local": local, "bytes": len(data)}
    mode = "MACB" if macbinary else fork.upper()
    with files(t) as f:
        size = f.get(remote, local, fork=mode)
    return {"local": local, "bytes": size}


@op("files", "Upload a local file. A MacBinary .bin is unpacked into both forks with type/creator "
    "(agent) unless raw=true; other files get TEXT/ttxt or BINA by extension, or type/creator.",
    target=TARGET, local=Param(str, REQUIRED, "local file"),
    remote=Param(str, REQUIRED, "remote path (a trailing / keeps the local name)"),
    raw=Param(bool, False, "upload bytes unchanged"),
    type=Param(str, None, "Finder type, e.g. TEXT"), creator=Param(str, None, "Finder creator"))
def op_put(target=None, local="", remote="", raw=False, type=None, creator=None):
    t = _target(target)
    with open(local, "rb") as handle:
        blob = handle.read()
    is_bin = macbinary.is_macbinary(blob) and not raw
    if remote.endswith("/"):
        base = os.path.basename(local)
        if is_bin and base.lower().endswith(".bin"):
            base = base[:-4]
        remote += base
    problems = hfs_problems(posixpath.basename(remote))
    if problems:
        raise OpError(f"remote name {posixpath.basename(remote)!r}: {', '.join(problems)}")
    if not _has(t, "agent") and not _has(t, "ftp") and _has(t, "ssh"):
        s, path = ssh(t), _ssh_path(t, remote)
        if is_bin:
            mf = macbinary.decode(blob)
            s.put(mf.data, path)
            if mf.rsrc:
                s.put_rsrc(mf.rsrc, path)
            s.set_type(path, mf.type_str, mf.creator_str)
        else:
            s.put(blob, path)
            if type:
                s.set_type(path, type, creator or "????")
        return {"remote": path, "bytes": len(blob), "macbinary": is_bin}
    with files(t) as f:
        if is_bin and f.is_agent:
            f.put(blob, remote, fork="MACB")
        else:
            f.put(blob, remote)
            if f.is_agent:
                if type is None:
                    mf = macbinary.from_local(local)
                    type, creator = mf.type_str, mf.creator_str
                f.site(f"SETTYPE {f.path(remote)} {type:4.4} {(creator or '????'):4.4}")
    return {"remote": remote, "bytes": len(blob), "macbinary": is_bin and f.is_agent}


@op("files", "Delete a remote file or (recursive) folder.", target=TARGET,
    path=Param(str, REQUIRED, "remote path"), recursive=Param(bool, False, "delete folders"))
def op_rm(target=None, path="", recursive=False):
    t = _target(target)
    if not _has(t, "agent") and not _has(t, "ftp") and _has(t, "ssh"):
        return ssh(t).text(f"rm -{'r' if recursive else ''}f {json.dumps(_ssh_path(t, path))}")
    with files(t) as f:
        f.delete(path, recursive)
    return {"deleted": path}


@op("files", "Create a remote folder (with parents).", target=TARGET,
    path=Param(str, REQUIRED, "remote path"))
def op_mkdir(target=None, path=""):
    t = _target(target)
    with files(t) as f:
        f.mkdir(path)
    return {"created": path}


@op("files", "Rename/move a remote file.", target=TARGET, old=Param(str, REQUIRED, "from"),
    new=Param(str, REQUIRED, "to"))
def op_mv(target=None, old="", new=""):
    t = _target(target)
    with files(t) as f:
        f.rename(old, new)
    return {"renamed": old, "to": new}


@op("files", "Set Finder type/creator of a remote file (agent).", target=TARGET,
    path=Param(str, REQUIRED, "remote path"), type=Param(str, REQUIRED, "4 chars"),
    creator=Param(str, REQUIRED, "4 chars"))
def op_settype(target=None, path="", type="", creator=""):
    t = _target(target)
    with agent(t) as a:
        return a.site(f"SETTYPE {a.path(path)} {type:4.4} {creator:4.4}")


@op("files", "Make a Finder alias of a remote file, folder or volume (agent), by default on the "
    "desktop under the target's name; an alias of that name is replaced. The alias carries the "
    "target's icon as its custom icon, so it shows right before the Finder has seen the target.",
    target=TARGET, path=Param(str, REQUIRED, "remote path of the original"),
    alias=Param(str, "", "name on the desktop, or a remote path (an existing folder takes the "
                         "alias under the original's name)"))
def op_alias(target=None, path="", alias=""):
    t = _target(target)
    with agent(t) as a:
        dest = a.path(alias) if alias.startswith("/") else alias
        return make_alias(a, a.path(path), dest)


def make_alias(a, path: str, dest: str = "") -> dict:
    """SITE ALIAS on an open agent connection; returns alias=, target=, type=, ..."""
    if "\t" in path or "\t" in dest or (dest and not dest.startswith("/") and ("/" in dest or ":" in dest)):
        raise OpError(f"alias name {dest!r}: a name without '/' or ':', or a full remote path")
    reply = a.site(f"ALIAS {path}\t{dest}" if dest else f"ALIAS {path}")
    out = {}
    for line in reply.splitlines():
        line = line.strip()
        if line.startswith("alias="):
            out["alias"] = line[6:]
        elif line.startswith("target="):
            head, _, tail = line.rpartition(" type=")
            out["target"] = head[7:]
            for pair in ("type=" + tail).split():
                key, _, value = pair.partition("=")
                out[key] = value
    return out


@op("files", "Read a remote text file (Mac line ends converted), optionally from a byte offset; "
    "returns text and the next offset for polling logs.", target=TARGET,
    path=Param(str, REQUIRED, "remote path"), offset=Param(int, 0, "start byte"),
    max_bytes=Param(int, 200000, "limit"))
def op_tail(target=None, path="", offset=0, max_bytes=200000):
    t = _target(target)
    if not _has(t, "agent") and not _has(t, "ftp") and _has(t, "ssh"):
        data = ssh(t).run(f"tail -c +{offset + 1} {json.dumps(_ssh_path(t, path))} | head -c {max_bytes}",
                          check=True).stdout
    else:
        with files(t) as f:
            size = f.size(path)
            if size is None:
                raise OpError(f"{path}: not found")
            if offset >= size:
                return {"text": "", "next_offset": size, "size": size}
            data = f.get(path, offset=offset)
    data = data[:max_bytes]
    return {"text": data.decode("mac_roman", "replace").replace("\r\n", "\n").replace("\r", "\n"),
            "next_offset": offset + len(data)}


@op("files", "Upload a local folder tree; skips files whose remote size already matches "
    "(resumable). Checks HFS 31-character names first.", target=TARGET,
    local=Param(str, REQUIRED, "local folder"), remote=Param(str, REQUIRED, "remote folder"),
    dry_run=Param(bool, False, "only report"))
def op_sync(target=None, local="", remote="", dry_run=False, progress=None):
    t = _target(target)
    bad = []
    for rel, dirs, names in local_tree(local):
        for name in dirs + names:
            if hfs_problems(name):
                bad.append(f"{rel}/{name}: {', '.join(hfs_problems(name))}")
    if bad:
        raise OpError("HFS name problems:\n" + "\n".join(bad[:50]))
    uploaded, skipped = [], 0
    with files(t) as f:
        for rel, dirs, names in local_tree(local):
            rdir = posixpath.join(remote, rel) if rel else remote
            try:
                existing = {e.name: e for e in f.list(rdir)}
            except ftplib.error_perm:
                existing = {}
                if not dry_run:
                    f.mkdir(rdir)
            for name in names:
                lpath = os.path.join(local, rel, name)
                size = os.path.getsize(lpath)
                entry = existing.get(name)
                if entry and entry.size == size:
                    skipped += 1
                    continue
                uploaded.append(posixpath.join(rdir, name))
                if not dry_run:
                    f.put(lpath, posixpath.join(rdir, name))
                    if progress:
                        progress(f"put {posixpath.join(rdir, name)} ({size} bytes)")
    return {"uploaded": len(uploaded), "skipped": skipped, "files": uploaded[:200],
            "dry_run": dry_run}


# ----------------------------------------------------------------------------------
# running apps
# ----------------------------------------------------------------------------------

def _launchappl_job(t, binary, upgrade, record_id, progress=None):
    host = t["launchappl"].get("host", t["host"])
    port = t["launchappl"].get("port", 1984)
    try:
        result = launchappl.run(host, binary, port, upgrade=upgrade, progress=progress)
    except Exception as error:
        runs.update(record_id, result="error", error=str(error), ended=time.strftime("%Y-%m-%dT%H:%M:%S"))
        raise
    runs.update(record_id, result="exited" if result["ok"] else f"error {result['result']}",
                output=result["output"][-20000:], seconds=result["seconds"],
                ended=time.strftime("%Y-%m-%dT%H:%M:%S"))
    return result


@op("run", "Transfer and run an app through LaunchAPPLServer (port 1984) as background job; the "
    "connection stays open until the app quits (no port lockout). wait=seconds to block.",
    target=TARGET, binary=Param(str, REQUIRED, "local .bin / .APPL"),
    wait=Param(float, 0.0, "seconds to wait for the job before returning"),
    upgrade=Param(bool, False, "replace LaunchAPPLServer itself (creator R68L)"))
def op_launchappl_run(target=None, binary="", wait=0.0, upgrade=False):
    t = _target(target)
    if not _has(t, "launchappl"):
        raise OpError(f"target {t['id']} has no 'launchappl' entry")
    binary = os.path.abspath(binary)
    record = runs.new_run(t, "launchappl", binary)
    job = jobs.start("launchappl", t["id"], _launchappl_job, t, binary, upgrade, record["id"])
    if wait:
        jobs.wait(job.id, wait)
    return {"job": job.as_dict(), "run": record["id"]}


@op("run", "Launch an application already on the Mac (agent); returns its process serial number "
    "without blocking anything.", target=TARGET, path=Param(str, REQUIRED, "remote app path"))
def op_app_launch(target=None, path=""):
    t = _target(target)
    with agent(t) as a:
        reply = a.site(f"LAUNCH {a.path(path)}")
    record = runs.new_run(t, "agent-launch", "", app=path, psn=reply.split()[-1] if reply else "")
    return {"reply": reply, "run": record["id"]}


@op("run", "Upload a local build (.bin) and launch it via the agent in one step.", target=TARGET,
    binary=Param(str, REQUIRED, "local .bin"), remote=Param(str, REQUIRED, "remote app path"))
def op_run_app(target=None, binary="", remote=""):
    t = _target(target)
    op_put(target, binary, remote)
    with agent(t) as a:
        reply = a.site(f"LAUNCH {a.path(remote)}")
    record = runs.new_run(t, "agent-run", os.path.abspath(binary), app=remote,
                          psn=reply.split()[-1] if reply else "")
    return {"reply": reply, "run": record["id"]}


@op("run", "Process list (agent: Process Manager; ssh: ps).", target=TARGET)
def op_ps(target=None):
    t = _target(target)
    if _has(t, "agent"):
        with agent(t) as a:
            return a.site("PS")
    return ssh(t).ps()


@op("run", "Ask an app to quit (Apple Event 'quit'; ssh: kill). who = PSN 'hi.lo', name or pid.",
    target=TARGET, who=Param(str, REQUIRED, "PSN, process name or pid"),
    force=Param(bool, False, "ssh only: kill -9"))
def op_app_quit(target=None, who="", force=False):
    t = _target(target)
    if _has(t, "agent"):
        with agent(t) as a:
            return a.site(f"QUITAPP {who}")
    flag = "-9" if force else "-TERM"
    command = f"kill {flag} {who}" if who.isdigit() else f"killall {flag} {json.dumps(who)}"
    return ssh(t).text(command)


@op("run", "Bring a process to the front (agent).", target=TARGET,
    who=Param(str, REQUIRED, "PSN or name"))
def op_app_front(target=None, who=""):
    t = _target(target)
    with agent(t) as a:
        return a.site(f"FRONT {who}")


def _wait_exit(t, who, poll, timeout, progress=None):
    start = time.time()
    while timeout <= 0 or time.time() - start < timeout:
        with agent(t) as a:
            listing = a.site("PS")
        if not any(who in line for line in listing.splitlines()):
            return {"exited": True, "seconds": round(time.time() - start, 1)}
        time.sleep(poll)
    return {"exited": False, "seconds": round(time.time() - start, 1)}


@op("run", "Background job that waits until a process (PSN or name) is gone (agent).",
    target=TARGET, who=Param(str, REQUIRED, "PSN or name"), poll=Param(float, 3.0, "seconds"),
    timeout=Param(float, 0.0, "give up after seconds (0 = never)"),
    wait=Param(float, 0.0, "seconds to block before returning"))
def op_wait_exit(target=None, who="", poll=3.0, timeout=0.0, wait=0.0):
    t = _target(target)
    job = jobs.start("wait_exit", t["id"], _wait_exit, t, who, poll, timeout)
    if wait:
        jobs.wait(job.id, wait)
    return job.as_dict()


@op("run", "Status of a background job.", job=Param(str, REQUIRED, "job id"))
def op_job_status(job=""):
    return jobs.get(job).as_dict()


@op("run", "Wait up to `seconds` for a background job.", job=Param(str, REQUIRED, "job id"),
    seconds=Param(float, 30.0, "max seconds"))
def op_job_wait(job="", seconds=30.0):
    return jobs.wait(job, seconds).as_dict()


@op("run", "All background jobs of this macdbg process.")
def op_job_list():
    return jobs.all_jobs()


# ----------------------------------------------------------------------------------
# debug and control
# ----------------------------------------------------------------------------------

@op("debug", "System information (OS, machine, CPU, RAM, screen, volumes, memory).", target=TARGET)
def op_sysinfo(target=None):
    t = _target(target)
    if _has(t, "agent"):
        with agent(t) as a:
            return a.site("INFO")
    return ssh(t).info()


@op("debug", "Screenshot of the main screen as PNG (agent framebuffer, VNC or OS X "
    "screencapture). On OS X with Classic the agent only sees the Classic world, VNC the whole "
    "screen.", target=TARGET, local=Param(str, None, "PNG path (default: .macdbg/shots/<time>.png)"),
    via=VIA)
def op_screenshot(target=None, local=None, via="auto"):
    t = _target(target)
    local = local or os.path.join(runs.project_dir(), ".macdbg", "shots",
                                  f"{t['id']}-{time.strftime('%Y%m%d-%H%M%S')}.png")
    os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
    if _use_vnc(t, via):
        with vnc(t) as v:
            width, height, rows = v.screenshot()
        image.write_png(local, width, height, rows)
    elif _has(t, "agent"):
        with agent(t) as a:
            remote = a.site("SHOT").strip().split(" ", 1)[1]
            saved_root, a.root = a.root, ""
            try:
                blob = a.get(remote)
                a.delete(remote)
            finally:
                a.root = saved_root
        width, height = image.mdsh_to_png(blob, local)
    else:
        with open(local, "wb") as handle:
            handle.write(ssh(t).screenshot())
        width = height = None
    with open(local, "rb") as handle:
        png = handle.read()
    return Image(local=local, width=width, height=height, png_base64=base64.b64encode(png).decode())


@op("debug", "Download several remote logs into a local folder (missing ones are reported).",
    target=TARGET, paths=Param(list, REQUIRED, "remote paths"),
    local_dir=Param(str, ".macdbg/logs", "local folder"))
def op_log_collect(target=None, paths=(), local_dir=".macdbg/logs"):
    t = _target(target)
    os.makedirs(local_dir, exist_ok=True)
    got, missing = [], []
    with files(t) as f:
        for remote in paths:
            local = os.path.join(local_dir, posixpath.basename(remote))
            try:
                f.get(remote, local)
                got.append(local)
            except ftplib.error_perm:
                missing.append(remote)
    return {"downloaded": got, "missing": missing}


@op("debug", "The agent's own log (connections, commands, errors). old=True: what the agent wrote to disk "
    "before it was last started (launches, crashes, network changes), e.g. after a freeze.", target=TARGET,
    old=Param(bool, False, "the log of the run before (agent 0.3.9)"))
def op_agent_log(target=None, old=False):
    t = _target(target)
    with agent(t) as a:
        return a.site("LOG OLD" if old else "LOG")


@op("control", "Move the mouse pointer (agent or VNC).", target=TARGET,
    x=Param(int, REQUIRED, ""), y=Param(int, REQUIRED, ""), via=VIA)
def op_mouse(target=None, x=0, y=0, via="auto"):
    t = _target(target)
    if _use_vnc(t, via):
        with vnc(t) as v:
            v.pointer(x, y, 0)
        return "OK (vnc)"
    with agent(t) as a:
        return a.site(f"MOUSE {x} {y}")


@op("control", "Click at x,y (agent or VNC); ticks = how long the button stays down; count=2 "
    "double-clicks.", target=TARGET, x=Param(int, REQUIRED, ""), y=Param(int, REQUIRED, ""),
    ticks=Param(int, 6, "1/60 s"), count=Param(int, 1, "number of clicks"), via=VIA)
def op_click(target=None, x=0, y=0, ticks=6, count=1, via="auto"):
    t = _target(target)
    if _use_vnc(t, via):
        with vnc(t) as v:
            v.click(x, y, max(1, count), hold=ticks / 60)
        return "OK (vnc)"
    with agent(t) as a:
        return a.site(f"CLICK {x} {y} {ticks} {max(1, count)}")


@op("control", "Press a key (agent). code = Mac virtual key code (e.g. 36 Return, 53 Esc, "
    "49 Space, 123-126 arrows); char = character; mods = cmd,shift,option,control.",
    target=TARGET, code=Param(int, REQUIRED, "virtual key code"), char=Param(str, "", "character"),
    mods=Param(str, "", "comma list"), hold=Param(str, "", "down or up to hold/release only"),
    via=VIA)
def op_key(target=None, code=0, char="", mods="", hold="", via="auto"):
    t = _target(target)
    mod_list = [m.strip().lower() for m in mods.split(",") if m.strip()]
    if _use_vnc(t, via):
        from .vnc import VNCError, keysym
        name = char or _VK_NAMES.get(code)
        if not name:
            raise OpError(f"key code {code} has no VNC mapping: pass char= instead")
        try:
            with vnc(t) as v:
                if hold:
                    v.key_event(keysym(name), hold.lower() == "down")
                else:
                    v.key(name, tuple(mod_list))
        except VNCError as err:
            raise OpError(str(err)) from err
        return "OK (vnc)"
    bits = {"cmd": 0x100, "shift": 0x200, "caps": 0x400, "option": 0x800, "control": 0x1000}
    value = sum(bits.get(m, 0) for m in mod_list)
    char_code = ord(char.encode("mac_roman")[:1]) if char else 0
    with agent(t) as a:
        if hold:
            return a.site(f"KEY{hold.upper()} {code}")
        return a.site(f"KEY {code} {char_code} {value}")


@op("control", "Type text into the front app (agent or VNC; key events per character).",
    target=TARGET, text=Param(str, REQUIRED, "text"), via=VIA)
def op_type_text(target=None, text="", via="auto"):
    t = _target(target)
    if _use_vnc(t, via):
        with vnc(t) as v:
            v.type_text(text)
        return "OK (vnc)"
    with agent(t) as a:
        return a.site(f"TYPE {text}")


@op("control", "Flush all volumes (write caches to disk) before risky tests (agent).",
    target=TARGET)
def op_flush(target=None):
    with agent(_target(target)) as a:
        return a.site("FLUSH")


@op("control", "Restart or shut down the Mac (agent; ssh uses sudo shutdown, also for "
    "targets with 'classic': true, whose agent would only restart Classic).", target=TARGET,
    shutdown=Param(bool, False, "power off instead of restart"),
    confirm=Param(str, REQUIRED, "must be YES"))
def op_restart(target=None, shutdown=False, confirm=""):
    if confirm != "YES":
        raise OpError("pass confirm=YES")
    t = _target(target)
    # an agent in the Classic environment would only restart/quit Classic
    if _has(t, "agent") and not (t.get("classic") and _has(t, "ssh")):
        with agent(t) as a:
            return a.site(f"{'SHUTDOWN' if shutdown else 'RESTART'} YES")
    # Tiger's sudo 1.6 has no -n: -S with stdin /dev/null fails at once without NOPASSWD
    return ssh(t).text(f"sudo -S -p '' shutdown {'-h' if shutdown else '-r'} now")


@op("control", "Make the agent wake up rarely for `seconds` (performance measurements).",
    target=TARGET, seconds=Param(int, 120, "duration"))
def op_quiet(target=None, seconds=120):
    with agent(_target(target)) as a:
        return a.site(f"QUIET {seconds}")


@op("control", "Sherlock's indexing (Find by Content), which takes disk and CPU time for hours. The agent keeps "
    "it off while it runs (default): it stops the scheduler and a running indexing. action: status; stop = end a "
    "running one now, also while the setting is on; off = keep it off; on = allow it.", target=TARGET,
    action=Param(str, "status", "status, stop, off or on", ["status", "stop", "off", "on"]),
    timeout=Param(float, 120.0, "stop/off: seconds to wait until it has ended"))
def op_indexing(target=None, action="status", timeout=120.0):
    def ask(command):
        try:
            reply = a.site(command)
        except ftplib.error_perm as error:
            raise OpError(f"the agent cannot do that ({error}): agent_update brings 0.4.1 or later") from error
        return dict(pair.split("=", 1) for pair in reply.split() if "=" in pair)

    with agent(_target(target)) as a:
        state = ask("INDEXING" if action == "status" else f"INDEXING {action.upper()}")
        if action in ("stop", "off"):
            until = time.time() + timeout
            while time.time() < until and (state.get("indexer") != "none" or
                                           action == "off" and state.get("scheduler") == "running"):
                time.sleep(2)
                state = ask("INDEXING")
            if state.get("indexer") != "none":
                state["hint"] = ("not ended yet: the agent waits while a program other than the Finder is in front, "
                                 "and with action=off also while the user's tick is set")
    return state


def mac_time_arg(when: float | None = None) -> str:
    """Host local time as the argument of SITE TIME SET (the Mac clock keeps local time)."""
    stamp = time.localtime(time.time() if when is None else when)
    if not 1904 <= stamp.tm_year <= 2040:
        raise OpError(f"the classic Mac clock covers 1904-2040, not {stamp.tm_year}")
    return time.strftime("%Y-%m-%d %H:%M:%S", stamp)


@op("control", "Read the Mac clock; set=true sets it to the host's local time. Works for dates the "
    "Date & Time control panel refuses (the clock itself runs until 2040-02-06).",
    target=TARGET, set=Param(bool, False, "set the clock to the host time"),
    value=Param(str, "", "explicit 'YYYY-MM-DD HH:MM:SS' instead of the host time"))
def op_clock(target=None, set=False, value=""):
    t = _target(target)
    with agent(t) as a:
        before = a.site("TIME")
        if not (set or value):
            return {"mac": before, "host": mac_time_arg()}
        after = a.site(f"TIME SET {value or mac_time_arg()}")
    return {"before": before, "after": after}


@op("control", "Send a raw SITE command to the agent (SITE HELP lists them).", target=TARGET,
    command=Param(str, REQUIRED, "e.g. HELP, INFO, BEEP"))
def op_site(target=None, command=""):
    with agent(_target(target)) as a:
        return a.site(command)


# ----------------------------------------------------------------------------------
# OS X
# ----------------------------------------------------------------------------------

def _shell_job(t, command, progress=None):
    proc = ssh(t).run(command, timeout=None)
    return {"exit": proc.returncode, "stdout": proc.stdout.decode("utf-8", "replace")[-50000:],
            "stderr": proc.stderr.decode("utf-8", "replace")[-20000:]}


@op("osx", "Run a shell command on an OS X target (ssh). background=true returns a job.",
    target=TARGET, command=Param(str, REQUIRED, "sh command"),
    background=Param(bool, False, "run as job"), timeout=Param(float, 120.0, "seconds"))
def op_shell(target=None, command="", background=False, timeout=120.0):
    t = _target(target)
    if background:
        return jobs.start("shell", t["id"], _shell_job, t, command).as_dict()
    return ssh(t).text(command, timeout=timeout)


@op("osx", "List CrashReporter logs on an OS X target (optionally filtered by app name).",
    target=TARGET, name=Param(str, "", "app name filter"))
def op_osx_crashlogs(target=None, name=""):
    return ssh(_target(target)).crashlogs(name)


# ----------------------------------------------------------------------------------
# host ftpd
# ----------------------------------------------------------------------------------

@op("ftpd", "Start macdbg's own FTP server on the host in the background (for Fetch, OS X "
    "ftp/curl, emulators).", root=Param(str, REQUIRED, "host folder to serve"),
    port=Param(int, 2100, "control port"), host=Param(str, "0.0.0.0", "bind address"),
    user=Param(str, "", "required user (empty: any)"), password=Param(str, "", "empty: none"),
    readonly=Param(bool, False, "refuse uploads"),
    pasv_low=Param(int, 0, "first passive port (0: any)"), pasv_high=Param(int, 0, "last"))
def op_ftpd_start(root="", port=2100, host="0.0.0.0", user="", password="", readonly=False,
                  pasv_low=0, pasv_high=0):
    address = ftpd.BACKGROUND.start(root, host, port, user=user, password=password,
                                    writable=not readonly, pasv_range=(pasv_low, pasv_high))
    return {"running": True, "address": f"{address[0]}:{address[1]}", "root": os.path.abspath(root)}


@op("ftpd", "Stop the background host FTP server.")
def op_ftpd_stop():
    ftpd.BACKGROUND.stop()
    return {"running": False}


@op("ftpd", "State of the background host FTP server and recent transfers.")
def op_ftpd_status():
    return ftpd.BACKGROUND.status()


# ----------------------------------------------------------------------------------
# runs and commits
# ----------------------------------------------------------------------------------

@op("runs", "Recent run records of this project (.macdbg/runs).", limit=Param(int, 10, "count"))
def op_runs(limit=10):
    return [{k: r.get(k) for k in ("id", "kind", "target", "os", "result", "git_head",
                                   "git_dirty", "binary", "app", "notes")}
            for r in runs.list_runs(limit)]


@op("runs", "Set the result of a run (pass, fail, crash, hang, ...) and a note.",
    run=Param(str, None, "run id (default: latest)"), result=Param(str, REQUIRED, "pass/fail/..."),
    notes=Param(str, None, "free text"), artifacts=Param(list, None, "local files to list"))
def op_run_mark(run=None, result="", notes=None, artifacts=None):
    record = runs.load(run)
    return runs.update(record["id"], result=result, notes=notes,
                       artifacts=(record.get("artifacts", []) + list(artifacts or [])))


@op("runs", "git commit with Tested-on trailers from run records (default: latest run).",
    message=Param(str, REQUIRED, "commit message"), run_ids=Param(list, None, "run ids"),
    add_all=Param(bool, False, "git add -A first"), paths=Param(list, None, "paths to git add"))
def op_commit(message="", run_ids=None, add_all=False, paths=None):
    return runs.commit(message, run_ids, add_all=add_all, paths=paths)


# ----------------------------------------------------------------------------------
# agent deployment
# ----------------------------------------------------------------------------------

def default_agent_bin() -> str:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for candidate in ("agent/build/MacDbgAgent.bin", "dist/MacDbgAgent.bin"):
        path = os.path.join(here, candidate)
        if os.path.exists(path):
            return path
    return os.path.join(here, "agent/build/MacDbgAgent.bin")


@op("targets", "Bring MacDbgAgent onto a Mac: method=launchappl starts it through "
    "LaunchAPPLServer (job runs while the agent runs); method=ftp uploads it via the "
    "classic FTP server (Rumpus) to `remote`; method=agent replaces a running agent "
    "with the new build (SITE UPDATE, the agent restarts itself).",
    target=TARGET, method=Param(str, "launchappl", "", ["launchappl", "ftp", "agent"]),
    binary=Param(str, None, "MacDbgAgent.bin (default: agent/build)"),
    remote=Param(str, "/MacDbgAgent", "remote path for ftp/agent"))
def op_agent_deploy(target=None, method="launchappl", binary=None, remote="/MacDbgAgent"):
    t = _target(target)
    if not binary:
        from . import update
        binary = update.current_agent_bin()[0] or default_agent_bin()
    if method == "launchappl":
        return op_launchappl_run(target, binary)
    if method == "ftp":
        with legacy_ftp(t) as f:
            f.put(binary, remote + ".bin")
        return {"uploaded": remote + ".bin",
                "next": "unpack with StuffIt Expander / MacBinary on the Mac and open it"}
    from .ops_playtest import startup_volume
    with agent(t) as a:
        # the startup volume (first writable one in SITE INFO): the first entry
        # of "/" can be a locked CD, where the upload fails with -44
        volume = startup_volume(a.site("INFO"))
        if not volume:
            raise OpError("agent lists no writable volume")
        staging = f"/{volume}/MacDbgAgent update"
        saved_root, a.root = a.root, ""
        try:
            with open(binary, "rb") as handle:
                a.put(handle.read(), staging, fork="MACB")
            reply = a.site(f"UPDATE {staging}")
        finally:
            a.root = saved_root
    return {"uploaded": staging, "reply": reply}


from . import ops_access  # noqa: E402,F401  (who uses which Mac)
from . import ops_projects  # noqa: E402,F401  (registers project and framework ops)
from . import ops_debug  # noqa: E402,F401  (debug channel, profiler, input replay)
from . import ops_video  # noqa: E402,F401  (recording, import into chats and docs)
from . import ops_test  # noqa: E402,F401  (scenarios, screen compare, state, matrix, power)
from . import ops_autotest  # noqa: E402,F401  (the ports' in-app autotest scripts)
from . import ops_playtest  # noqa: E402,F401  (playtest copies of the ports)
from . import ops_boot  # noqa: E402,F401  (several systems per Mac: startup disk, boot_system)
