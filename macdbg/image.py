"""PNG writing and decoding of MacDbgAgent screen dumps (no dependencies).

MacDbgAgent `SITE SHOT` file format ("MDSH", all big endian):

    0  4  magic 'MDSH'
    4  2  version (1)
    6  2  width
    8  2  height
   10  2  pixel size (1, 2, 4, 8, 16, 32)
   12  4  rowBytes
   16  2  colour count n (indexed depths, else 0)
   18  6n colour table: u16 red, green, blue
   ..     height * rowBytes pixel rows as in the frame buffer
"""

from __future__ import annotations

import struct
import zlib


def write_png(path: str, width: int, height: int, rgb_rows: list[bytes]):
    raw = b"".join(b"\0" + row for row in rgb_rows)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n")
        handle.write(chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)))
        handle.write(chunk(b"IDAT", zlib.compress(raw, 6)))
        handle.write(chunk(b"IEND", b""))


def decode_mdsh(blob: bytes) -> tuple[int, int, list[bytes]]:
    if blob[:4] != b"MDSH":
        raise ValueError("not a MacDbgAgent screen dump")
    _, width, height, depth, row_bytes, colours = struct.unpack(">HHHHIH", blob[4:18])
    pos = 18
    table = []
    for index in range(colours):
        r, g, b = struct.unpack(">HHH", blob[pos + 6 * index:pos + 6 * index + 6])
        table.append(bytes((r >> 8, g >> 8, b >> 8)))
    pos += 6 * colours
    rows = []
    for y in range(height):
        src = blob[pos + y * row_bytes:pos + (y + 1) * row_bytes]
        if depth == 32:
            out = bytearray(width * 3)
            out[0::3] = src[1:4 * width:4]
            out[1::3] = src[2:4 * width:4]
            out[2::3] = src[3:4 * width:4]
        elif depth == 16:
            out = bytearray(width * 3)
            for x in range(width):
                v = (src[2 * x] << 8) | src[2 * x + 1]
                r, g, b = (v >> 10) & 31, (v >> 5) & 31, v & 31
                out[3 * x:3 * x + 3] = bytes(((r << 3) | (r >> 2), (g << 3) | (g >> 2),
                                              (b << 3) | (b >> 2)))
        elif depth in (1, 2, 4, 8):
            per_byte = 8 // depth
            mask = (1 << depth) - 1
            out = bytearray()
            for x in range(width):
                byte = src[x // per_byte]
                shift = 8 - depth * (x % per_byte + 1)
                index = (byte >> shift) & mask
                out += table[index] if index < len(table) else b"\0\0\0"
        else:
            raise ValueError(f"unsupported pixel size {depth}")
        rows.append(bytes(out))
    return width, height, rows


def mdsh_to_png(blob: bytes, path: str) -> tuple[int, int]:
    width, height, rows = decode_mdsh(blob)
    write_png(path, width, height, rows)
    return width, height
