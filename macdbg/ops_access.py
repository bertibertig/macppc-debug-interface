"""Ops around who uses a Mac (access.py). The user's own tick has none: it is
set at the Mac, in the TUI or with `macdbg in_use`."""

from __future__ import annotations

from . import access, config
from .ops import TARGET, OpError, Param, op


@op("access", "Which Macs are free: the user's tick (in use by the user, nobody else may touch the "
    "Mac) and the claims of sessions, ports and running jobs. Contacts no Mac.", target=TARGET)
def op_mac_access(target=None):
    targets = {target: config.target(target)} if target else config.all_targets()
    return {name: access.view(t) for name, t in targets.items()}


@op("access", "Reserve a Mac for this session (or its whole port): other sessions are refused until "
    "it is released or over. Claiming again renews. Running jobs reserve their Mac by themselves. "
    "Never overrides the user's tick.", target=TARGET,
    minutes=Param(float, 60.0, "for how long"), note=Param(str, "", "what for, shown to others"),
    scope=Param(str, "session", "session, or project: every session of this port", ["session", "project"]),
    wait=Param(float, 0.0, "seconds to wait until the Mac is free"))
def op_mac_claim(target=None, minutes=60.0, note="", scope="session", wait=0.0):
    t = config.target(target)
    if minutes <= 0:
        raise OpError("minutes must be positive")
    if scope == "project" and not access.caller()["project"]:
        raise OpError("no project belongs to this folder: scope=session")
    access.claim(t, minutes, note, scope, wait)
    access.publish(t)
    return access.view(t)


@op("access", "Give back this session's reservation of a Mac.", target=TARGET)
def op_mac_release(target=None):
    t = config.target(target)
    released = access.release(t)
    access.publish(t)
    return {"released": released, **access.view(t)}
