"""Debug channel to apps linked with the macdbg client library (live log,
checkpoints, variables, commands, memory history, profiler) and input
recording/replay. Registered into ops.OPS on import."""

from __future__ import annotations

import ftplib
import json
import os
import re
import subprocess
import time

from . import config, runs
from .ops import REQUIRED, OpError, Param, _target, agent, op

DTARGET = Param(str, None, "target id (default: the current project's target, else the default)")

# Mac virtual key codes (US layout) for scripts: names and characters
KEYNAMES = {"return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "backspace": 51,
            "escape": 53, "esc": 53, "cmd": 55, "shift": 56, "caps": 57, "option": 58,
            "control": 59, "left": 123, "right": 124, "down": 125, "up": 126, "f1": 122,
            "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
            "f10": 109, "f11": 103, "f12": 111, "home": 115, "end": 119, "pageup": 116,
            "pagedown": 121, "fwddelete": 117}
_ROW = "asdfhgzxcv\0bqweryt123465=97-80]ou[ip\rlj'k;\\,/nm.\t `"
CHARCODES = {c: i for i, c in enumerate(_ROW) if c != "\0"}
MODBITS = {"cmd": 0x100, "shift": 0x200, "caps": 0x400, "option": 0x800, "control": 0x1000}
MODKEYS = {55: "cmd", 56: "shift", 57: "caps", 58: "option", 59: "control"}


def dbg_target(target=None) -> dict:
    if target:
        return _target(target)
    try:
        return _target(config.project()["target"])
    except config.ConfigError:
        return _target(None)


def _lines(reply: str) -> tuple[str, list[str], str]:
    """Raw multi-line SITE reply -> (first line, body lines, last line),
    without reply codes."""
    parts = reply.splitlines()

    def code(line):
        return line[4:] if re.match(r"^\d{3}[ -]", line) else line
    if len(parts) == 1:
        return code(parts[0]), [], code(parts[0])
    return code(parts[0]), [p[1:] if p.startswith(" ") else p for p in parts[1:-1]], code(parts[-1])


def raw(t, command: str) -> str:
    with agent(t) as a:
        return a.site_raw(command)


def _kv(text: str) -> dict:
    return dict(re.findall(r"(\w+)=(\S*)", text))


def site(t, command: str) -> str:
    with agent(t) as a:
        return a.site(command)


# ----------------------------------------------------------------------------------
# state, log, checkpoints
# ----------------------------------------------------------------------------------

def state(t) -> dict:
    out = _kv(site(t, "DBG STATE"))
    for key in ("attached", "log", "checkpoints", "mem", "vars", "ticks", "started", "ended"):
        if key in out:
            out[key] = int(out[key])
    return out


@op("debug", "State of the debug area: attached app, running/exited/crashed, counters.",
    target=DTARGET)
def op_dbg_state(target=None):
    return state(dbg_target(target))


def read_log(t, offset: int) -> tuple[list[str], int, int]:
    first, body, last = _lines(raw(t, f"DBG LOG {offset}"))
    head = _kv(first)
    return body, int(_kv(last).get("next", offset)), int(head.get("lost", 0))


@op("debug", "Live log of the app (MDB_Log), from byte offset `offset`; follow=seconds keeps "
    "reading. Returns lines and `next` for the following call.", target=DTARGET,
    offset=Param(int, 0, "byte offset (0 = everything still in the ring)"),
    follow=Param(float, 0.0, "seconds to keep polling"), grep=Param(str, None, "only lines matching regex"))
def op_dbg_log(target=None, offset=0, follow=0.0, grep=None):
    t = dbg_target(target)
    lines, lost, end = [], 0, time.time() + follow
    while True:
        got, offset, lost_now = read_log(t, offset)
        lines += got
        lost += lost_now
        if time.time() >= end:
            break
        time.sleep(0.5)
    if grep:
        lines = [line for line in lines if re.search(grep, line)]
    return {"lines": lines[-2000:], "next": offset, "lost_bytes": lost}


def checkpoints(t, since: int = 0) -> tuple[list[dict], int]:
    _, body, last = _lines(raw(t, f"DBG CP {since}"))
    out = []
    for line in body:
        seq, tick, name = (line.split(" ", 2) + [""])[:3]
        out.append({"seq": int(seq), "tick": int(tick), "name": name})
    return out, int(_kv(last).get("next", since))


@op("debug", "Checkpoints the app reached (MDB_Checkpoint), from sequence `since`.", target=DTARGET,
    since=Param(int, 0, "sequence number"))
