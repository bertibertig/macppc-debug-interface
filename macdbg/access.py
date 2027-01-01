"""Who may use a Mac right now: the user's tick and the claims of sessions.

The user's tick ("I am using this Mac", TUI key space, `macdbg in_use on`)
beats everything: while it is set no session, script or job reaches the Mac.
Only the user sets and clears it, here or at the Mac itself; there is no MCP
tool for it.

Below it are claims: a session (or a whole port, scope=project) reserves a
Mac for some minutes, a running job for as long as it runs. Others are
refused until the claim is released or over.

No Mac stands idle while somebody waits for it:
- a claim is short (MAX_MINUTES) and ends early when its session has not used
  the Mac for IDLE seconds (running jobs count as use);
- who waits stands in a queue, first come first served. Its head gets the freed
  Mac before anybody else, but must take it within TURN seconds;
- while others wait, a claim cannot be extended, and its session is told with
  every answer that somebody waits (notes);
- a session that waits holds no other Mac, so two sessions never wait for each
  other.

The check sits in the connections (FTP/agent, ssh, VNC, LaunchAPPL, port
probes), before every command, so it also stops what already runs. State:
access.json next to targets.json, shared by all macdbg processes of this host.

At the Mac: agents from 0.4.0 on show tick and claims below their log, and the
user can set the tick and cancel the claims there. Every new connection to an
agent brings both sides in step (sync), as does the TUI every few seconds; the
agent itself refuses everybody but the user while the tick is set. For each
agent we remember the tick both sides last agreed on ("agreed"), so that a
change on either side is told from the old state on the other. A session whose
claim the user took away is barred until it claims the Mac again.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import fcntl
import ftplib
import hashlib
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
_asked: dict[str, float] = {}  # until when a refusal does not make us ask the Mac again
BARRED_FOR = 24 * 3600
AGENT_SINCE = (0, 4, 0)
SHOWN = 6  # claims the agent has room for
MAX_MINUTES = 60.0  # longest claim; renewed only while nobody waits
IDLE = 600.0  # a claim not used for so long is over
TURN = 120.0  # the head of the queue takes the free Mac within this time
PLACE = 600.0  # a place in the queue is kept so long after the last sign of its session
TOUCH = 30.0  # how often the use of a claim is written down


HOW_TO_WAIT = (" - wait in the queue with mac_claim(wait=seconds); for long waits run `macdbg mac_claim --target ... "
               "--wait 3600` as a background command, which ends when it is your turn, and do other work "
               "meanwhile")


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
        state = _tidy(_load())
        yield state
        state = {k: {name: value for name, value in mac.items() if value} for k, mac in state.items()}
        state = {k: mac for k, mac in state.items() if mac}
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=1)
        os.replace(path + ".tmp", path)


# ----------------------------------------------------------------------------------
# Macs and callers
# ----------------------------------------------------------------------------------

def mac_key(t: dict) -> str:
    """The Mac behind a target: systems and entries of one Mac share it."""
    return t.get("machine") or t.get("host") or t["id"]


def key_of_address(host: str, port: int | None) -> str | None:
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


def _tidy(state: dict) -> dict:
    """Drops what is over: claims, places in the queue, old notes. Starts the
    turn of the queue's head once the Mac is free."""
    now = time.time()
    for mac in state.values():
        live = [c for c in mac.get("claims", []) if _live(c)]
        working = {c["session"] for c in live if c.get("pid")}
        idle = [c for c in live if c.get("used") and c["used"] + IDLE <= now and c["session"] not in working]
        lapsed = [b for b in mac.get("lapsed", []) if b["at"] > now - BARRED_FOR]
        for c in mac.get("claims", []):
            if not c.get("pid") and c["session"] != "user" and (c in idle or c not in live):
                lapsed.append({"session": c["session"], "at": now, "idle": c in idle})
        mac["lapsed"] = lapsed
        mac["claims"] = [c for c in live if c not in idle]
        mac["barred"] = [b for b in mac.get("barred", []) if b["at"] > now - BARRED_FOR]
        queue = [w for w in mac.get("queue", []) if w["seen"] + PLACE > now
                 and not (w.get("offered") and w["offered"] + TURN <= now)]
        for place, waiter in enumerate(queue):
            if place or mac["claims"] or mac.get("user"):
                waiter.pop("offered", None)
            else:
                waiter.setdefault("offered", now)
        mac["queue"] = queue
    return state


