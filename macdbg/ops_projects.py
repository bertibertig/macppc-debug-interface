"""Projects (which port is worked on, where it lives on the Mac) and keeping
the framework itself current. Registered into ops.OPS on import."""

from __future__ import annotations

import ftplib
import os
import posixpath
import time

from . import config, jobs, launchappl, runs, update
from .ops import (REQUIRED, TARGET, OpError, Param, _has, _target, agent, op, op_agent_deploy)

PROJECT = Param(str, None, "project id (default: the project whose repo holds the cwd, "
                           "else the one chosen with project_select)")


def _project(name, need_mac_dir=True):
    try:
        p = config.project(name)
    except config.ConfigError as error:
        raise OpError(str(error)) from None
    if need_mac_dir and not p.get("mac_dir"):
        raise OpError(f"project {p['id']}: mac_dir is not set yet "
                      f"(project_edit --name {p['id']} --mac-dir '/Volume/Folder')")
    return p


def _site_project(p) -> str:
    return f"PROJECT {p['mac_dir']}\t{p['app']}\t{p.get('name', p['id'])}"


def _check_fields(fields: dict):
    app = fields.get("app")
    if app and (len(app.encode("mac_roman", "replace")) > 31 or ":" in app):
        raise OpError(f"app name {app!r}: max. 31 characters, no ':'")
    if fields.get("launch") not in (None, "agent", "launchappl"):
        raise OpError("launch must be agent or launchappl")
    target = fields.get("target")
    if target:
        raw, _ = config.load_raw()
        if target not in raw.get("targets", {}):
            raise OpError(f"unknown target {target!r}")


# ----------------------------------------------------------------------------------
# agent auto-update
# ----------------------------------------------------------------------------------

def _agent_version(t) -> str:
    with agent(t) as a:
        return a.site("VERSION")


def _jobs_running(target_id: str) -> bool:
    return any(j["state"] == "running" and j["target"] == target_id for j in jobs.all_jobs())


def ensure_agent_current(t, force: bool = False, progress=None) -> dict:
    """Replace the target's agent when its build differs from this checkout."""
    if not _has(t, "agent"):
        return {"skipped": "no agent entry"}
    if not update.checkout_present():  # an installed copy cannot build or compare the agent
        return {"skipped": update.NO_CHECKOUT}
    want = update.agent_source_hash()
    try:
        reply = _agent_version(t)
    except (OSError, ftplib.Error, EOFError) as error:
        return {"skipped": f"agent unreachable: {error}"}
    version, build = update.parse_version(reply)
    if build == want and not force:
        return {"current": True, "version": version, "build": build}
    mine = update.checkout_agent_version()
    if not force and update.is_newer(version, mine):
        return {"current": False, "version": version, "build": build, "want": want,
                "skipped": f"agent {version} is newer than this checkout ({mine}): not downgraded "
                           "(update macdbg, or agent_update --force)"}
    if _jobs_running(t["id"]):
        return {"current": False, "build": build, "want": want,
                "skipped": "a job is running on this target; update later"}
    binary, why = update.current_agent_bin(progress=progress)
    if not binary:
        return {"current": False, "build": build, "want": want, "skipped": why}
    if progress:
        progress(f"updating agent on {t['id']}: {build or version} -> {want}")
    deployed = op_agent_deploy(t["id"], method="agent", binary=binary)
    reply = update.wait_for_agent(lambda: _agent_version(t), want, progress=progress)
    if not reply:
        raise OpError(f"agent on {t['id']} did not come back with build {want} "
                      f"(upload: {deployed.get('uploaded')}); check the Mac")
    return {"updated": True, "from": build or version, "to": want, "reply": reply}


def host_update_enabled() -> bool:
    """May this MCP server restart itself on new code? The same switch as for
    the agents, without the Macs' own."""
    return auto_update_enabled({})


