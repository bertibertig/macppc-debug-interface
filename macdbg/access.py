"""Who may use a Mac right now: the user's tick and the claims of sessions.

The user's tick ("I am using this Mac", TUI key space, `macdbg in_use on`)
beats everything: while it is set no session, script or job reaches the Mac.
Only the user sets and clears it; there is no MCP tool for it.

Below it are claims: a session (or a whole port, scope=project) reserves a
Mac for some minutes, a running job for as long as it runs. Others are
refused until the claim is released or over.

The check sits in the connections (FTP/agent, ssh, VNC, LaunchAPPL, port
probes), before every command, so it also stops what already runs. State:
access.json next to targets.json, shared by all macdbg processes of this host.
"""

from __future__ import annotations

import contextlib
import fcntl
import itertools
import json
import os
import sys
import time

from . import config

ACT_AS_USER = False  # the TUI: what is done there, the user does
_LOOPBACK = ("127.0.0.1", "localhost", "::1")
_BACKENDS = ("agent", "ftp", "ssh", "vnc", "launchappl")
_counter = itertools.count(1)


class MacInUse(RuntimeError):
    """The Mac is not free for the caller."""


def _path() -> str:
    return os.path.join(os.path.dirname(config.TARGETS_PATH) or ".", "access.json")


def _load() -> dict:
    # A broken file raises: better no access than one the user has ruled out.
    try:
        with open(_path(), encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return {}


@contextlib.contextmanager
def _edit():
    """The state for changing, one process at a time."""
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _load()
        for mac in state.values():
            mac["claims"] = [c for c in mac.get("claims", []) if _live(c)]
        yield state
        state = {k: v for k, v in state.items() if v.get("user") or v.get("claims")}
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=1)
        os.replace(path + ".tmp", path)


# ----------------------------------------------------------------------------------
# Macs and callers
# ----------------------------------------------------------------------------------

def mac_key(t: dict) -> str:
    """The Mac behind a target: systems and entries of one Mac share it."""
    return t.get("machine") or t.get("host") or t["id"]


def _key_of_address(host: str, port: int | None) -> str | None:
    for t in config.all_targets().values():
        for backend in _BACKENDS:
            b = t.get(backend)
            if not isinstance(b, dict) or b.get("host", t.get("host")) != host:
                continue
            if host in _LOOPBACK and port is not None and b.get("port") not in (None, port):
                continue  # other programs on this host are not that emulator
            return mac_key(t)
    return None