def _now() -> dict:
    """The state as it counts now, for reading."""
    return _tidy(_load())


def _mine(claim: dict, me: dict) -> bool:
    if claim["session"] == me["session"]:
        return True
    return claim.get("scope") == "project" and bool(me["project"]) and claim["project"] == me["project"]


def _who(claim: dict) -> str:
    if claim["session"] == "user":
        return "the user's own job"
    session = claim["session"]
    session = session if session.startswith("process ") else f"session {session[:8]}"
    if not claim.get("project"):
        return session
    return claim["project"] + ("" if claim.get("scope") == "project" else f" ({session})")


def describe(claim: dict) -> str:
    text = f"{_who(claim)}: {claim.get('note') or 'reserved'}"
    if claim.get("until"):
        text += f", {max(1, round((claim['until'] - time.time()) / 60))} min left"
    return text


# ----------------------------------------------------------------------------------
# the check
# ----------------------------------------------------------------------------------

def _waiting(mac: dict, me: dict) -> list[dict]:
    return [w for w in mac.get("queue", []) if not _mine(w, me)]


def _waiter(entry: dict) -> str:
    return (f"{_who(entry)}: {entry.get('note') or 'no note'}, "
            f"for {round((time.time() - entry['since']) / 60)} min")


def _reservations(mac: dict, me: dict) -> list[dict]:
    return [c for c in mac.get("claims", []) if not c.get("pid") and _mine(c, me)]


def _refusal(key: str, state: dict, me: dict, reserve: bool = False) -> str | None:
    """Why the caller may not use the Mac; reserve: may not reserve it (a
    running job alone is no reason to pass those who wait)."""
    mac = state.get(key, {})
    if mac.get("user"):
        note = mac["user"].get("note")
        return (f"{key} is in use by the user" + (f" ({note})" if note else "") +
                " - do not use it until the user unticks it at the Mac, in the TUI or with `macdbg in_use off`" +
                _tick_age(key, mac["user"]))
    if any(_mine(b, me) for b in mac.get("barred", [])):
        return (f"the user took {key} away from this session (reservation cancelled) - stop what you do there "
                "and ask the user; only when the user agrees, start again with mac_claim")
    others = [c for c in mac.get("claims", []) if _live(c) and not _mine(c, me)]
    if others:
        return (f"{key} is reserved by " + "; ".join(describe(c) for c in others) +
                HOW_TO_WAIT)
    queue = mac.get("queue", [])
    holds = _reservations(mac, me) if reserve else [c for c in mac.get("claims", []) if _mine(c, me)]
    if queue and not holds and not _mine(queue[0], me):
        return f"{key} is free, but others waited for it first; next is {_waiter(queue[0])}" + HOW_TO_WAIT
    return None


def _tick_age(key: str, tick: dict) -> str:
    """A warning when the tick may be out of date: the user could have cleared
    it at the Mac, which has not been reached since."""
    age = time.time() - max(tick.get("seen", 0), tick.get("since", 0))
    if age < 2 * TOUCH or not _agents_of(key):  # without an agent the tick exists only here
        return ""
    return (f" (as of {round(age / 60)} min ago, the Mac could not be asked since: the user may have cleared it "
            "there; ask the user)")


def _touch(key: str, state: dict, me: dict):
    """The caller uses its claim."""
    old = time.time() - TOUCH
    if any(c.get("used", old) < old for c in _reservations(state.get(key, {}), me)):
        with _edit() as state:
            for c in _reservations(state.get(key, {}), me):
                c["used"] = time.time()