def auto_update_enabled(t) -> bool:
    """Off with MACDBG_AUTO_UPDATE=0, "auto_update": false in targets.json, or
    in the target's agent entry (macdbg auto_update off [--target id])."""
    if os.environ.get("MACDBG_AUTO_UPDATE", "").strip().lower() in ("0", "false", "no", "off"):
        return False
    raw, _ = config.load_raw()
    return bool(raw.get("auto_update", True)) and bool(t.get("agent", {}).get("auto_update", True))


def _auto_update(t, progress=None) -> dict | None:
    if not auto_update_enabled(t):
        return None
    try:
        return ensure_agent_current(t, progress=progress)
    except OpError as error:
        return {"error": str(error)}


# ----------------------------------------------------------------------------------
# project registry
# ----------------------------------------------------------------------------------

@op("projects", "Registered projects (ports) and which one is current.")
def op_projects():
    current = None
    try:
        current = config.project()["id"]
    except config.ConfigError:
        pass
    return {"current": current, "selected": config.selected_project(),
            "cwd_project": config.project_for_dir(os.getcwd()),
            "projects": config.all_projects(), "fields": config.PROJECT_FIELDS}


_FIELD_PARAMS = dict(
    target=Param(str, None, config.PROJECT_FIELDS["target"]),
    mac_dir=Param(str, None, config.PROJECT_FIELDS["mac_dir"]),
    app=Param(str, None, config.PROJECT_FIELDS["app"]),
    repo=Param(str, None, config.PROJECT_FIELDS["repo"]),
    build=Param(str, None, config.PROJECT_FIELDS["build"]),
    logs=Param(list, None, config.PROJECT_FIELDS["logs"]),
    clean=Param(list, None, config.PROJECT_FIELDS["clean"]),
    launch=Param(str, None, config.PROJECT_FIELDS["launch"], ["agent", "launchappl"]),
    autotest_log=Param(str, None, config.PROJECT_FIELDS["autotest_log"]),
    options=Param(str, None, config.PROJECT_FIELDS["options"]),
    outputs=Param(list, None, config.PROJECT_FIELDS["outputs"]),
    sync=Param(list, None, config.PROJECT_FIELDS["sync"]),
    build_cmd=Param(str, None, config.PROJECT_FIELDS["build_cmd"]),
    data=Param(str, None, config.PROJECT_FIELDS["data"]),
    playtest_dir=Param(str, None, config.PROJECT_FIELDS["playtest_dir"]),
    game_dir=Param(str, None, config.PROJECT_FIELDS["game_dir"]),
    playtest_files=Param(str, None, config.PROJECT_FIELDS["playtest_files"]),
    playtest_keep=Param(list, None, config.PROJECT_FIELDS["playtest_keep"]),
    notes=Param(str, None, config.PROJECT_FIELDS["notes"]),
    title=Param(str, None, "display name"),
)


def _write_project(name, fields, create):
    raw = config.load_for_write()
    projects = raw.setdefault("projects", {})
    if create and name in projects:
        raise OpError(f"project {name!r} exists; use project_edit")
    if not create and name not in projects:
        raise OpError(f"unknown project {name!r}")
    fields = {k: v for k, v in fields.items() if v is not None}
    if "title" in fields:
        fields["name"] = fields.pop("title")
    _check_fields(fields)
    entry = projects.setdefault(name, {})
    for key, value in fields.items():
        if value in ("", []):
            entry.pop(key, None)  # empty value removes the field
        else:
            entry[key] = value
    if create:
        missing = [k for k in ("target", "app") if not entry.get(k)]
        if missing:
            raise OpError(f"missing fields: {missing}")
    config.save_raw(raw)
    return config.all_projects()[name]


@op("projects", "Register a project: where the port lives on the Mac (mac_dir, app) and on the "
    "host (repo, build, logs).", name=Param(str, REQUIRED, "short id, e.g. s4"), **_FIELD_PARAMS)
def op_project_add(name="", **fields):
    return _write_project(name, fields, create=True)


