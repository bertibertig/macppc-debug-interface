"""Ops around who uses a Mac (access.py). The user's own tick has none: it is
set at the Mac, in the TUI or with `macdbg in_use`."""

from __future__ import annotations

from . import access, config
from .ops import TARGET, OpError, Param, op


@op("access", "Which Macs are free: the user's tick (in use by the user, nobody else may touch the "
    "Mac) and the claims of sessions, ports and running jobs, and who waits for it. Asks only ticked Macs, whether "
    "the tick still stands; if such a Mac does not answer, `why` says how old the tick is.", target=TARGET)
def op_mac_access(target=None):
    targets = {target: config.target(target)} if target else config.all_targets()
    access.refresh(list(targets.values()))
    return {name: access.view(t) for name, t in targets.items()}


@op("access", "Reserve a Mac for this session (or its whole port): other sessions are refused until "
    "it is released or over. Take it only right before you test and for as short as you need; give it back "
    "with mac_release as soon as you are done, wait for something (build, user, other session) or are blocked. "
    f"At most {access.MAX_MINUTES:.0f} min; ends early after {access.IDLE / 60:.0f} min without use. Claiming again "
    "renews, but not while others wait. Running jobs reserve their Mac by themselves. Never overrides the "
    "user's tick.", target=TARGET,
    minutes=Param(float, 30.0, f"for how long, at most {access.MAX_MINUTES:.0f}"), note=Param(str, "", "what for, shown to others"),
    scope=Param(str, "session", "session, or project: every session of this port", ["session", "project"]),
    wait=Param(float, 0.0, "seconds to wait in the queue until the Mac is free (hold no other Mac meanwhile)"))
def op_mac_claim(target=None, minutes=30.0, note="", scope="session", wait=0.0):
    t = config.target(target)
    if minutes <= 0:
        raise OpError("minutes must be positive")
    if scope == "project" and not access.caller()["project"]:
        raise OpError("no project belongs to this folder: scope=session")
    access.claim(t, min(minutes, access.MAX_MINUTES), note, scope, wait)
    access.publish(t)
    return access.view(t)


@op("access", "Give back this session's reservation of a Mac, or its place in the queue. Do it the moment the "
    "test is done, and before you build, wait, ask the user or end your turn: others may be waiting.", target=TARGET)
def op_mac_release(target=None):
    t = config.target(target)
    released = access.release(t)
    access.publish(t)
    return {"released": released, **access.view(t)}