def notes() -> list[str]:
    """What the calling session has to know about its claims: who waits for
    them, and which ended without its doing (told once)."""
    if is_user():
        return []
    me, out = caller(), []
    state = _now()
    for key, mac in state.items():
        waiting = _waiting(mac, me)
        if waiting and _reservations(mac, me):
            out.append(f"{key}: others wait for this Mac ({'; '.join(_waiter(w) for w in waiting)}). Call "
                       "mac_release as soon as your test is done, and before you build, think, wait or ask the user.")
    if any(b["session"] == me["session"] for mac in state.values() for b in mac.get("lapsed", [])):
        with _edit() as state:
            for key, mac in state.items():
                gone = [b for b in mac.get("lapsed", []) if b["session"] == me["session"]]
                mac["lapsed"] = [b for b in mac.get("lapsed", []) if b not in gone]
                if gone and not _reservations(mac, me):
                    why = f"not used for {round(IDLE / 60)} min" if gone[-1]["idle"] else "its time was up"
                    out.append(f"{key}: your reservation ended ({why}). Others may have used the Mac since; "
                               "reserve it again with mac_claim before you go on testing.")
    return out


def check_address(host: str, port: int | None = None):
    """Raises MacInUse when the caller may not talk to this address now."""
    if is_user():
        return
    if not _load():
        return
    key = key_of_address(host, port)
    if key is not None:
        _check(key)


def check(t: dict):
    """The same for a target (what does not go to its address: power, wake)."""
    if not is_user():
        _check(mac_key(t))


def _check(key: str):
    me, state = caller(), _now()
    if _refusal(key, state, me):
        _ask_mac(key)
        with _edit() as state:  # written down: the turn of the queue's head starts
            refusal = _refusal(key, state, me)
        if refusal:
            raise MacInUse(refusal)
    _touch(key, state, me)


# ----------------------------------------------------------------------------------
# in step with the Mac
# ----------------------------------------------------------------------------------

def has_panel(welcome: str) -> bool:
    """The agent behind this greeting knows SITE ACCESS."""
    word = welcome.partition("MacDbgAgent ")[2].split(" ")[0]
    try:
        return tuple(int(n) for n in word.split(".")) >= AGENT_SINCE
    except ValueError:
        return False


def refusal_of(reply: str) -> str | None:
    """What the agent's refusal means, None for any other reply."""
    if "MACDBG-IN-USE" in reply:
        return "the user has ticked this Mac at the Mac itself - do not use it until the user clears the tick"
    if "MACDBG-CANCELLED" in reply:
        return ("the user cancelled the reservation at the Mac - stop what you do there and ask the user; "
                "only when the user agrees, start again with mac_claim")
    return None


def _revision(claims: list[dict]) -> str:
    text = json.dumps([[c["id"], c.get("until"), c.get("note"), c.get("scope")] for c in claims])
    return hashlib.sha1(text.encode()).hexdigest()[:12] if claims else "empty"


def _bar(mac: dict, claim: dict):
    if claim["session"] != "user":
        mac.setdefault("barred", []).append({"session": claim["session"], "project": claim.get("project", ""),
                                             "scope": claim.get("scope"), "at": time.time()})