@op("projects", "Change fields of a project (empty string removes a field).",
    name=Param(str, REQUIRED, "project id"), **_FIELD_PARAMS)
def op_project_edit(name="", **fields):
    return _write_project(name, fields, create=False)


@op("projects", "Remove a project from the registry (nothing on the Mac is touched).",
    name=Param(str, REQUIRED, "project id"))
def op_project_remove(name=""):
    raw = config.load_for_write()
    if name not in raw.get("projects", {}):
        raise OpError(f"unknown project {name!r}")
    del raw["projects"][name]
    config.save_raw(raw)
    if config.selected_project() == name:
        config.save_state(project=None)
    return {"removed": name}


@op("projects", "Make a project the current one: saved on the host and sent to the target's "
    "agent (SITE PROJECT), so `LaunchAPPL -e tcp` uploads land in its Mac folder under its "
    "app name. Updates the agent first when it is outdated.",
    name=Param(str, REQUIRED, "project id"))
def op_project_select(name=""):
    p = _project(name, need_mac_dir=False)
    config.save_state(project=p["id"])
    out = {"selected": p["id"]}
    t = _target(p["target"])
    if not p.get("mac_dir"):
        out["agent"] = "mac_dir not set; selection saved on the host only"
    elif _has(t, "agent"):
        out["agent_update"] = _auto_update(t)
        try:
            with agent(t) as a:
                out["agent"] = a.site(_site_project(p))
        except (OSError, ftplib.Error, EOFError) as error:
            out["agent"] = f"not reachable ({error}); selection saved on the host only"
    return out


@op("projects", "State of a project: host build, files in its Mac folder, agent selection, "
    "whether the app runs.", project=PROJECT)
def op_project_status(project=None):
    p = _project(project, need_mac_dir=False)
    out = {"project": p}
    build = p.get("build")
    if build:
        out["build"] = ({"path": build, "bytes": os.path.getsize(build),
                         "modified": time.strftime("%Y-%m-%d %H:%M:%S",
                                                   time.localtime(os.path.getmtime(build)))}
                        if os.path.exists(build) else {"path": build, "missing": True})
    t = _target(p["target"])
    if not _has(t, "agent") or not p.get("mac_dir"):
        return out
    try:
        with agent(t) as a:
            a.root = ""  # mac_dir is an absolute agent path
            try:
                listing = {e.name: e for e in a.list(p["mac_dir"])}
            except ftplib.error_perm as error:
                listing, out["mac_dir_error"] = {}, str(error)
            out["remote"] = {name: ({"bytes": e.size, "type": e.type, "creator": e.creator}
                                    if (e := listing.get(name)) else None)
                             for name in [p["app"], *p["logs"]]}
            out["agent_project"] = a.site("PROJECT")
            try:
                out["autostart"] = a.site("AUTOSTART")
            except ftplib.error_perm:
                pass  # agent < 0.3
            out["running"] = [line.strip() for line in a.site("PS").splitlines()
                              if line.rstrip().endswith(" " + p["app"])]
    except (OSError, ftplib.Error, EOFError) as error:
        out["agent_error"] = str(error)
    return out


@op("projects", "Start the project's app automatically when the Mac boots (the agent, itself a "
    "Startup Item, launches it after `delay` seconds, with crash detection; agent restarts and "
    "updates do not relaunch it). enabled=false turns it off; now=true launches it right away "
    "to try the setting.", project=PROJECT,
    enabled=Param(bool, True, "on or off"), delay=Param(int, None, "seconds after boot (default 10)"),
    path=Param(str, None, "other app than <mac_dir>/<app> (agent path)"),
    now=Param(bool, False, "also launch it now"))
