"""MacBinary I/II/III reading and MacBinary II writing.

A Mac file has a data fork, a resource fork and Finder info (type, creator,
flags). MacBinary packs all three into one byte stream: a 128-byte header,
the data fork padded to 128 bytes, the resource fork padded to 128 bytes.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field

MAC_EPOCH_OFFSET = 2082844800  # seconds between 1904-01-01 and 1970-01-01


def crc16_xmodem(data: bytes, crc: int = 0) -> int:
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def _pad(n: int) -> int:
    return (128 - n % 128) % 128


@dataclass
class MacFile:
    name: str
    type: bytes = b"????"
    creator: bytes = b"????"
    data: bytes = b""
    rsrc: bytes = b""
    flags: int = 0  # Finder flags (16 bit)
    created: int = 0  # Mac seconds since 1904
    modified: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def type_str(self) -> str:
        return self.type.decode("mac_roman")

    @property
    def creator_str(self) -> str:
        return self.creator.decode("mac_roman")


def is_macbinary(blob: bytes) -> bool:
    if len(blob) < 128 or blob[0] != 0 or blob[74] != 0 or blob[82] != 0:
        return False
    if not 1 <= blob[1] <= 63:
        return False
    data_len, rsrc_len = struct.unpack(">II", blob[83:91])
    if data_len > 0x7FFFFFFF or rsrc_len > 0x7FFFFFFF:
        return False
    if blob[122] >= 129:  # MacBinary II/III carry a CRC
        return crc16_xmodem(blob[:124]) == struct.unpack(">H", blob[124:126])[0]
    return 128 + data_len + rsrc_len <= len(blob) + 256


def decode(blob: bytes) -> MacFile:
    if not is_macbinary(blob):
        raise ValueError("not a MacBinary file")
    name_len = blob[1]
    name = blob[2:2 + name_len].decode("mac_roman")
    ftype, creator = blob[65:69], blob[69:73]
    data_len, rsrc_len, created, modified = struct.unpack(">IIII", blob[83:99])
    flags = (blob[73] << 8) | blob[101]
    secondary = struct.unpack(">H", blob[120:122])[0] if blob[122] >= 129 else 0
    pos = 128 + secondary + _pad(secondary)
    data = blob[pos:pos + data_len]
    pos += data_len + _pad(data_len)
    rsrc = blob[pos:pos + rsrc_len]
    return MacFile(name, ftype, creator, data, rsrc, flags, created, modified)


def encode(f: MacFile) -> bytes:
    name = f.name.encode("mac_roman", "replace")[:63]
    header = bytearray(128)
    header[1] = len(name)
    header[2:2 + len(name)] = name
    header[65:69] = f.type.ljust(4, b" ")[:4]
    header[69:73] = f.creator.ljust(4, b" ")[:4]
    header[73] = (f.flags >> 8) & 0xFF
    header[83:99] = struct.pack(">IIII", len(f.data), len(f.rsrc), f.created, f.modified)
    header[101] = f.flags & 0xFF
    header[122] = 129
    header[123] = 129
    header[124:126] = struct.pack(">H", crc16_xmodem(bytes(header[:124])))
    return (bytes(header) + f.data + b"\0" * _pad(len(f.data))
            + f.rsrc + b"\0" * _pad(len(f.rsrc)))


def _read_appledouble(path: str) -> tuple[bytes, bytes, bytes] | None:
    """Returns (rsrc, type, creator) from an AppleDouble header file."""
    with open(path, "rb") as handle:
        blob = handle.read()
    if len(blob) < 26 or blob[:4] not in (b"\x00\x05\x16\x07", b"\x00\x05\x16\x00"):
        return None
    count = struct.unpack(">H", blob[24:26])[0]
    rsrc, ftype, creator = b"", b"????", b"????"
    for index in range(count):
        entry_id, offset, length = struct.unpack(">III", blob[26 + 12 * index:38 + 12 * index])
        if entry_id == 2:
            rsrc = blob[offset:offset + length]
        elif entry_id == 9 and length >= 8:
            ftype, creator = blob[offset:offset + 4], blob[offset + 4:offset + 8]
    return rsrc, ftype, creator


def load_app(path: str) -> MacFile:
    """Loads a Mac application from a Retro68 build output.

    Accepts MacBinary (.bin), a bare data fork with an AppleDouble partner
    (`%Name` or `._Name`, as Retro68 writes them), or a raw .APPL file with a
    sibling `.rsrc`/`.r.rsrc.bin` resource fork."""
    with open(path, "rb") as handle:
        blob = handle.read()
    if is_macbinary(blob):
        return decode(blob)
    directory, base = os.path.split(path)
    name = os.path.splitext(base)[0] if base.lower().endswith((".appl", ".pef")) else base
    for partner in (f"%{base}", f"._{base}"):
        candidate = os.path.join(directory, partner)
        if os.path.exists(candidate):
            double = _read_appledouble(candidate)
            if double:
                rsrc, ftype, creator = double
                return MacFile(name, ftype, creator, blob, rsrc)
    return MacFile(name, b"APPL", b"????", blob, b"")


def from_local(path: str, ftype: bytes | None = None, creator: bytes | None = None) -> MacFile:
    """A plain host file as a MacFile (data fork only), typing text files."""
    with open(path, "rb") as handle:
        data = handle.read()
    if ftype is None:
        text = os.path.splitext(path)[1].lower() in TEXT_EXTENSIONS
        ftype, creator = (b"TEXT", b"ttxt") if text else (b"BINA", b"????")
    return MacFile(os.path.basename(path), ftype, creator or b"????", data)


TEXT_EXTENSIONS = {".txt", ".log", ".cfg", ".ini", ".c", ".h", ".cc", ".cpp", ".md",
                   ".csv", ".json", ".xml", ".sh", ".py", ".r", ".lua", ".txt~"}