def sync(ftp: ftplib.FTP, key: str):
    """Tick and claims over an open agent connection: takes over what the user
    changed at the Mac and sends it what changed here."""
    told = {"cancelled": []}
    for line in ftp.sendcmd("SITE ACCESS").splitlines()[1:-1]:
        name, _, value = line.strip().partition("=")
        if name == "cancelled":
            told[name].append(value)
        else:
            told[name] = value
    at_mac, agent_id = told.get("user") == "1", told.get("id", "")

    def in_step(state):
        mac = state.get(key, {})
        return (mac.get("agreed", {}).get(agent_id) == at_mac == bool(mac.get("user"))
                and not any(c["id"] in told["cancelled"] for c in mac.get("claims", [])))
    if not in_step(_load()):
        with _edit() as state:
            mac = state.setdefault(key, {})
            agreed, here = mac.setdefault("agreed", {}), bool(mac.get("user"))
            # never met before: whoever has the tick set is right
            tick = (at_mac or here) if agent_id not in agreed else at_mac if at_mac != agreed[agent_id] else here
            if tick and not here:
                mac["user"] = {"since": time.time(), "note": "ticked at the Mac"}
            elif not tick:
                mac.pop("user", None)
            if tick == at_mac:
                agreed[agent_id] = tick
            for claim in [c for c in mac.get("claims", []) if c["id"] in told["cancelled"]]:
                mac["claims"].remove(claim)
                _bar(mac, claim)
        if tick != at_mac:
            with contextlib.suppress(ftplib.error_perm):  # changed there meanwhile: next time
                ftp.sendcmd(f"SITE ACCESS TICK {int(at_mac)} {int(tick)}")
                with _edit() as state:
                    state.setdefault(key, {}).setdefault("agreed", {})[agent_id] = tick
    mac = _load().get(key, {})
    if mac.get("user", {}).get("seen", 0) < time.time() - TOUCH and mac.get("agreed", {}).get(agent_id):
        with _edit() as state:  # the tick stands on both sides as of now
            if state.get(key, {}).get("user"):
                state[key]["user"]["seen"] = time.time()
    claims = _now().get(key, {}).get("claims", [])[:SHOWN]
    revision = _revision(claims)
    if revision != told.get("rev") or told["cancelled"]:
        now = time.time()
        ftp.sendcmd(f"SITE ACCESS LIST {revision} {len(claims)}")
        for index, claim in enumerate(claims):
            left = max(1, round(claim["until"] - now)) if claim.get("until") else 0
            fields = [int(index == len(claims) - 1), claim["id"], left, max(0, round(now - claim["since"])),
                      _plain(_who(claim), 47), _plain(claim.get("note") or "reserved", 71)]
            ftp.sendcmd("SITE ACCESS CLAIM " + "\t".join(str(f) for f in fields))


def _plain(text: str, length: int) -> str:
    text = " ".join(text.split()).encode("mac_roman", "replace").decode("mac_roman")
    return text[:length]


def _agents_of(key: str) -> list[dict]:
    seen, out = set(), []
    for t in config.all_targets().values():
        if mac_key(t) == key and isinstance(t.get("agent"), dict):
            address = (t["agent"].get("host", t.get("host")), t["agent"].get("port", 2121))
            if address not in seen:
                seen.add(address)
                out.append(t)
    return out


def exchange(key: str, timeout: float = 3.0) -> str:
    """Brings the Mac in step over a connection of its own that does nothing
    else: ok, old (agent without the panel) or away. Never raises for a Mac
    that does not answer."""
    result = "away"
    for t in _agents_of(key):
        a = t["agent"]
        ftp = ftplib.FTP(timeout=timeout, encoding="mac_roman")
        try:
            ftp.connect(a.get("host", t.get("host")), a.get("port", 2121))
            if not has_panel(ftp.getwelcome()):
                result = "old"
                continue
            ftp.login(a.get("user", "macdbg"), a.get("password", "") or "macdbg@")
            sync(ftp, key)
            ftp.quit()
            return "ok"
        except (OSError, EOFError, ftplib.Error):
            continue
        finally:
            ftp.close()
    return result


def _ask_mac(key: str):
    """Before a refusal: the user may have cleared it at the Mac."""
    if time.time() < _asked.get(key, 0):
        return
    _asked[key] = time.time() + 15
    # not often: whoever has it may be measuring, and an old agent has nothing to tell
    _asked[key] = time.time() + {"old": 300, "away": 30}.get(exchange(key), 15)


def refresh(targets: list[dict]):
    """Asks the Macs that are ticked here whether they still are: a tick
    cleared at the Mac is known only after the next contact. Nobody measures on
    a ticked Mac, so this disturbs nothing; the others are left alone."""
    state = _load()
    keys = {key for key in map(mac_key, targets) if state.get(key, {}).get("user")}
    if keys:
        with concurrent.futures.ThreadPoolExecutor(len(keys)) as pool:
            list(pool.map(_ask_mac, keys))


def publish(t: dict):
    """Shows a change made here at the Mac at once, if it answers."""
    exchange(mac_key(t))


# ----------------------------------------------------------------------------------
# changing it
# ----------------------------------------------------------------------------------