def op_project_autostart(project=None, enabled=True, delay=None, path=None, now=False):
    p = _project(project, need_mac_dir=enabled and not path)
    t = _target(p["target"])
    if not _has(t, "agent"):
        raise OpError(f"target {t['id']} has no agent (autostart needs MacDbgAgent)")
    out = {"project": p["id"], "target": t["id"], "agent_update": _auto_update(t)}
    with agent(t) as a:
        if delay is not None:
            a.site(f"PREF autostart_delay {int(delay)}")
        if enabled:
            out["agent"] = a.site(f"AUTOSTART ON {path or _rpath(p, p['app'])}")
        else:
            out["agent"] = a.site("AUTOSTART OFF")
        if now:
            out["launched"] = a.site("AUTOSTART NOW")
    return out


# ----------------------------------------------------------------------------------
# running a project
# ----------------------------------------------------------------------------------

def _rpath(p, name):
    return posixpath.join(p["mac_dir"], name)


def _app_psns(a, app) -> list[str]:
    return [line.split()[0] for line in a.site("PS").splitlines()
            if line.strip() and line.rstrip().endswith(" " + app)]


def _collect_logs(t, p, run_id, progress=None) -> dict:
    out, base = {}, p.get("repo")
    folder = runs.artifact_dir(run_id, base)
    with agent(t) as a:
        a.root = ""
        for name in p["logs"]:
            local = os.path.join(folder, name.replace("/", "_"))
            try:
                size = a.get(_rpath(p, name), local)
            except ftplib.error_perm:
                out[name] = None
                continue
            with open(local, "rb") as handle:
                text = handle.read().decode("mac_roman", "replace").replace("\r\n", "\n").replace("\r", "\n")
            out[name] = {"local": local, "bytes": size, "tail": text[-3000:]}
            if progress:
                progress(f"collected {name} ({size} bytes)")
    return out


def quit_app(a, psn: str, grace: float = 5.0) -> str:
    """Ask a process to quit: through the debug channel first when the client
    library is attached to it (a quit Apple event can wedge apps that do not
    handle it), then with the quit Apple event."""
    try:
        st = dict(x.split("=", 1) for x in a.site("DBG STATE").split() if "=" in x)
        if st.get("psn") == psn and st.get("state") == "running":
            a.site("DBG CMD quit")
            end = time.time() + grace
            while time.time() < end:
                time.sleep(0.5)
                if psn not in [line.split()[0] for line in a.site("PS").splitlines() if line.strip()]:
                    return "debug channel"
    except ftplib.Error:
        pass
    a.site(f"QUITAPP {psn}")
    return "apple event"


def launch_project(t, p, binary, method="agent", keep_logs=False, launch=True):
    """Select the project on the agent, quit a running copy, clean logs,
    upload the build and launch it. Returns (SITE PROJECT reply, psn)."""
    psn = None
    with agent(t) as a:
        a.root = ""
        selected = a.site(_site_project(p))
        running = _app_psns(a, p["app"])
        for old in running:
            quit_app(a, old)
        for _ in range(20 if running else 0):
            time.sleep(1)
            if not _app_psns(a, p["app"]):
                break
        else:
            if running:
                raise OpError(f"{p['app']} is still running after quit request ({running})")
        if not keep_logs:
            for name in p["clean"]:
                try:
                    a.delete(_rpath(p, name))
                except ftplib.error_perm:
                    pass
        if method == "agent":
            with open(binary, "rb") as handle:
                blob = handle.read()
            a.put(blob, _rpath(p, p["app"]), fork="MACB")
            if launch:
                psn = a.site(f"LAUNCH {_rpath(p, p['app'])}").split()[-1]
    return selected, psn


def crash_info(t, psn: str | None = None) -> dict:
    """What the debug area knows about the attached app (crash, last log
    lines); with psn only if that process was the attached one."""
    from . import ops_debug
    st = ops_debug.safe_state(t)
    if psn and st.get("psn") != psn:
        return {}
    if st.get("state") != "crashed":
        return {"debug_state": st.get("state")} if st.get("state") else {}
    try:
        lines, _, _ = ops_debug.read_log(t, max(0, st.get("log", 0) - 4000))
    except Exception:  # noqa: BLE001 - best effort
        lines = []
    return {"debug_state": "crashed", "app": st.get("app"), "last_log": lines[-40:]}


