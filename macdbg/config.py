"""Target registry: ~/.config/macdbg/targets.json (or $MACDBG_TARGETS).

Falls back to the classic-mac-hardware machines.json the ports already use,
so existing RumpusFTP + LaunchAPPLServer setups work without new config.
"""

from __future__ import annotations

import copy
import json
import os
import re

CONFIG_DIR = os.path.expanduser(os.environ.get("MACDBG_CONFIG_DIR", "~/.config/macdbg"))
TARGETS_PATH = os.environ.get("MACDBG_TARGETS", os.path.join(CONFIG_DIR, "targets.json"))
LEGACY_PATH = os.path.expanduser(os.environ.get(
    "MACHINES_CONFIG", "~/.config/classic-mac-hardware/machines.json"))

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(RuntimeError):
    pass


def _expand(value):
    if isinstance(value, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def convert_legacy(machines: dict) -> dict:
    """classic-mac-hardware machines.json -> macdbg targets."""
    targets = {}
    for key, machine in machines.items():
        ftp = machine.get("ftp", {})
        launch = machine.get("launchappl", {})
        system = machine.get("system", "")
        targets[key] = {
            "name": machine.get("name", key),
            "os": system.replace("Mac OS", "").strip(),
            "cpu": machine.get("cpu", ""),
            "ram": machine.get("ram", ""),
            "host": ftp.get("host") or launch.get("host", ""),
            "ftp": {"port": ftp.get("port", 21), "user": ftp.get("username", ""),
                    "password": ftp.get("password", "")},
            "launchappl": {"port": launch.get("port", 1984)} if launch else None,
            "notes": machine.get("notes", ""),
        }
        if targets[key]["launchappl"] is None:
            del targets[key]["launchappl"]
    return {"targets": targets}


def _legacy_targets() -> dict:
    try:
        with open(LEGACY_PATH, encoding="utf-8") as handle:
            return convert_legacy(json.load(handle))["targets"]
    except (OSError, ValueError):
        return {}


def load_raw(merged: bool = True) -> tuple[dict, str]:
    """targets.json; with "include_legacy" (default true) the machines of
    classic-mac-hardware are merged in underneath, so their passwords are not
    copied and targets.json only holds additions (agent, projects)."""
    if os.path.exists(TARGETS_PATH):
        with open(TARGETS_PATH, encoding="utf-8") as handle:
            raw = json.load(handle)
        if merged and raw.get("include_legacy", True):
            legacy = _legacy_targets()
            if legacy:
                raw = dict(raw)
                raw["targets"] = {key: _merge(legacy.get(key, {}), raw.get("targets", {}).get(key, {}))
                                  for key in {**legacy, **raw.get("targets", {})}}
        return raw, TARGETS_PATH
    if os.path.exists(LEGACY_PATH):
        with open(LEGACY_PATH, encoding="utf-8") as handle:
            return convert_legacy(json.load(handle)), LEGACY_PATH
    return {"targets": {}}, ""


def load_for_write() -> dict:
    """targets.json as stored (no legacy merge), for editing + save_raw."""
    if os.path.exists(TARGETS_PATH):
        raw, _ = load_raw(merged=False)
        return raw
    return {"targets": {}}


def strip_legacy(key: str, entry: dict) -> dict:
    """Only what differs from the classic-mac-hardware machine of the same
    name (so its password is not copied into targets.json)."""
    def diff(new, old):
        if isinstance(new, dict) and isinstance(old, dict):
            out = {k: diff(v, old.get(k)) for k, v in new.items() if v != old.get(k)}
            return out
        return new
    legacy = _legacy_targets().get(key)
    return diff(entry, legacy) if legacy else entry


def save_raw(raw: dict, path: str | None = None) -> str:
    path = path or TARGETS_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(raw, handle, indent=2)
        handle.write("\n")
    os.replace(tmp, path)
    return path


def resolve(raw: dict, key: str, seen: tuple = ()) -> dict:
    targets = raw.get("targets", {})
    if key not in targets:
        raise ConfigError(f"unknown target {key!r} (known: {', '.join(sorted(targets)) or 'none'})")
    entry = targets[key]
    parent = entry.get("extends")
    if parent:
        if parent in seen:
            raise ConfigError(f"extends loop at {key}")
        entry = _merge(resolve(raw, parent, seen + (key,)), {k: v for k, v in entry.items()
                                                             if k != "extends"})
    return entry


def target(key: str | None = None) -> dict:
    raw, source = load_raw()
    key = key or os.environ.get("MACDBG_TARGET") or raw.get("default")
    if not key:
        names = list(raw.get("targets", {}))
        if len(names) == 1:
            key = names[0]
        else:
            raise ConfigError("no target given and no default set "
                              f"(config: {source or TARGETS_PATH})")
    entry = _expand(resolve(raw, key))
    entry["id"] = key
    entry.setdefault("root", "")
    return entry


def all_targets() -> dict[str, dict]:
    raw, _ = load_raw()
    out = {}
    for key in raw.get("targets", {}):
        try:
            out[key] = target(key)
        except ConfigError:
            continue
    return out


def redact(entry: dict) -> dict:
    """Copy without passwords, for display."""
    def walk(value):
        if isinstance(value, dict):
            return {k: ("***" if "pass" in k.lower() and v else walk(v)) for k, v in value.items()}
        return value
    return walk(entry)


# ----------------------------------------------------------------------------------
# projects: which port is worked on, where it lives on the Mac and on the host
# ----------------------------------------------------------------------------------

STATE_PATH = os.environ.get("MACDBG_STATE", os.path.join(CONFIG_DIR, "state.json"))
PROJECT_FIELDS = {
    "target": "target id the project runs on",
    "mac_dir": "folder on the Mac (agent path, e.g. /Macintosh HD/Games/S4)",
    "app": "application file name in mac_dir (max. 31 characters)",
    "repo": "host checkout (run records and commits go there)",
    "build": "built app (.bin), relative to repo or absolute",
    "logs": "log files in mac_dir to collect after a run",
    "clean": "files in mac_dir deleted before a run (default: logs)",
    "launch": "agent (upload + launch, default) or launchappl (agent's LaunchAPPL port)",
    "autotest_log": "log in mac_dir where the app's autotest writes result= "
                    "(default: the *AUTOTEST.log in logs)",
    "options": "options.cfg the autotest starts from, relative to repo "
               "(default: <build folder>/<app> Bundle/options.cfg, then retro68/options.cfg)",
    "outputs": "further files in mac_dir fetched after an autotest (profiles, traces)",
    "sync": "port data files (relative to the build folder) uploaded before an autotest "
            "when their size differs",
    "build_cmd": "shell command (run in repo) that compiles the port for project_playtest "
                 "(default: cmake --build <build folder>)",
    "data": "folder with the game data, relative to the build folder "
            "(default: '<app> Bundle' next to the build)",
    "playtest_dir": "folder on the Mac for the playtest copy "
                    "(default: /<volume of mac_dir>/Playtest/<name>)",
    "playtest_dirs": "playtest folder per other target {target: folder} "
                     "(default: /<playtest_root of that target>/<name>)",
    "game_dir": "original game folder on this host (local only, never in a repo); playtest "
                "data missing from the build bundle comes from here",
    "playtest_files": "list of the data a playtest needs (patterns, '!' excludes), as file "
                      "relative to repo (default: macdbg-playtest.txt) or list",
    "playtest_keep": "files in the playtest folder never overwritten once there (settings, saves)",
    "notes": "free text",
}


def _state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def save_state(**fields) -> dict:
    state = _state()
    state.update(fields)
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2)
    os.replace(STATE_PATH + ".tmp", STATE_PATH)
    return state


