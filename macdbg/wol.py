"""Wake-on-LAN: magic packets for Macs that sleep with "wake for network
access" on (OS X: `pmset -g` shows womp 1).

A magic packet is a UDP broadcast and does not cross routers. When the host
running macdbg is not in the Macs' LAN (VPN, other subnet), a relay inside
the LAN sends it: the small container in tools/wol-relay (HTTP), or any
command (`ssh root@unraid ether-wake ...`).

Target entry:
    "wol": {"mac": "00:03:93:d6:5f:ec",
            "broadcast": "192.168.0.255",   # default 255.255.255.255
            "port": 9,                      # default 9
            "relay": "http://unraid:9009",  # optional, tools/wol-relay
            "command": "ssh root@unraid ether-wake -i br0 {mac}"}  # optional
"""

from __future__ import annotations

import re
import shlex
import socket
import subprocess
import urllib.parse
import urllib.request


def parse_mac(mac: str) -> bytes:
    digits = re.sub(r"[^0-9a-fA-F]", "", mac or "")
    if len(digits) != 12:
        raise ValueError(f"not a MAC address: {mac!r}")
    return bytes.fromhex(digits)


def magic_packet(mac: str) -> bytes:
    """6 x 0xFF, then the MAC 16 times."""
    return b"\xff" * 6 + parse_mac(mac) * 16


def send_direct(mac: str, broadcast: str = "255.255.255.255", port: int = 9) -> str:
    packet = magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast, port))
    return f"magic packet for {mac} sent to {broadcast}:{port}"


def send(cfg: dict, cwd: str | None = None) -> str:
    """Send through the configured way: command, relay or directly."""
    mac = cfg.get("mac", "")
    parse_mac(mac)  # fail early on a typo
    broadcast = cfg.get("broadcast", "255.255.255.255")
    port = int(cfg.get("port", 9))
    if cfg.get("command"):
        command = cfg["command"].format(mac=mac, broadcast=broadcast, port=port)
        proc = subprocess.run(shlex.split(command), capture_output=True, text=True, timeout=60, cwd=cwd)
        out = (proc.stdout + proc.stderr).strip()[:200]
        if proc.returncode:
            raise RuntimeError(f"wol command failed (exit {proc.returncode}): {out}")
        return out or f"wol command ok ({command})"
    if cfg.get("relay"):
        query = urllib.parse.urlencode({"mac": mac, "broadcast": broadcast, "port": port})
        url = cfg["relay"].rstrip("/") + "/wake?" + query
        with urllib.request.urlopen(url, timeout=10) as response:
            return "relay: " + response.read().decode(errors="replace").strip()[:200]
    return send_direct(mac, broadcast, port)