def _watch_run(t, p, run_id, psn, timeout, record=None, progress=None):
    """Job: wait until the app is gone, then fetch its logs into the run."""
    from . import ops_video
    try:
        out = _watch_app(t, p, run_id, psn, timeout, progress)
    finally:
        video = record and ops_video.stop_quietly(t, progress, project=p["id"], run=run_id)
        if video:
            runs.update(run_id, p.get("repo"), video=video)
    return {**out, "video": video} if video else out


def _watch_app(t, p, run_id, psn, timeout, progress=None):
    base, start, misses = p.get("repo"), time.time(), 0
    result = "exited"
    while True:
        if timeout and time.time() - start > timeout:
            result = "timeout (still running)"
            break
        try:
            with agent(t) as a:
                alive = psn in [line.split()[0] for line in a.site("PS").splitlines() if line.strip()]
            misses = 0
            if not alive:
                break
        except (OSError, ftplib.Error, EOFError):
            misses += 1
            if progress:
                progress(f"agent not answering ({misses})")
            if misses >= 10:
                result = "freeze (agent unreachable)"
                extra = {}
                if p.get("auto_power_cycle") or t.get("power", {}).get("auto"):
                    from . import ops_test
                    extra["power_cycle"] = ops_test.power_cycle(t, progress=progress)
                runs.update(run_id, base, result=result, seconds=round(time.time() - start),
                            ended=time.strftime("%Y-%m-%dT%H:%M:%S"), **extra)
                return {"result": result, **extra}
        time.sleep(3)
    crash = crash_info(t, psn) if result == "exited" else {}
    if crash.get("debug_state") == "crashed":
        result = "crashed"
    logs = _collect_logs(t, p, run_id, progress) if p["logs"] else {}
    record = runs.update(run_id, base, result=result, seconds=round(time.time() - start),
                         ended=time.strftime("%Y-%m-%dT%H:%M:%S"),
                         artifacts=[v["local"] for v in logs.values() if v], crash=crash or None)
    return {"result": record["result"], "seconds": record["seconds"], "logs": logs, **crash}


def _launchappl_project(t, p, binary, run_id, progress=None):
    host = t["agent"].get("host", t["host"])
    port = t["agent"].get("launchappl_port", 1984)
    start = time.time()
    result = launchappl.run(host, binary, port, progress=progress)
    logs = _collect_logs(t, p, run_id, progress) if p["logs"] else {}
    runs.update(run_id, p.get("repo"), result="exited" if result["ok"] else f"error {result['result']}",
                output=result["output"][-20000:], seconds=round(time.time() - start),
                ended=time.strftime("%Y-%m-%dT%H:%M:%S"),
                artifacts=[v["local"] for v in logs.values() if v])
    return {**result, "logs": logs}


@op("projects", "Run the current (or given) project on its Mac: update the agent if needed, "
    "select the project there, quit a running copy, delete old logs, upload the build into "
    "mac_dir as `app` and launch it. A background job waits for the app to quit and collects "
    "the logs into the project's run record (.macdbg/runs/<id>/).",
    project=PROJECT, binary=Param(str, None, "override the project's build"),
    method=Param(str, None, "agent or launchappl (default: project's launch)", ["agent", "launchappl"]),
    timeout=Param(float, 0.0, "stop watching after seconds (0 = until the app quits)"),
    wait=Param(float, 0.0, "seconds to block for the job before returning"),
    keep_logs=Param(bool, False, "do not delete the log files first"),
    record=Param(str, None, "record the run into its folder (video.mp4): doc (up to 30 pictures/s + sound) or "
                 "bench (few pictures, at most 0.5 percent of the time); launch method agent only", ["doc", "bench"]))