def op_dbg_checkpoints(target=None, since=0):
    cps, nxt = checkpoints(dbg_target(target), since)
    return {"checkpoints": cps, "next": nxt}


def wait_checkpoint(t, name: str, timeout: float, since: int | None = None, progress=None) -> dict:
    """Waits for checkpoint `name` (regex) after sequence `since` (default:
    now). Fails early when the app crashes or exits."""
    if since is None:
        since = checkpoints(t, 1 << 30)[1]
    end = time.time() + timeout
    while time.time() < end:
        cps, since_new = checkpoints(t, since)
        for cp in cps:
            if re.fullmatch(name, cp["name"]):
                return {"reached": True, **cp}
        since = since_new
        st = state(t)
        if st.get("state") in ("crashed", "exited"):
            return {"reached": False, "reason": f"app {st['state']}", "state": st}
        time.sleep(0.4)
    return {"reached": False, "reason": "timeout"}


@op("debug", "Wait until the app reaches a checkpoint (regex), fails early on crash/exit.",
    target=DTARGET, name=Param(str, REQUIRED, "checkpoint name or regex"),
    timeout=Param(float, 60.0, "seconds"), since=Param(int, None, "sequence (default: only new ones)"))
def op_wait_checkpoint(target=None, name="", timeout=60.0, since=None):
    return wait_checkpoint(dbg_target(target), name, timeout, since)


def wait_log(t, pattern: str, timeout: float, offset: int | None = None) -> dict:
    if offset is None:
        offset = state(t).get("log", 0)
    end = time.time() + timeout
    while time.time() < end:
        lines, offset, _ = read_log(t, offset)
        for line in lines:
            if re.search(pattern, line):
                return {"found": True, "line": line, "next": offset}
        if state(t).get("state") in ("crashed", "exited"):
            return {"found": False, "reason": "app ended", "next": offset}
        time.sleep(0.4)
    return {"found": False, "reason": "timeout", "next": offset}


@op("debug", "Wait for a log line matching a regex (only new lines by default).", target=DTARGET,
    pattern=Param(str, REQUIRED, "regex"), timeout=Param(float, 60.0, "seconds"),
    offset=Param(int, None, "log byte offset to start from"))
def op_wait_log(target=None, pattern="", timeout=60.0, offset=None):
    return wait_log(dbg_target(target), pattern, timeout, offset)


# ----------------------------------------------------------------------------------
# variables and commands
# ----------------------------------------------------------------------------------

@op("debug", "Variables the app exposes (MDB_VAR) with current values.", target=DTARGET)
def op_dbg_vars(target=None):
    _, body, _ = _lines(raw(dbg_target(target), "DBG VARS"))
    out = {}
    for line in body:
        name, kind, value = (line.split(" ", 2) + [""])[:3]
        out[name] = {"type": kind, "value": value}
    return out


@op("debug", "Read an exposed variable.", target=DTARGET, name=Param(str, REQUIRED, "variable"))
def op_dbg_get(target=None, name=""):
    return site(dbg_target(target), f"DBG GET {name}")


@op("debug", "Write an exposed variable (number or string).", target=DTARGET,
    name=Param(str, REQUIRED, "variable"), value=Param(str, REQUIRED, "new value"))
def op_dbg_set(target=None, name="", value=""):
    return site(dbg_target(target), f"DBG SET {name} {value}")


def command(t, text: str, timeout: float = 15.0) -> dict:
    with agent(t) as a:  # one connection; its timeout bounds the wait on a frozen Mac
        a.ftp.sock.settimeout(max(5.0, timeout))
        seq = int(a.site(f"DBG CMD {text}").split()[-1])
        end = time.time() + timeout
        while time.time() < end:
            result = a.site_raw(f"DBG RESULT {seq}")
            if "PENDING" not in result.splitlines()[0]:
                first, body, _ = _lines(result)
                code = int(first.split()[-1])
                return {"seq": seq, "result": code, "ok": code == 0, "reply": "\n".join(body)}
            time.sleep(0.2)
    return {"seq": seq, "result": None, "ok": False,
            "reply": "no answer: does the app call MDB_Poll regularly?"}


@op("debug", "Send a command to the app's MDB_SetCommandHandler (built in: ping, mem, quit) and "
    "wait for the answer.", target=DTARGET, text=Param(str, REQUIRED, "command"),
    timeout=Param(float, 15.0, "seconds"))
def op_dbg_cmd(target=None, text="", timeout=15.0):
    return command(dbg_target(target), text, timeout)


