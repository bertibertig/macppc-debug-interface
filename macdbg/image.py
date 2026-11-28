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


def decode_bmp(blob: bytes) -> tuple[int, int, list[bytes]]:
    """Uncompressed Windows BMP (8-bit indexed, 24 or 32 bit, top-down or
    bottom-up) -> (width, height, RGB rows): what the ports' in-app autotest
    writes for `shot`."""
    if blob[:2] != b"BM":
        raise ValueError("not a BMP")
    offset, header = struct.unpack("<II", blob[10:18])
    width, height, _, bits, compression = struct.unpack("<iiHHI", blob[18:34])
    if compression not in (0, 3) or bits not in (8, 24, 32):
        raise ValueError(f"unsupported BMP ({bits} bit, compression {compression})")
    table = []
    if bits == 8:
        count = struct.unpack("<I", blob[46:50])[0] or 256
        pos = 14 + header
        table = [bytes((blob[pos + 4 * i + 2], blob[pos + 4 * i + 1], blob[pos + 4 * i]))
                 for i in range(count)]
    top_down, height = height < 0, abs(height)
    stride = (width * bits // 8 + 3) & ~3
    rows = []
    for y in range(height):
        src = blob[offset + y * stride:offset + y * stride + width * bits // 8]
        if bits == 8:
            out = b"".join(table[i] if i < len(table) else b"\0\0\0" for i in src)
        else:
            step = bits // 8
            out = bytearray(width * 3)
            out[0::3] = src[2::step]
            out[1::3] = src[1::step]
            out[2::3] = src[0::step]
        rows.append(bytes(out))
    if not top_down:
        rows.reverse()
    return width, height, rows


def bmp_to_png(source: str, path: str) -> tuple[int, int]:
    with open(source, "rb") as handle:
        width, height, rows = decode_bmp(handle.read())
    write_png(path, width, height, rows)
    return width, height


def read_png(path: str) -> tuple[int, int, list[bytes]]:
    """8-bit RGB/RGBA/gray PNG -> (width, height, RGB rows). Enough for the
    reference images macdbg writes (and most others)."""
    with open(path, "rb") as handle:
        blob = handle.read()
    if blob[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path}: not a PNG")
    pos, idat, width = 8, b"", 0
    while pos < len(blob):
        length, kind = struct.unpack(">I4s", blob[pos:pos + 8])
        payload = blob[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", payload)
            if depth != 8 or interlace or colour not in (0, 2, 4, 6):
                raise ValueError(f"{path}: unsupported PNG (depth {depth}, colour {colour})")
        elif kind == b"IDAT":
            idat += payload
        pos += 12 + length
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[colour]
    raw = zlib.decompress(idat)
    stride = width * channels
    rows, prev = [], bytearray(stride)
    for y in range(height):
        kind = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = prev[i]
            corner = prev[i - channels] if i >= channels else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + ((left + up) >> 1)) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                pred = left if pa <= pb and pa <= pc else (up if pb <= pc else corner)
                line[i] = (line[i] + pred) & 255
        prev = line
        if channels == 3:
            rows.append(bytes(line))
        elif channels == 4:
            rows.append(bytes(b for x in range(width) for b in line[x * 4:x * 4 + 3]))
        else:
            rows.append(bytes(line[x * channels] for x in range(width) for _ in range(3)))
    return width, height, rows


def compare(rows_a, rows_b, width, height, region=None, threshold=24):
    """Fraction of pixels in `region` (x, y, w, h) whose channels differ by
    more than `threshold`, plus diff rows (red = different, grey = same)."""
    x0, y0, w, h = region or (0, 0, width, height)
    x1, y1 = min(width, x0 + w), min(height, y0 + h)
    differing, total, diff_rows = 0, 0, []
    for y in range(height):
        a, b = rows_a[y], rows_b[y]
        out = bytearray(width * 3)
        for x in range(width):
            i = x * 3
            inside = x0 <= x < x1 and y0 <= y < y1
            bad = inside and (abs(a[i] - b[i]) > threshold or abs(a[i + 1] - b[i + 1]) > threshold
                              or abs(a[i + 2] - b[i + 2]) > threshold)
            if inside:
                total += 1
                differing += bad
            grey = (a[i] + a[i + 1] + a[i + 2]) // 6 + (40 if inside else 0)
            out[i:i + 3] = (255, 0, 0) if bad else (grey, grey, grey)
        diff_rows.append(bytes(out))
    return differing / max(total, 1), diff_rows