def op_project_run(project=None, binary=None, method=None, timeout=0.0, wait=0.0, keep_logs=False, record=None):
    from . import ops_video
    p = _project(project)
    t = _target(p["target"])
    if not _has(t, "agent"):
        raise OpError(f"project_run needs an agent on {t['id']} (use launchappl_run otherwise)")
    binary = os.path.abspath(binary or p.get("build") or "")
    if not os.path.isfile(binary):
        raise OpError(f"build not found: {binary} (set the project's build or pass binary)")
    method = method or p["launch"]
    out = {"project": p["id"], "target": t["id"], "method": method}
    out["agent_update"] = _auto_update(t)
    if record and method != "agent":
        raise OpError("record needs the launch method agent")
    mode, record = record, runs.new_run(t, f"project-{method}", binary, base=p.get("repo"), project=p["id"],
                                        app=_rpath(p, p["app"]))
    if mode:
        out["video"] = ops_video.video_start(
            t, os.path.join(runs.artifact_dir(record["id"], p.get("repo")), "video.mp4"), mode)
    try:
        out["agent"], psn = launch_project(t, p, binary, method, keep_logs)
    except BaseException as error:
        runs.update(record["id"], p.get("repo"), result=f"not started: {error}")
        if mode:
            ops_video.recording_stop(t)
        raise
    if method == "agent":
        record = runs.update(record["id"], p.get("repo"), psn=psn)
        job = jobs.start("project_run", t["id"], _watch_run, t, p, record["id"], psn, timeout, mode)
        out["psn"] = psn
    else:
        job = jobs.start("project_run", t["id"], _launchappl_project, t, p, binary, record["id"])
    if wait:
        jobs.wait(job.id, wait)
    out.update(job=job.as_dict(), run=record["id"])
    return out


@op("projects", "Fetch the project's log files from the Mac (into .macdbg/runs/<run>/ of its repo).",
    project=PROJECT, run=Param(str, None, "run id (default: latest of the project)"))
def op_project_logs(project=None, run=None):
    p = _project(project)
    t = _target(p["target"])
    record = runs.load(run, p.get("repo"))
    logs = _collect_logs(t, p, record["id"])
    runs.update(record["id"], p.get("repo"),
                artifacts=sorted(set(record.get("artifacts", [])) | {v["local"] for v in logs.values() if v}))
    return {"run": record["id"], "logs": logs}


# ----------------------------------------------------------------------------------
# framework version + self-update
# ----------------------------------------------------------------------------------

@op("framework", "Versions: host checkout (git), agent source build id, local agent build and, "
    "with probe, the agent build on each target.", probe=Param(bool, True, "ask the agents"),
    fetch=Param(bool, False, "git fetch to see whether updates are available"))
def op_framework_version(probe=True, fetch=False):
    from . import __version__
    out = {"host": __version__, "repo": update.REPO, "git": update.repo_state(fetch),
           "running_head": update.loaded_head(), "agent_sources": update.agent_source_hash(),
           "agent_build": update.build_id_of(update.AGENT_BIN),
           "restart_pending": update.RESTART_PENDING}
    if probe:
        out["targets"] = {}
        for key, t in config.all_targets().items():
            if not _has(t, "agent"):
                continue
            try:
                version, build = update.parse_version(_agent_version(t))
                out["targets"][key] = {"version": version, "build": build,
                                       "current": build == out["agent_sources"]}
            except (OSError, ftplib.Error, EOFError) as error:
                out["targets"][key] = {"error": str(error)}
    return out


@op("framework", "Automatic update on/off: the first access to a Mac replaces an older agent (never "
    "with an older build), and MCP servers restart on new host code. Without `state` it shows the "
    "setting; with --target it applies to that Mac only. MACDBG_AUTO_UPDATE=0 turns it off "
    "for one shell.", target=Param(str, None, "only this target (default: all)"),
    state=Param(str, None, "on or off (omit to show)", ["on", "off"]))