def selected_project() -> str | None:
    return _state().get("project")


def _project_entry(raw: dict, key: str) -> dict:
    entry = _expand(copy.deepcopy(raw["projects"][key]))
    entry["id"] = key
    entry.setdefault("name", key)
    entry.setdefault("logs", [])
    entry.setdefault("launch", "agent")
    entry.setdefault("outputs", [])
    entry.setdefault("sync", [])
    entry.setdefault("playtest_keep", [])
    if entry.get("repo"):
        entry["repo"] = os.path.abspath(os.path.expanduser(entry["repo"]))
    if "clean" not in entry:
        entry["clean"] = list(entry["logs"])
    build = entry.get("build")
    if entry.get("game_dir"):
        entry["game_dir"] = os.path.abspath(os.path.expanduser(entry["game_dir"]))
    if build and entry.get("repo") and not os.path.isabs(os.path.expanduser(build)):
        entry["build"] = os.path.join(entry["repo"], build)
    elif build:
        entry["build"] = os.path.expanduser(build)
    return entry


def all_projects() -> dict[str, dict]:
    raw, _ = load_raw()
    return {key: _project_entry(raw, key) for key in raw.get("projects", {})}


def project_for_dir(path: str) -> str | None:
    """The registered project whose repo contains `path` (longest match)."""
    path = os.path.realpath(path)
    best, length = None, -1
    for key, entry in all_projects().items():
        repo = entry.get("repo")
        if not repo:
            continue
        repo = os.path.realpath(repo)
        if (path == repo or path.startswith(repo + os.sep)) and len(repo) > length:
            best, length = key, len(repo)
    return best


def project(key: str | None = None) -> dict:
    """Explicit name > $MACDBG_PROJECT_NAME > project whose repo holds the cwd
    > the selection saved by project_select."""
    raw, source = load_raw()
    projects = raw.get("projects", {})
    key = (key or os.environ.get("MACDBG_PROJECT_NAME") or project_for_dir(os.getcwd())
           or selected_project())
    if not key:
        raise ConfigError("no project given or selected (project_add / project_select)")
    if key not in projects:
        raise ConfigError(f"unknown project {key!r} (known: {', '.join(sorted(projects)) or 'none'})")
    return _project_entry(raw, key)
