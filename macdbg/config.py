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


def load_raw() -> tuple[dict, str]:
    if os.path.exists(TARGETS_PATH):
        with open(TARGETS_PATH, encoding="utf-8") as handle:
            return json.load(handle), TARGETS_PATH
    if os.path.exists(LEGACY_PATH):
        with open(LEGACY_PATH, encoding="utf-8") as handle:
            return convert_legacy(json.load(handle)), LEGACY_PATH
    return {"targets": {}}, ""


def save_raw(raw: dict, path: str = TARGETS_PATH) -> str:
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