def op_auto_update(target=None, state=None):
    raw = config.load_for_write()
    if state is not None:
        if target:
            _target(target)  # must exist
            entry = raw.setdefault("targets", {}).setdefault(target, {})
            agent_entry = entry.setdefault("agent", {})
            if state == "on":
                agent_entry.pop("auto_update", None)
            else:
                agent_entry["auto_update"] = False
        elif state == "on":
            raw["auto_update"] = True
        else:
            raw["auto_update"] = False
        config.save_raw(raw)
    merged, _ = config.load_raw()
    out = {"global": bool(merged.get("auto_update", True)),
           "env_off": os.environ.get("MACDBG_AUTO_UPDATE", "").strip().lower() in ("0", "false", "no", "off"),
           "targets": {}}
    for key in ([target] if target else list(merged.get("targets", {}))):
        try:
            t = config.target(key)
        except config.ConfigError:
            continue
        if _has(t, "agent"):
            out["targets"][key] = "on" if auto_update_enabled(t) else "off"
    return out


@op("framework", "Replace the agent on a target when it does not match this checkout "
    "(force: always).", target=TARGET, force=Param(bool, False, "redeploy even if current"))
def op_agent_update(target=None, force=False):
    return ensure_agent_current(_target(target), force=force)


@op("framework", "Update the framework itself: git pull --ff-only (when an upstream exists and "
    "the tree is clean), unit tests, rebuild the agent, roll it out to the agents that differ "
    "(and answer), then restart this MCP server on the new code once it is idle.",
    pull=Param(bool, True, "git pull from upstream"), test=Param(bool, True, "run unit tests first"),
    deploy=Param(bool, True, "update the agents"), targets=Param(list, None, "target ids (default: all with agent)"),
    restart=Param(bool, True, "re-exec the MCP server when host code changed"))
def op_framework_update(pull=True, test=True, deploy=True, targets=None, restart=True):
    if not update.checkout_present():
        raise OpError(update.NO_CHECKOUT)
    steps = {}
    before = update.repo_state(fetch=pull)
    steps["git_before"] = before
    if pull:
        if not before.get("upstream"):
            steps["pull"] = "no upstream configured; using the local checkout"
        elif before["dirty"]:
            steps["pull"] = "working tree has changes; not pulling"
        elif before.get("behind"):
            proc = update.git("pull", "--ff-only", "--quiet", timeout=180)
            steps["pull"] = proc.stdout.strip() or proc.stderr.strip() or "pulled"
            if proc.returncode != 0:
                raise OpError(f"git pull failed: {proc.stderr.strip()}")
        else:
            steps["pull"] = "already current"
    after = update.repo_state()
    steps["git_after"] = after
    if test:
        ok, summary = update.run_tests()
        steps["tests"] = summary
        if not ok:
            raise OpError(f"unit tests fail, nothing deployed:\n{summary}")
    binary, why = update.current_agent_bin()
    steps["agent_build"] = {"binary": binary, "build": update.build_id_of(binary) if binary else None,
                            "note": why}
    if deploy:
        steps["deploy"] = {}
        names = targets or [k for k, t in config.all_targets().items() if _has(t, "agent")]
        for key in names:
            # a subprocess runs the freshly pulled host code
            proc = update.subprocess.run(
                [update.sys.executable, "-m", "macdbg", "--json", "agent_update", "--target", key],
                cwd=update.REPO, capture_output=True, text=True, timeout=600,
                env={**os.environ, "PYTHONPATH": update.REPO})
            steps["deploy"][key] = (proc.stdout.strip() or proc.stderr.strip())[-2000:]
    changed = after["head"] != update.loaded_head()
    if changed and restart:
        update.RESTART_PENDING = True
    steps["host_code_changed"] = changed
    steps["restart"] = ("MCP server restarts on the new code when idle" if changed and restart
                        else "not needed")
    return steps
