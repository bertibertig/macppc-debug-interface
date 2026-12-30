"""Minimal VNC (RFB) client: screenshots, mouse and keyboard for Mac OS X
targets, where `screencapture` from an ssh session cannot reach the screen
(10.4) and the agent only sees the Classic environment.

OS X 10.4 serves VNC through Apple Remote Desktop (Sharing -> Apple Remote
Desktop -> Access Privileges -> "VNC viewers may control screen with
password"). It announces RFB 003.889 and also speaks plain 3.3 with VNC
authentication, which is all this client uses. Raw encoding only: a
1024x768 screenshot is 3 MB, a second or two on 100 Mbit.

Only the standard library; VNC authentication needs DES, implemented below.
"""

from __future__ import annotations

import socket
import struct
import time

from . import access

# ---------------------------------------------------------------------------
# DES (encryption of single 8-byte blocks, enough for the VNC challenge)
# ---------------------------------------------------------------------------

_PC1 = [57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35, 27, 19, 11, 3,
        60, 52, 44, 36, 63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22, 14, 6, 61, 53, 45, 37,
        29, 21, 13, 5, 28, 20, 12, 4]
_PC2 = [14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10, 23, 19, 12, 4, 26, 8, 16, 7, 27, 20, 13, 2,
        41, 52, 31, 37, 47, 55, 30, 40, 51, 45, 33, 48, 44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32]
_SHIFTS = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]
_IP = [58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4, 62, 54, 46, 38, 30, 22, 14, 6,
       64, 56, 48, 40, 32, 24, 16, 8, 57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
       61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7]
_FP = [40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31, 38, 6, 46, 14, 54, 22, 62, 30,
       37, 5, 45, 13, 53, 21, 61, 29, 36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27,
       34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25]
_E = [32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11, 12, 13, 12, 13, 14, 15, 16, 17,
      16, 17, 18, 19, 20, 21, 20, 21, 22, 23, 24, 25, 24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1]
_P = [16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10, 2, 8, 24, 14, 32, 27, 3, 9,
      19, 13, 30, 6, 22, 11, 4, 25]
_S = [
    [14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7, 0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
     4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0, 15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13],
    [15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10, 3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5,
     0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15, 13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9],
    [10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8, 13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
     13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7, 1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12],
    [7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15, 13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
     10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4, 3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14],
    [2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9, 14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
     4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14, 11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3],
    [12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11, 10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
     9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6, 4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13],
    [4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1, 13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
     1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2, 6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12],
    [13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7, 1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
     7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8, 2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11],
]


def _permute(value: int, table: list[int], width: int) -> int:
    out = 0
    for pos in table:
        out = (out << 1) | ((value >> (width - pos)) & 1)
    return out


def des_encrypt(key: bytes, block: bytes) -> bytes:
    k = _permute(int.from_bytes(key, "big"), _PC1, 64)
    c, d = k >> 28, k & 0xFFFFFFF
    subkeys = []
    for shift in _SHIFTS:
        c = ((c << shift) | (c >> (28 - shift))) & 0xFFFFFFF
        d = ((d << shift) | (d >> (28 - shift))) & 0xFFFFFFF
        subkeys.append(_permute((c << 28) | d, _PC2, 56))
    b = _permute(int.from_bytes(block, "big"), _IP, 64)
    left, right = b >> 32, b & 0xFFFFFFFF
    for sk in subkeys:
        x = _permute(right, _E, 32) ^ sk
        s_out = 0
        for i in range(8):
            six = (x >> (42 - 6 * i)) & 0x3F
            row = ((six & 0x20) >> 4) | (six & 1)
            s_out = (s_out << 4) | _S[i][row * 16 + ((six >> 1) & 0xF)]
        left, right = right, left ^ _permute(s_out, _P, 32)
    return _permute((right << 32) | left, _FP, 64).to_bytes(8, "big")


def vnc_response(password: str, challenge: bytes) -> bytes:
    """VNC auth: DES with the password (8 bytes, bit order reversed per byte)."""
    key = password.encode("latin-1")[:8].ljust(8, b"\0")
    key = bytes(int(f"{byte:08b}"[::-1], 2) for byte in key)
    return des_encrypt(key, challenge[:8]) + des_encrypt(key, challenge[8:16])


# ---------------------------------------------------------------------------
# RFB client
# ---------------------------------------------------------------------------

class VNCError(RuntimeError):
    pass


# X11 keysyms for named keys; letters/digits/punctuation use their Latin-1 code
KEYSYMS = {
    "return": 0xFF0D, "enter": 0xFF0D, "tab": 0xFF09, "escape": 0xFF1B, "esc": 0xFF1B,
    "backspace": 0xFF08, "delete": 0xFFFF, "space": 0x20, "home": 0xFF50, "end": 0xFF57,
    "left": 0xFF51, "up": 0xFF52, "right": 0xFF53, "down": 0xFF54,
    "pageup": 0xFF55, "pagedown": 0xFF56,
    # Apple Remote Desktop (10.4) reads Alt_L as Command and Meta_L as Option
    # (checked on an iBook: Meta+Q typed "«", Alt+Q quit TextEdit)
    "shift": 0xFFE1, "ctrl": 0xFFE3, "control": 0xFFE3,
    "cmd": 0xFFE9, "command": 0xFFE9, "option": 0xFFE7, "alt": 0xFFE7,
    **{f"f{i}": 0xFFBD + i for i in range(1, 16)},
}


def keysym(name: str) -> int:
    if len(name) == 1:
        return ord(name) if ord(name) < 0x100 else 0x01000000 | ord(name)
    try:
        return KEYSYMS[name.lower()]
    except KeyError:
        raise VNCError(f"unknown key {name!r} (one character or {', '.join(sorted(KEYSYMS))})")