def is_user() -> bool:
    """The user in person: the TUI, or macdbg typed into a terminal."""
    if ACT_AS_USER:
        return True
    if any(os.environ.get(v) for v in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "MACDBG_SESSION")):
        return False
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def caller() -> dict:
    session = os.environ.get("MACDBG_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    project = os.environ.get("MACDBG_PROJECT_NAME")
    if not project:
        with contextlib.suppress(OSError, config.ConfigError):
            project = config.project_for_dir(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if is_user():
        session = "user"
    return {"session": session or f"process {os.getpid()}", "project": project or ""}


def _live(claim: dict) -> bool:
    if claim.get("until") and claim["until"] <= time.time():
        return False
    if claim.get("pid"):  # a job's: gone with its process
        try:
            os.kill(claim["pid"], 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
    return True


def _mine(claim: dict, me: dict) -> bool:
    if claim["session"] == me["session"]:
        return True
    return claim.get("scope") == "project" and bool(me["project"]) and claim["project"] == me["project"]


def describe(claim: dict) -> str:
    who = claim.get("project") or "a session"
    if claim["session"] == "user":
        who = "the user's own job"
    elif claim.get("scope") != "project":
        who += f" (session {claim['session'][:8]})"
    text = f"{who}: {claim.get('note') or 'reserved'}"
    if claim.get("until"):
        text += f", {max(1, round((claim['until'] - time.time()) / 60))} min left"
    return text


# ----------------------------------------------------------------------------------
# the check
# ----------------------------------------------------------------------------------

def _refusal(key: str, state: dict, me: dict) -> str | None:
    mac = state.get(key, {})
    if mac.get("user"):
        note = mac["user"].get("note")
        return (f"{key} is in use by the user" + (f" ({note})" if note else "") +
                " - do not use it until the user unticks it in the TUI (or `macdbg in_use off`)")
    others = [c for c in mac.get("claims", []) if _live(c) and not _mine(c, me)]
    if others:
        return (f"{key} is reserved by " + "; ".join(describe(c) for c in others) +
                " - wait with mac_claim(wait=seconds), or ask the user")
    return None


def check_address(host: str, port: int | None = None):
    """Raises MacInUse when the caller may not talk to this address now."""
    if is_user():
        return
    state = _load()
    if not state:
        return
    key = _key_of_address(host, port)
    if key is None:
        return
    refusal = _refusal(key, state, caller())
    if refusal:
        raise MacInUse(refusal)


def check(t: dict):
    """The same for a target (what does not go to its address: power, wake)."""
    if is_user():
        return
    refusal = _refusal(mac_key(t), _load(), caller())
    if refusal:
        raise MacInUse(refusal)


# ----------------------------------------------------------------------------------
# changing it
# ----------------------------------------------------------------------------------

def user_has(t: dict) -> bool:
    return bool(_load().get(mac_key(t), {}).get("user"))


def set_user(t: dict, on: bool, note: str = ""):
    """The user's tick. Callers make sure that it is the user."""
    if not is_user():
        raise MacInUse("only the user sets or clears this tick: in the TUI (space), or with "
                       "`macdbg in_use` typed into a terminal")
    with _edit() as state:
        mac = state.setdefault(mac_key(t), {})
        if on:
            mac["user"] = {"since": time.time(), "note": note}
        else:
            mac.pop("user", None)


def claim(t: dict, minutes: float | None = None, note: str = "", scope: str = "session",
          wait: float = 0.0, job: bool = False) -> str:
    """Reserves the Mac for the caller and returns the claim's id."""
    key, me, end = mac_key(t), caller(), time.time() + wait
    while True:
        with _edit() as state:
            refusal = None if me["session"] == "user" else _refusal(key, state, me)
            if refusal is None:
                entry = {**me, "id": f"{os.getpid()}-{next(_counter)}", "scope": scope, "note": note,
                         "since": time.time()}
                if job:
                    entry["pid"] = os.getpid()
                if minutes:
                    entry["until"] = time.time() + minutes * 60
                claims = state.setdefault(key, {}).setdefault("claims", [])
                if not job:  # claiming again renews
                    claims[:] = [c for c in claims if c.get("pid") or c["session"] != me["session"]]
                claims.append(entry)
                return entry["id"]
        if time.time() >= end:
            raise MacInUse(refusal)
        time.sleep(min(2.0, max(0.1, end - time.time())))


def release(t: dict, claim_id: str | None = None, everyone: bool = False) -> int:
    """Gives back one claim, or the caller's reservations (not its running
    jobs); everyone: the user takes all of them away."""
    if everyone and not is_user():
        raise MacInUse("only the user takes away the claims of others")
    me = caller()
    with _edit() as state:
        claims = state.get(mac_key(t), {}).get("claims", [])
        keep = [c for c in claims if not (
            everyone or (c["id"] == claim_id if claim_id else not c.get("pid") and _mine(c, me)))]
        gone = len(claims) - len(keep)
        claims[:] = keep
    return gone


@contextlib.contextmanager
def using(t: dict, note: str):
    """Reserves the Mac for a stretch of code."""
    claim_id = claim(t, note=note, job=True)
    try:
        yield
    finally:
        release(t, claim_id)


def view(t: dict) -> dict:
    """{user: tick or None, claims: [...], free: may the caller use it}"""
    state = _load()
    key = mac_key(t)
    mac = state.get(key, {})
    refusal = None if is_user() else _refusal(key, state, caller())
    return {"mac": key, "user": mac.get("user"),
            "claims": [describe(c) for c in mac.get("claims", []) if _live(c)],
            "free": refusal is None, "why": refusal}
