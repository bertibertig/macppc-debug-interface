"""Macs with several systems (OS 9 + OS X, 8.6 + 9.2.2, ...): one target
per system, grouped by the field `machine`; each says in `boot` how to boot
it. macdbg finds the system that is running, sets the startup disk from
there and restarts into the wanted one.

    "iBookG3":     {"machine": "ibook", "os": "9.2.2", "agent": {...},
                    "boot": {"volume": "OS922", "partition": 10}}
    "iBookG3-osx": {"machine": "ibook", "os": "10.4.6", "classic": true,
                    "ssh": {...}, "agent": {...},
                    "boot": {"volume": "OSX", "partition": 9}}
    two systems on one volume (System Picker case):
    "g3-86":       {"machine": "g3", "os": "8.6", "agent": {...},
                    "boot": {"volume": "HD", "partition": 9, "folder": "System 8.6"}}
    "g3-922":      {"machine": "g3", "os": "9.2.2", "agent": {...},
                    "boot": {"volume": "HD", "partition": 9, "folder": "Systemordner"}}

Partition numbers: on OS X `diskutil list` (disk0s9 -> 9); the running OS 9
shows its own in `startup_disk` (...@0:10,\\\\:tbxi). `folder` is the System
Folder's path on that volume; it is blessed before the restart (OS 9: SITE
BLESS, OS X: sudo bless -folder9).
Registered into ops.OPS on import."""

from __future__ import annotations

import re
import shlex
import time

from . import config
from .ops import TARGET, OpError, Param, _has, _port_open, _target, agent, op, op_restart, ssh


# ----------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------

def boot_device_for(current: str, partition: int) -> str:
    """Same Open Firmware path as `current`, other partition:
    'mac-io/ata-4@1f000/@0:10,\\\\:tbxi' + 9 -> '...@0:9,\\\\:tbxi'."""
    new, n = re.subn(r":\d+,", f":{partition},", current, count=1)
    if not n:
        raise OpError(f"boot-device {current!r} has no ':<partition>,' to change")
    return new


def siblings(t) -> dict[str, dict]:
    """All targets of the same machine (including t); {t.id: t} without `machine`."""
    machine = t.get("machine")
    if not machine:
        return {t["id"]: t}
    return {k: v for k, v in config.all_targets().items() if v.get("machine") == machine}


def _via_ssh(t) -> bool:
    """OS X (with or without Classic): ssh does the system work."""
    return _has(t, "ssh") and (bool(t.get("classic")) or not _has(t, "agent"))


def _agent_info(t) -> dict:
    with agent(t, probe=True) as a:
        text = a.site("INFO")
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def running_system(t) -> tuple[str | None, str]:
    """Which target of t's machine runs right now: (target id or None, how we know)."""
    sibs = siblings(t)
    host = t["host"]
    agent_port = next((s["agent"].get("port", 2121) for s in sibs.values() if _has(s, "agent")), 2121)
    if _port_open(host, agent_port):
        try:
            info = _agent_info(next(s for s in sibs.values() if _has(s, "agent")))
        except Exception as err:  # agent busy/restarting
            return None, f"agent answers on {agent_port} but INFO failed: {err}"
        system, machine = info.get("system", ""), info.get("machine", "")
        if machine.startswith("Classic"):
            hit = [k for k, s in sibs.items() if s.get("classic")]
            return (hit[0] if hit else None), f"agent in Classic ({system})"
        native = [k for k, s in sibs.items() if _has(s, "agent") and not s.get("classic")]
        exact = [k for k in native if str(sibs[k].get("os", "")).startswith(system)]
        pick = exact or native
        return (pick[0] if pick else None), f"agent, Mac OS {system} native"
    for k, s in sibs.items():
        if _has(s, "ssh") and _port_open(s["ssh"].get("host", host), s["ssh"].get("port", 22)):
            return k, "ssh (OS X)"
    return None, "nothing answers (asleep, off or booting?)"


def _boot(t) -> dict:
    b = t.get("boot")
    if not isinstance(b, dict) or "partition" not in b:
        raise OpError(f"target {t['id']} has no 'boot' entry with a 'partition' "
                      f"(OS X: diskutil list, disk0s9 -> 9)")
    return b


def _resolve_wanted(t, volume: str) -> dict:
    """volume = sibling target id, its boot volume name or a partition number."""
    if volume.isdigit():
        return {"partition": int(volume)}
    sibs = siblings(t)
    for k, s in sibs.items():
        b = s.get("boot") or {}
        if k.lower() == volume.lower() or str(b.get("volume", "")).lower() == volume.lower():
            return {**_boot(s), "target": k}
    known = sorted(set(sibs) | {str((s.get("boot") or {}).get("volume")) for s in sibs.values()
                                if s.get("boot")})
    raise OpError(f"unknown system {volume!r}; targets of this Mac / boot volumes: {known}")