# ----------------------------------------------------------------------------------
# memory history
# ----------------------------------------------------------------------------------

def memory(t, since: int = 0) -> tuple[list[dict], int]:
    samples = []
    while True:
        _, body, last = _lines(raw(t, f"DBG MEM {since}"))
        for line in body:
            tick, source, part, free, maxblock = line.split()
            samples.append({"tick": int(tick), "source": source, "partition": int(part),
                            "free": int(free), "maxblock": int(maxblock)})
        nxt = int(_kv(last).get("next", since))
        if nxt == since or not body:
            return samples, nxt
        since = nxt


def mem_summary(samples: list[dict]) -> dict:
    out = {}
    for source in ("app", "agent"):
        rows = [s for s in samples if s["source"] == source]
        if len(rows) < 2:
            continue
        free = [r["free"] for r in rows]
        minutes = max((rows[-1]["tick"] - rows[0]["tick"]) / 3600, 1e-6)
        slope = (free[-1] - free[0]) / minutes
        out[source] = {"samples": len(rows), "first_free": free[0], "last_free": free[-1],
                       "min_free": min(free), "partition": rows[-1]["partition"],
                       "free_change_per_min": round(slope),
                       "min_free_percent": round(100 * min(free) / max(rows[-1]["partition"], 1), 1)}
        if source == "app":
            out[source]["min_maxblock"] = min(r["maxblock"] for r in rows)
        warn = []
        # app: heap seen from inside (MDB_Poll); agent: the whole partition
        # (Process Manager) - only that one tells whether SIZE is too small
        if source == "app" and slope < -2048 and minutes > 0.5:
            warn.append("heap free memory keeps falling (leak?)")
        if source == "agent" and out[source]["min_free_percent"] < 10:
            warn.append("partition less than 10% free: raise the SIZE resource")
        if warn:
            out[source]["warnings"] = warn
    return out


@op("debug", "Memory history: app heap (client lib) and partition (agent) samples, once a "
    "second, with leak/partition warnings; csv=path writes them out.", target=DTARGET,
    since=Param(int, 0, "sample sequence"), csv=Param(str, None, "local CSV file"))
def op_mem_history(target=None, since=0, csv=None):
    samples, nxt = memory(dbg_target(target), since)
    if csv:
        with open(csv, "w", encoding="utf-8") as handle:
            handle.write("tick,source,partition,free,maxblock\n")
            for s in samples:
                handle.write(f"{s['tick']},{s['source']},{s['partition']},{s['free']},{s['maxblock']}\n")
    return {"summary": mem_summary(samples), "next": nxt, "count": len(samples),
            "last": samples[-5:], "csv": csv}


# ----------------------------------------------------------------------------------
# profiler
# ----------------------------------------------------------------------------------

@op("debug", "Start profiling the attached app (needs -finstrument-functions and MDB_Poll); "
    "clears the previous profile.", target=DTARGET)
def op_profile_start(target=None):
    return site(dbg_target(target), "DBG PROF ON")