class VNC:
    def __init__(self, host: str, port: int = 5900, password: str = "", timeout: float = 15):
        self.address = host, port
        access.check_address(host, port)
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buttons = 0
        try:
            self._handshake(password)
        except Exception:
            self.sock.close()
            raise

    # -- plumbing ---------------------------------------------------------
    def _recv(self, n: int) -> bytes:
        data = bytearray()
        while len(data) < n:
            chunk = self.sock.recv(min(n - len(data), 1 << 20))
            if not chunk:
                raise VNCError("connection closed by the VNC server")
            data += chunk
        return bytes(data)

    def _handshake(self, password: str):
        version = self._recv(12)
        if not version.startswith(b"RFB "):
            raise VNCError(f"not a VNC server: {version!r}")
        self.sock.sendall(b"RFB 003.003\n")
        (sec,) = struct.unpack(">I", self._recv(4))
        if sec == 0:
            (n,) = struct.unpack(">I", self._recv(4))
            raise VNCError("VNC refused: " + self._recv(n).decode(errors="replace"))
        if sec == 2:
            if not password:
                raise VNCError("VNC server wants a password (target field vnc.password)")
            self.sock.sendall(vnc_response(password, self._recv(16)))
            (result,) = struct.unpack(">I", self._recv(4))
            if result != 0:
                raise VNCError("VNC password rejected")
        elif sec != 1:
            raise VNCError(f"unsupported VNC security type {sec}")
        self.sock.sendall(b"\x01")  # shared: don't kick other viewers
        self.width, self.height = struct.unpack(">HH", self._recv(4))
        self._recv(16)  # server pixel format
        (n,) = struct.unpack(">I", self._recv(4))
        self.name = self._recv(n).decode(errors="replace")
        # 32 bpp, depth 24, big endian, true colour, R at 16, G at 8, B at 0
        self.sock.sendall(struct.pack(">BxxxBBBBHHHBBBxxx", 0, 32, 24, 1, 1, 255, 255, 255, 16, 8, 0))
        self.sock.sendall(struct.pack(">BxHi", 2, 1, 0))  # encodings: raw only

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- screen -----------------------------------------------------------
    def screenshot(self) -> tuple[int, int, list[bytes]]:
        """Full frame as RGB rows."""
        access.check_address(*self.address)
        w, h = self.width, self.height
        self.sock.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, w, h))
        frame = bytearray(w * h * 4)
        got = 0
        while True:
            (kind,) = struct.unpack(">B", self._recv(1))
            if kind == 0:  # FramebufferUpdate
                self._recv(1)
                (rects,) = struct.unpack(">H", self._recv(2))
                for _ in range(rects):
                    x, y, rw, rh, enc = struct.unpack(">HHHHi", self._recv(12))
                    if enc == -223:  # DesktopSize
                        self.width, self.height = rw, rh
                        return self.screenshot()
                    if enc != 0:
                        raise VNCError(f"unexpected encoding {enc}")
                    data = self._recv(rw * rh * 4)
                    for row in range(rh):
                        start = ((y + row) * w + x) * 4
                        frame[start:start + rw * 4] = data[row * rw * 4:(row + 1) * rw * 4]
                    got += rw * rh
                if got >= w * h:
                    break
                # partial update: ask for the rest
                self.sock.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, w, h))
            elif kind == 1:  # SetColourMapEntries
                self._recv(1)
                _, n = struct.unpack(">HH", self._recv(4))
                self._recv(n * 6)
            elif kind == 2:  # Bell
                continue
            elif kind == 3:  # ServerCutText
                self._recv(3)
                (n,) = struct.unpack(">I", self._recv(4))
                self._recv(n)
            else:
                raise VNCError(f"unexpected server message {kind}")
        rows = []
        for row in range(h):
            line = frame[row * w * 4:(row + 1) * w * 4]
            rgb = bytearray(w * 3)
            rgb[0::3] = line[1::4]
            rgb[1::3] = line[2::4]
            rgb[2::3] = line[3::4]
            rows.append(bytes(rgb))
        return w, h, rows

    # -- input ------------------------------------------------------------
    def pointer(self, x: int, y: int, buttons: int | None = None):
        access.check_address(*self.address)
        if buttons is not None:
            self.buttons = buttons
        self.sock.sendall(struct.pack(">BBHH", 5, self.buttons, max(0, x), max(0, y)))

    def click(self, x: int, y: int, count: int = 1, hold: float = 0.08, button: int = 1):
        self.pointer(x, y, 0)
        time.sleep(0.05)
        for _ in range(count):
            self.pointer(x, y, button)
            time.sleep(hold)
            self.pointer(x, y, 0)
            time.sleep(0.08)

    def drag(self, x0: int, y0: int, x1: int, y1: int, steps: int = 10):
        self.pointer(x0, y0, 1)
        for i in range(1, steps + 1):
            time.sleep(0.03)
            self.pointer(x0 + (x1 - x0) * i // steps, y0 + (y1 - y0) * i // steps)
        time.sleep(0.08)
        self.pointer(x1, y1, 0)

    def key_event(self, sym: int, down: bool):
        access.check_address(*self.address)
        self.sock.sendall(struct.pack(">BBxxI", 4, 1 if down else 0, sym))

    def key(self, name: str, mods: tuple[str, ...] = ()):
        syms = [keysym(m) for m in mods]
        for s in syms:
            self.key_event(s, True)
        k = keysym(name)
        self.key_event(k, True)
        time.sleep(0.03)
        self.key_event(k, False)
        for s in reversed(syms):
            self.key_event(s, False)
        time.sleep(0.03)

    def type_text(self, text: str):
        for ch in text:
            self.key("return" if ch == "\n" else ch)