def read_boot_device(t) -> str:
    if _via_ssh(t):
        out = ssh(t).text("nvram boot-device").strip()
        if "\t" not in out:
            raise OpError(f"nvram boot-device: {out}")
        return out.split("\t", 1)[1].strip()
    with agent(t) as a:
        return a.site("BOOTDEV").strip()


def set_boot(t, wanted: dict) -> dict:
    """Make `wanted` ({partition, volume?, folder?}) boot next, through the
    running system t."""
    current = read_boot_device(t)
    new = boot_device_for(current, int(wanted["partition"]))
    out = {"was": current, "boot_device": new}
    folder = wanted.get("folder")
    if folder:
        vol = wanted.get("volume")
        if not vol:
            raise OpError("boot.folder needs boot.volume too")
        if _via_ssh(t):
            path = f"/Volumes/{vol}/{folder}"
            reply = ssh(t).text(f"sudo -S -p '' /usr/sbin/bless -folder9 {shlex.quote(path)} -use9 "
                                f"</dev/null; echo rc=$?")
            if "rc=0" not in reply:
                raise OpError(f"bless failed (sudoers: NOPASSWD for /usr/sbin/bless?): {reply.strip()}")
            out["blessed"] = path
        else:
            with agent(t) as a:
                out["blessed"] = a.site(f"BLESS /{vol}/{folder}").strip()
    if _via_ssh(t):
        reply = ssh(t).text(f"sudo -S -p '' /usr/sbin/nvram boot-device={shlex.quote(new)} </dev/null "
                            f"&& /usr/sbin/nvram boot-device")
        if new not in reply:
            raise OpError(f"nvram did not take {new!r} (sudoers: NOPASSWD for /usr/sbin/nvram?): "
                          f"{reply.strip()}")
        check = new
    else:
        with agent(t) as a:
            check = a.site(f"BOOTDEV SET {new}").strip()
    if check != new:
        raise OpError(f"boot-device is {check!r}, wanted {new!r}")
    return out


def _answers(t) -> bool:
    if _has(t, "agent") and not t.get("classic"):
        return running_system(t)[0] == t["id"]
    if _has(t, "ssh"):
        return _port_open(t["ssh"].get("host", t["host"]), t["ssh"].get("port", 22))
    return False


# ----------------------------------------------------------------------------------
# ops
# ----------------------------------------------------------------------------------

@op("control", "Systems of this Mac (targets with the same 'machine') with their boot entry, and "
    "which one is running now.", target=TARGET)
def op_systems(target=None):
    t = _target(target)
    running, how = running_system(t)
    return {"machine": t.get("machine"), "running": running, "detected_by": how,
            "systems": {k: {"os": s.get("os"), "boot": s.get("boot"),
                            "via": "ssh" if _via_ssh(s) else ("agent" if _has(s, "agent") else "-")}
                        for k, s in siblings(t).items()}}


@op("control", "Show or choose the startup disk (Open Firmware boot-device) of the running "
    "system. OS 9: agent (SITE BOOTDEV); OS X and Classic: ssh (sudo nvram). volume = target id "
    "of the same machine, its boot volume name or a partition number; empty = only show. "
    "boot.folder (several systems on one volume) is blessed too. restart=true restarts.",
    target=TARGET, volume=Param(str, "", "target, volume name or partition; empty = show"),
    restart=Param(bool, False, "restart into it right away"))
def op_startup_disk(target=None, volume="", restart=False):
    t = _target(target)
    result = {"via": "ssh" if _via_ssh(t) else "agent"}
    if not volume:
        result["boot_device"] = read_boot_device(t)
        return result
    result.update(set_boot(t, _resolve_wanted(t, volume)))
    if restart:
        result["restart"] = op_restart(target=t["id"], confirm="YES")
    return result


@op("control", "Boot this target's system on a Mac with several systems: finds the system that "
    "runs now (same 'machine'), sets the startup disk (and blesses boot.folder) from there, "
    "restarts and waits until this target answers.", target=TARGET,
    wait=Param(int, 300, "seconds to wait for the new system"))
def op_boot_system(target=None, wait=300):
    t = _target(target)
    wanted = {**_boot(t), "target": t["id"]}
    running, how = running_system(t)
    if running == t["id"]:
        return {"running": running, "detected_by": how, "changed": False}
    if not running:
        raise OpError(f"no system of machine {t.get('machine')!r} answers ({how}); "
                      f"wake or start the Mac first")
    r = _target(running)
    out = {"from": running, "to": t["id"], **set_boot(r, wanted)}
    out["restart"] = str(op_restart(target=running, confirm="YES"))[:200]
    start = time.time()
    time.sleep(20)  # the old system is still shutting down
    while time.time() - start < wait:
        if _answers(t):
            out.update(up=True, seconds=round(time.time() - start))
            return out
        time.sleep(4)
    now, how = running_system(t)
    out.update(up=False, running_now=now, detected_by=how,
               hint="hold Option at power-on to pick a system by hand, Cmd-Option-P-R resets NVRAM")
    return out