def job_on(t: dict) -> bool:
    """A job or autotest of any process runs on this Mac."""
    return any(c.get("pid") for c in _now().get(mac_key(t), {}).get("claims", []))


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
    """Reserves the Mac for the caller and returns the claim's id. With wait
    the caller stands in the queue, and keeps its place for a while when it
    has to give up; it may not hold another Mac meanwhile."""
    key, me, end = mac_key(t), caller(), time.time() + wait
    since = time.time()
    while True:
        with _edit() as state:
            if not job and me["session"] != "user":  # asks for it anew: no longer barred
                mac = state.get(key, {})
                mac["barred"] = [b for b in mac.get("barred", []) if not _mine(b, me)]
            refusal = None if me["session"] == "user" else _refusal(key, state, me, reserve=not job)
            if refusal is None:
                mac = state.setdefault(key, {})
                own = _reservations(mac, me)
                entry = {**me, "id": f"{os.getpid()}-{next(_counter)}", "scope": scope, "note": note,
                         "since": time.time()}
                if job:
                    entry["pid"] = os.getpid()
                if minutes:
                    entry["until"] = time.time() + minutes * 60
                    if not job and own and _waiting(mac, me):  # not at the cost of those who wait
                        entry["until"] = min(entry["until"], max(c.get("until", 0) for c in own) or entry["until"])
                if not job and me["session"] != "user":
                    entry["used"] = time.time()
                claims = mac.setdefault("claims", [])
                mac["queue"] = [w for w in mac.get("queue", []) if w["session"] != me["session"]]
                if not job:  # claiming again renews
                    mac["lapsed"] = [b for b in mac.get("lapsed", []) if b["session"] != me["session"]]
                    claims[:] = [c for c in claims if c.get("pid") or c["session"] != me["session"]]
                claims.append(entry)
                return entry["id"]
            if wait > 0:
                held = [k for k, m in state.items() if k != key and any(
                    c["session"] == me["session"] and not c.get("pid") for c in m.get("claims", []))]
                queue = state.setdefault(key, {}).setdefault("queue", [])
                place = next((w for w in queue if w["session"] == me["session"]), None)
                if held:
                    if place:
                        queue.remove(place)
                else:
                    if place is None:
                        place = {"since": since}
                        queue.append(place)
                    place.update(me, scope=scope, note=note, seen=time.time())
        if wait > 0 and held:
            raise MacInUse(f"{refusal}. You hold {', '.join(held)}: whoever waits holds no other Mac (two sessions "
                           "could wait for each other for ever). Call mac_release for it first, then wait.")
        _ask_mac(key)
        if _refusal(key, _now(), me, reserve=not job) is None:
            continue
        if time.time() >= end:
            raise MacInUse(refusal)
        time.sleep(min(2.0, max(0.1, end - time.time())))


def release(t: dict, claim_id: str | None = None, everyone: bool = False) -> int:
    """Gives back one claim, or the caller's reservations (not its running
    jobs) and its place in the queue; everyone: the user takes all claims away,
    and their sessions stop."""
    if everyone and not is_user():
        raise MacInUse("only the user takes away the claims of others")
    me = caller()
    with _edit() as state:
        mac = state.get(mac_key(t), {})
        claims = mac.get("claims", [])
        if everyone:
            for c in claims:
                _bar(mac, c)
        keep = [c for c in claims if not (
            everyone or (c["id"] == claim_id if claim_id else not c.get("pid") and _mine(c, me)))]
        gone = len(claims) - len(keep)
        claims[:] = keep
        if claim_id:  # the end of a job is use, too
            for c in _reservations(mac, me):
                if "used" in c:
                    c["used"] = time.time()
        elif not everyone:
            mac["queue"] = [w for w in mac.get("queue", []) if w["session"] != me["session"]]
    return gone


@contextlib.contextmanager
def using(t: dict, note: str):
    """Reserves the Mac for a stretch of code."""
    claim_id = claim(t, note=note, job=True)
    try:
        yield
    finally:
        release(t, claim_id)
        publish(t)


def view(t: dict) -> dict:
    """{user: tick or None, claims: [...], waiting: [...], free: may the caller use it}"""
    state = _now()
    key = mac_key(t)
    mac = state.get(key, {})
    refusal = None if is_user() else _refusal(key, state, caller())
    return {"mac": key, "user": mac.get("user"),
            "claims": [describe(c) for c in mac.get("claims", [])],
            "waiting": [_waiter(w) for w in mac.get("queue", [])],
            "free": refusal is None, "why": refusal}
