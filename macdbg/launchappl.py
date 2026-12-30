"""Native client for Retro68's LaunchAPPLServer TCP protocol.

Protocol (Retro68/LaunchAPPL/Common/ServerProtocol.h and
Client/StreamBasedLauncher.cc):

    client -> server  u8 command (1 launchApp, 2 upgradeLauncher)
                      4 bytes type, 4 bytes creator
                      u32 data fork size, u32 resource fork size (big endian)
                      data fork, resource fork
    server -> client  u32 result; if 0: u32 size + contents of the `out` file

Unlike the classic-mac-hardware MCP (which killed the client after 45 s and
left port 1984 closed for 8-12 minutes) this client stays connected until
the app has quit; the server's blocking Snd then always finds a live peer.
"""

from __future__ import annotations

import os
import shutil
import socket
import struct
import subprocess
import time

from . import access
from .macbinary import MacFile, load_app

LAUNCH_APP = 1
UPGRADE_LAUNCHER = 2


class LaunchError(RuntimeError):
    pass


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks = []
    while n:
        chunk = sock.recv(min(n, 65536))
        if not chunk:
            raise LaunchError("server closed the connection")
        chunks.append(chunk)
        n -= len(chunk)
    return b"".join(chunks)


def probe(host: str, port: int = 1984, timeout: float = 2.0) -> bool:
    """True if the port accepts a connection. Note: a probe connection that
    sends nothing is harmless; the server resets to its command state."""
    access.check_address(host, port)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run(host: str, app: MacFile | str, port: int = 1984, upgrade: bool = False,
        connect_attempts: int = 30, retry_pause: float = 30.0, max_wait: float | None = None,
        progress=None) -> dict:
    """Transfers `app` and runs it; returns {result, output, seconds, ...}.

    `max_wait=None` waits for the app forever (recommended). With a limit,
    a hung app raises LaunchError and the connection is closed early, which
    can leave LaunchAPPLServer blocked for minutes (see module doc)."""
    if isinstance(app, str):
        app = load_app(app)
    say = progress or (lambda message: None)
    sock = None
    for attempt in range(1, connect_attempts + 1):
        access.check_address(host, port)
        try:
            sock = socket.create_connection((host, port), timeout=10)
            break
        except OSError as error:
            say(f"connect {host}:{port} failed ({error}); attempt {attempt}/{connect_attempts}")
            if attempt == connect_attempts:
                raise LaunchError(f"LaunchAPPLServer at {host}:{port} not reachable: {error}")
            time.sleep(retry_pause)
    assert sock is not None
    started = time.time()
    try:
        sock.settimeout(60)
        header = struct.pack(">B4s4sII", UPGRADE_LAUNCHER if upgrade else LAUNCH_APP,
                             app.type, app.creator, len(app.data), len(app.rsrc))
        sock.sendall(header)
        sock.sendall(app.data)
        sock.sendall(app.rsrc)
        say(f"transferred {(len(app.data) + len(app.rsrc) + 1023) // 1024} KB; running")
        sock.settimeout(max_wait)
        try:
            result = struct.unpack(">I", _recv_exact(sock, 4))[0]
        except socket.timeout:
            raise LaunchError(f"app still running after {max_wait} s (hang?)")
        sock.settimeout(60)
        output = b""
        if result == 0:
            size = struct.unpack(">I", _recv_exact(sock, 4))[0]
            output = _recv_exact(sock, size) if size else b""
    finally:
        sock.close()
        time.sleep(0.1)  # same grace as Retro68's client: server reopens the port
    return {"result": result, "ok": result == 0,
            "output": output.decode("mac_roman", "replace").replace("\r", "\n"),
            "seconds": round(time.time() - started, 1),
            "type": app.type_str, "creator": app.creator_str,
            "kbytes": (len(app.data) + len(app.rsrc) + 1023) // 1024}


def binary_path() -> str | None:
    """The Retro68 LaunchAPPL executable, for backends we don't reimplement
    (serial, shared folder, Executor, Mini vMac)."""
    for candidate in (os.environ.get("LAUNCHAPPL"),
                      os.path.join(os.environ.get("RETRO68_TOOLCHAIN", ""), "bin", "LaunchAPPL"),
                      os.path.expanduser("~/Retro68-build/toolchain/bin/LaunchAPPL"),
                      shutil.which("LaunchAPPL")):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def run_binary(args: list[str], timeout: float | None = None) -> dict:
    path = binary_path()
    if not path:
        raise LaunchError("Retro68 LaunchAPPL not found (set LAUNCHAPPL or RETRO68_TOOLCHAIN)")
    proc = subprocess.run([path] + args, capture_output=True, text=True, timeout=timeout)
    return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