def _nm(xcoff: str) -> list[tuple[int, str, str]]:
    toolchain = os.environ.get("RETRO68_TOOLCHAIN", os.path.expanduser("~/Retro68-build/toolchain"))
    nm = os.path.join(toolchain, "bin", "powerpc-apple-macos-nm")
    proc = subprocess.run([nm, xcoff], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise OpError(f"nm failed: {proc.stderr.strip()}")
    out = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3:
            out.append((int(parts[0], 16), parts[1], parts[2]))
    return out


class Symbols:
    """Maps runtime addresses from the profile to names. The profile's
    function pointers are CFM transition vectors (descriptors) in the data
    section; `anchor` is &MDB_Init, whose data symbol gives the relocation."""

    def __init__(self, xcoff: str, anchor: int):
        syms = _nm(xcoff)
        data = {name: addr for addr, kind, name in syms if kind in "dD" and not name.startswith(".")}
        code = {name[1:]: addr for addr, kind, name in syms if kind in "tT" and name.startswith(".")}
        # descriptors: data symbols named like a function (several entries:
        # TOC slot and descriptor - the descriptor is the larger address)
        self.desc: dict[int, str] = {}
        candidates: dict[str, list[int]] = {}
        for addr, kind, name in syms:
            if kind in "dD" and name in code:
                candidates.setdefault(name, []).append(addr)
        # the descriptor is the lowest data symbol of a function's name (the
        # others are TOC slots)
        self.by_desc = {min(addrs): name for name, addrs in candidates.items()}
        anchor_link = min(candidates.get("MDB_Init", [data.get("MDB_Init", 0)]))
        self.offsets = [anchor - anchor_link]
        self.code = sorted((addr, name) for name, addr in code.items())

    def name(self, runtime: int) -> str:
        for offset in self.offsets:
            hit = self.by_desc.get(runtime - offset)
            if hit:
                return hit
        return f"0x{runtime:08x}"


def _w(value: str) -> int:
    """64-bit value written by the agent as hex 'hi:lo'."""
    if ":" in value:
        hi, lo = value.split(":")
        return (int(hi, 16) << 32) | int(lo, 16)
    return int(value)


def parse_profile(text: str) -> dict:
    header = _kv(text.splitlines()[0]) if text else {}
    funcs, edges = [], []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if parts and parts[0] == "F":
            funcs.append({"fn": int(parts[1], 16), "calls": int(parts[2]), "incl": _w(parts[3]),
                          "self": _w(parts[4])})
        elif parts and parts[0] == "E":
            edges.append({"caller": int(parts[1], 16), "callee": int(parts[2], 16),
                          "calls": int(parts[3]), "incl": _w(parts[4])})
    tb = _w(header.get("tb1", "0")) - _w(header.get("tb0", "0"))
    us = _w(header.get("us1", "0")) - _w(header.get("us0", "0"))
    return {"header": header, "funcs": funcs, "edges": edges,
            "tb_per_us": (tb / us) if tb > 0 and us > 0 else None}


def folded_stacks(funcs, edges, name) -> list[str]:
    """Approximate flamegraph input from the call graph: every edge's time
    split along the heaviest known caller chain (instrumentation keeps no
    full stacks)."""
    callers: dict[int, list[dict]] = {}
    for e in edges:
        callers.setdefault(e["callee"], []).append(e)
    self_time = {f["fn"]: f["self"] for f in funcs}
    out = []
    for fn, value in self_time.items():
        if value <= 0:
            continue
        chain, seen, node = [name(fn)], {fn}, fn
        while node in callers and len(chain) < 40:
            best = max(callers[node], key=lambda e: e["incl"])
            if not best["caller"] or best["caller"] in seen:
                break
            node = best["caller"]
            seen.add(node)
            chain.append(name(node))
        out.append(";".join(reversed(chain)) + f" {value}")
    return out


@op("debug", "Stop profiling and report: fetches the profile from the Mac, names functions via "
    "the build's .xcoff (default: next to the project's build), returns the top functions by self "
    "and inclusive time and writes a folded-stack file (flamegraph.pl / speedscope).",
    target=DTARGET, xcoff=Param(str, None, "symbols (.xcoff from the Retro68 build)"),
    top=Param(int, 25, "rows"), local=Param(str, None, "where to keep profile + folded stacks"),
    keep_running=Param(bool, False, "do not switch profiling off"))
def op_profile_report(target=None, xcoff=None, top=25, local=None, keep_running=False):
    t = dbg_target(target)
    if not keep_running:
        site(t, "DBG PROF OFF")
    path = site(t, "DBG PROF DUMP").strip()
    with agent(t) as a:
        a.root = ""
        text = a.get(path).decode("mac_roman", "replace")
    profile = parse_profile(text)
    if xcoff is None:
        try:
            build = config.project().get("build") or ""
            guess = os.path.splitext(build)[0] + ".xcoff"
            xcoff = guess if os.path.exists(guess) else None
        except config.ConfigError:
            pass
    anchor = int(profile["header"].get("anchor", "0"), 16)
    if xcoff:
        symbols = Symbols(xcoff, anchor)
        name = symbols.name
    else:
        name = lambda addr: f"0x{addr:08x}"  # noqa: E731
    scale = profile["tb_per_us"] or 1.0
    unit = "ms" if profile["tb_per_us"] else "tb"

    def ms(value):
        return round(value / scale / 1000, 3) if profile["tb_per_us"] else value

    total = sum(f["self"] for f in profile["funcs"]) or 1
    rows = sorted(profile["funcs"], key=lambda f: f["self"], reverse=True)
    report = {
        "app": profile["header"].get("app"), "functions": len(profile["funcs"]),
        "dropped": int(profile["header"].get("dropped", 0)), "unit": unit, "xcoff": xcoff,
        "top_self": [{"function": name(f["fn"]), "self": ms(f["self"]), "incl": ms(f["incl"]),
                      "calls": f["calls"], "self_percent": round(100 * f["self"] / total, 1)}
                     for f in rows[:top]],
        "top_inclusive": [{"function": name(f["fn"]), "incl": ms(f["incl"]), "calls": f["calls"]}
                          for f in sorted(profile["funcs"], key=lambda f: f["incl"], reverse=True)[:top]],
    }
    if local is None:
        folder = os.path.join(runs.project_dir(_project_repo()), ".macdbg", "profiles")
        local = os.path.join(folder, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(local, exist_ok=True)
    with open(os.path.join(local, "MacDbgProfile.txt"), "w", encoding="utf-8") as handle:
        handle.write(text)
    with open(os.path.join(local, "profile.folded"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(folded_stacks(profile["funcs"], profile["edges"], name)) + "\n")
    with open(os.path.join(local, "report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    report["files"] = local
    return report


def _project_repo():
    try:
        return config.project().get("repo")
    except config.ConfigError:
        return None


# ----------------------------------------------------------------------------------
# input recording and replay
# ----------------------------------------------------------------------------------

@op("input", "Start recording mouse, button and keys on the Mac (100 Hz, Time Manager).",
    target=DTARGET)
def op_rec_start(target=None):
    return site(dbg_target(target), "REC START")


def rec_events(t) -> list[tuple[int, int, int, int, int]]:
    events, since = [], 0
    while True:
        first, body, _ = _lines(raw(t, f"REC DUMP {since}"))
        for line in body:
            events.append(tuple(int(x) for x in line.split()))
        count = int(_kv(first).get("count", 0))
        since += len(body)
        if not body or since >= count:
            return events


def events_to_steps(events) -> list[dict]:
    """Recorder events -> script steps (sleep between them)."""
    steps, last_tick, held = [], None, set()

    def order(event):  # same sample: mouse, modifier downs, keys, modifier ups
        kind, code = event[1], event[2]
        if kind < 4:
            return 0
        return (1 if code in MODKEYS else 2) if kind == 4 else (4 if code in MODKEYS else 3)
    events = sorted(events, key=lambda e: (e[0], order(e)))  # stable: keeps the rest in order
    for tick, kind, code, h, v in events:
        if last_tick is not None and tick > last_tick:
            steps.append({"sleep": round((tick - last_tick) / 60, 3)})
        last_tick = tick
        if kind == 1:
            steps.append({"move": [h, v]})
        elif kind == 2:
            steps.append({"down": [h, v]})
        elif kind == 3:
            steps.append({"up": [h, v]})
        elif kind == 4:
            held.add(code)
            steps.append({"keydown": code})
        elif kind == 5:
            held.discard(code)
            steps.append({"keyup": code})
    # merge sleep+down+sleep+up at one spot into a click
    merged, i = [], 0
    while i < len(steps):
        s = steps[i]
        if ("down" in s and i + 2 < len(steps) and "sleep" in steps[i + 1] and "up" in steps[i + 2]
                and steps[i + 2]["up"] == s["down"] and steps[i + 1]["sleep"] < 0.5):
            merged.append({"click": s["down"], "ticks": max(1, round(steps[i + 1]["sleep"] * 60))})
            i += 3
            continue
        # tap of a normal key -> key (held modifiers still apply in run_steps)
        if "keydown" in s and s["keydown"] not in MODKEYS:
            rest = steps[i + 1:i + 3]
            if rest and "keyup" in rest[0] and rest[0]["keyup"] == s["keydown"]:
                merged.append({"key": s["keydown"]})
                i += 2
                continue
            if (len(rest) == 2 and "sleep" in rest[0] and rest[0]["sleep"] < 0.5 and "keyup" in rest[1]
                    and rest[1]["keyup"] == s["keydown"]):
                merged.append({"key": s["keydown"]})
                i += 3
                continue
        merged.append(s)
        i += 1
    return merged


@op("input", "Stop recording and save it as a replayable script (JSON steps); with the project's "
    "repo as default folder (.macdbg/recordings/<name>.json).", target=DTARGET,
    name=Param(str, None, "recording name (default: time stamp)"),
    local=Param(str, None, "explicit output file"))
def op_rec_stop(target=None, name=None, local=None):
    t = dbg_target(target)
    stopped = site(t, "REC STOP")
    steps = events_to_steps(rec_events(t))
    if not local:
        folder = os.path.join(runs.project_dir(_project_repo()), ".macdbg", "recordings")
        os.makedirs(folder, exist_ok=True)
        local = os.path.join(folder, (name or time.strftime("%Y%m%d-%H%M%S")) + ".json")
    with open(local, "w", encoding="utf-8") as handle:
        json.dump({"steps": steps}, handle, indent=1)
    return {"stopped": stopped, "steps": len(steps), "file": local}


def key_code(spec) -> tuple[int, int]:
    """'a', 'A', 'return', 13 -> (code, char)."""
    if isinstance(spec, int):
        return spec, 0
    if spec.lower() in KEYNAMES:
        return KEYNAMES[spec.lower()], 0
    if len(spec) == 1:
        char = spec
        code = CHARCODES.get(char.lower())
        if code is None:
            raise OpError(f"no US key code for {spec!r}; use a number")
        return code, ord(char.encode("mac_roman")[:1])
    raise OpError(f"unknown key {spec!r}")


def run_steps(t, steps: list[dict], base_dir: str = ".", progress=None, hooks=None) -> list[dict]:
    """Executes input steps; `hooks` handles non-input steps (scenario runner)."""
    results, held_mods = [], 0
    with agent(t) as a:
        for index, step in enumerate(steps):
            kind = next(iter(step))
            value = step[kind]
            if progress:
                progress(f"step {index + 1}/{len(steps)}: {json.dumps(step)[:80]}")
            if kind == "sleep":
                time.sleep(float(value))
            elif kind == "move":
                a.site(f"MOUSE {value[0]} {value[1]}")
            elif kind == "click":
                a.site(f"CLICK {value[0]} {value[1]} {step.get('ticks', 6)} {step.get('count', 1)}")
                time.sleep(step.get("ticks", 6) * step.get("count", 1) / 60 + 0.05)
            elif kind in ("down", "up"):
                a.site(f"MOUSE {value[0]} {value[1]}")
                a.site(f"BUTTON {kind.upper()}")
            elif kind in ("keydown", "keyup"):
                code, char = key_code(value)
                if code in MODKEYS:
                    bit = MODBITS[MODKEYS[code]]
                    held_mods = held_mods | bit if kind == "keydown" else held_mods & ~bit
                a.site(f"KEY{kind[3:].upper()} {code} {char} {held_mods}")
            elif kind == "key":
                code, char = key_code(value)
                mods = sum(MODBITS[m] for m in step.get("mods", []))
                a.site(f"KEY {code} {char} {mods | held_mods}")
            elif kind == "type":
                a.site(f"TYPE {value}")
                time.sleep(len(value) * 2 / 60 + 0.1)
            elif kind == "replay":
                path = value if os.path.isabs(value) else os.path.join(base_dir, value)
                with open(path, encoding="utf-8") as handle:
                    sub = json.load(handle)["steps"]
                results += run_steps(t, sub, os.path.dirname(path), progress, hooks)
                continue
            elif hooks and kind in hooks:
                result = hooks[kind](step)
                results.append({"step": index, **step, **result})
                if result.get("fatal"):
                    break
                continue
            else:
                raise OpError(f"unknown step {kind!r}")
            results.append({"step": index, kind: value})
    return results


@op("input", "Replay a recorded/written input script (JSON {steps:[...]}) or inline steps: "
    "move [x,y], click [x,y] (+count, ticks), down/up [x,y], key 'a'|'return'|code (+mods), "
    "keydown/keyup, type 'text', sleep s, replay 'other.json'.", target=DTARGET,
    file=Param(str, None, "script file"), steps=Param(str, None, "inline JSON list of steps"),
    speed=Param(float, 1.0, "2 = twice as fast"))
def op_replay(target=None, file=None, steps=None, speed=1.0):
    t = dbg_target(target)
    if file:
        with open(file, encoding="utf-8") as handle:
            items = json.load(handle)["steps"]
        base = os.path.dirname(os.path.abspath(file))
    elif steps:
        items, base = json.loads(steps), "."
    else:
        raise OpError("file or steps required")
    if speed != 1.0:
        items = [{"sleep": s["sleep"] / speed} if "sleep" in s else s for s in items]
    results = run_steps(t, items, base)
    return {"steps": len(results)}


def safe_state(t, probe=False) -> dict:
    """State, or {"error": ...}; probe=True answers within ~8 s on a frozen Mac."""
    try:
        if probe:
            with agent(t, probe=True) as a:
                out = _kv(a.site("DBG STATE"))
            for key in ("attached", "log", "checkpoints", "mem", "vars", "ticks", "started", "ended"):
                if key in out:
                    out[key] = int(out[key])
            return out
        return state(t)
    except (OSError, ftplib.Error, EOFError, OpError) as error:
        return {"error": str(error)}
