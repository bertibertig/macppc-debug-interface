"""Recordings of MacDbgAgent (`SITE VIDEO`, format in docs/PROTOCOL.md): reads
the record stream and turns it into an MP4; shrinks videos for a chat and cuts
them for the docs. Needs ffmpeg/ffprobe, otherwise only the standard library.
"""

from __future__ import annotations

import array
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave

HEADER = 32
_HEAD = struct.Struct(">4sBBHIIQII")
AUDIO_GAP = 0.08  # seconds the sound may be off its place before silence fills it


class VideoError(RuntimeError):
    pass


def need_ffmpeg():
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise VideoError(f"{tool} not installed")


def _run(command: list[str], **kwargs) -> bytes:
    proc = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, **kwargs)
    if proc.returncode:
        raise VideoError(f"{command[0]} failed: " + proc.stderr.decode(errors="replace")[-600:])
    return proc.stdout


# ----------------------------------------------------------------------------------
# the record stream
# ----------------------------------------------------------------------------------

def records(handle):
    """(type, key, seconds, a, b, payload) of every complete record; a stream
    cut off by a crash simply ends."""
    while True:
        head = handle.read(HEADER)
        if len(head) < HEADER:
            return
        magic, kind, key, _, total, size, us, a, b = _HEAD.unpack(head)
        if magic != b"MDRF" or total < HEADER or total % HEADER or size > total - HEADER:
            raise VideoError(f"damaged recording at byte {handle.tell() - HEADER}")
        body = handle.read(total - HEADER)
        if len(body) < total - HEADER:
            return
        yield chr(kind), bool(key), us / 1e6, a, b, body[:size]


def apply_picture(frame: bytearray, width: int, height: int, body: bytes):
    """Copies the changed 16-pixel blocks (32 bytes each) into the picture."""
    blocks = width // 16
    mask_len = (blocks + 31) // 32 * 4
    full = ((1 << blocks) - 1) << (mask_len * 8 - blocks)
    top = 1 << (mask_len * 8 - 1)
    pos, row = 0, 0
    for _ in range(height):
        mask = int.from_bytes(body[pos:pos + mask_len], "big")
        pos += mask_len
        if mask == full:
            frame[row:row + width * 2] = body[pos:pos + width * 2]
            pos += width * 2
        elif mask:
            at = row
            while mask:
                if mask & top:
                    frame[at:at + 32] = body[pos:pos + 32]
                    pos += 32
                mask = (mask << 1) & (2 * top - 1)
                at += 32
        row += width * 2
    if pos != len(body) or len(frame) != width * height * 2:
        raise VideoError("damaged picture in the recording")


class _Sound:
    """Sound chunks on one time line, as 16-bit samples in the format of the first."""

    def __init__(self):
        self.rate = self.channels = 0
        self.data = array.array("h")

    def add(self, seconds: float, rate: int, channels: int, bits: int, body: bytes):
        if bits == 8:
            samples = array.array("h", ((v - 128) << 8 for v in body))
        else:
            samples = array.array("h", body[:len(body) & ~1])
            if sys.byteorder == "little":
                samples.byteswap()
        if not rate or channels not in (1, 2):
            return
        if not self.rate:
            self.rate, self.channels = rate, channels
        if channels != self.channels:
            if channels == 1:
                samples = array.array("h", (v for s in samples for v in (s, s)))
            else:
                samples = array.array("h", ((samples[i] + samples[i + 1]) // 2
                                            for i in range(0, len(samples) - 1, 2)))
        if rate != self.rate:
            n, c = len(samples) // self.channels, self.channels
            samples = array.array("h", (samples[i * rate // self.rate * c + k]
                                        for i in range(n * self.rate // rate) for k in range(c)))
        want = int(seconds * self.rate)
        have = len(self.data) // self.channels
        if want - have > AUDIO_GAP * self.rate:
            self.data.frombytes(bytes((want - have) * self.channels * 2))
        self.data.extend(samples)

    def write(self, path: str):
        data = self.data
        if sys.byteorder == "big":
            data = data[:]
            data.byteswap()
        with wave.open(path, "wb") as out:
            out.setnchannels(self.channels)
            out.setsampwidth(2)
            out.setframerate(self.rate)
            out.writeframes(data.tobytes())


def _survey(raw: str) -> dict:
    """First pass: how long each picture size is on, and the sound."""
    sizes: dict[tuple, float] = {}
    sound, end, last, size, pictures, first = _Sound(), 0.0, 0.0, None, 0, None
    with open(raw, "rb") as handle:
        for kind, _, at, a, b, body in records(handle):
            if kind == "P":
                continue
            end = max(end, at)
            if kind == "V":
                if size:
                    sizes[size] = sizes.get(size, 0.0) + at - last
                step = b >> 16
                size, last = ((a >> 16) * step, (a & 0xFFFF) * step), at
                pictures += 1
                first = at if first is None else first
            elif kind == "A":
                sound.add(at, a, b >> 16, b & 0xFFFF, body)
    if size:
        sizes[size] = sizes.get(size, 0.0) + max(end - last, 0.001)
    return {"sizes": sizes, "sound": sound, "end": end, "pictures": pictures, "first": first or 0.0}


def convert(raw: str, out: str, fps: int = 30, extra_audio: str | None = None,
            audio_offset: float = 0.0, progress=None) -> dict:
    """Record stream -> MP4 (H.264, AAC) with a constant picture rate: each
    picture stays until the next one. A change of the picture size (menu and
    game, desktop) starts a new part, scaled to the size shown longest."""
    need_ffmpeg()
    info = _survey(raw)
    if not info["pictures"]:
        raise VideoError("the recording holds no picture")
    cw, ch = max(info["sizes"], key=info["sizes"].get)
    cw, ch = cw & ~1, ch & ~1
    total = max(1, round(info["end"] * fps))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(out)), prefix=".video-") as tmp:
        parts: list[str] = []
        proc = None
        frame, size, written = bytearray(), None, 0

        def finish():
            if proc:
                proc.stdin.close()
                if proc.wait():
                    raise VideoError("ffmpeg failed: " + open(os.path.join(tmp, "log"), encoding="utf-8",
                                                              errors="replace").read()[-600:])

        def hold(until: int):
            nonlocal written
            while written < until:
                proc.stdin.write(frame)
                written += 1

        try:
            with open(raw, "rb") as handle:
                for kind, key, at, a, b, body in records(handle):
                    if kind != "V":
                        continue
                    w, h, step = a >> 16, a & 0xFFFF, b >> 16
                    index = min(round(at * fps), total - 1)
                    if size != (w, h, step):
                        if not key:
                            raise VideoError("picture size changed without a full picture")
                        if proc:
                            hold(index)
                            if written >= index + 1:  # two sizes within one picture of the video
                                index = written
                            finish()
                        size, frame = (w, h, step), bytearray(w * h * 2)
                        whole = cw % w == 0 and ch % h == 0 and cw // w == ch // h
                        parts.append(os.path.join(tmp, f"part{len(parts)}.mp4"))
                        with open(os.path.join(tmp, "log"), "w", encoding="utf-8") as log:
                            proc = subprocess.Popen(
                                ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb555be",
                                 "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf",
                                 f"scale={cw}:{ch}:force_original_aspect_ratio=decrease:flags="
                                 f"{'neighbor' if whole else 'bicubic'},pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2,setsar=1",
                                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                                 "-video_track_timescale", "15360", parts[-1]],
                                stdin=subprocess.PIPE, stderr=log)
                        apply_picture(frame, w, h, body)
                        proc.stdin.write(frame)  # every part has at least one picture
                        written += 1
                    else:
                        hold(index)
                        apply_picture(frame, w, h, body)
                    if progress and written % (fps * 10) == 0:
                        progress(f"{written / fps:.0f} of {info['end']:.0f} s")
            hold(max(total, written + (1 if written == 0 else 0)))
            finish()
            proc = None
        except BrokenPipeError:
            raise VideoError("ffmpeg ended: " + open(os.path.join(tmp, "log"), encoding="utf-8",
                                                     errors="replace").read()[-600:]) from None
        finally:
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()
        with open(os.path.join(tmp, "parts.txt"), "w", encoding="utf-8") as listing:
            listing.writelines(f"file '{os.path.basename(p)}'\n" for p in parts)
        command = ["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-i", os.path.join(tmp, "parts.txt")]
        audio = None
        if info["sound"].rate:
            info["sound"].write(os.path.join(tmp, "sound.wav"))
            command += ["-i", os.path.join(tmp, "sound.wav")]
            audio = "app"
        elif extra_audio and os.path.exists(extra_audio) and os.path.getsize(extra_audio) > 100:
            command += ["-itsoffset", f"{audio_offset:.3f}", "-i", extra_audio]
            audio = "line in"
        command += ["-c:v", "copy"]
        if audio:
            command += ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "128k", "-t", f"{written / fps:.3f}"]
        _run([*command, "-movflags", "+faststart", os.path.abspath(out)])
    return {"file": out, "seconds": round(written / fps, 1), "bytes": os.path.getsize(out),
            "width": cw, "height": ch, "pictures": info["pictures"],
            "pictures_per_second": round(info["pictures"] / max(info["end"], 0.001), 1), "audio": audio}


# ----------------------------------------------------------------------------------
# import: small copies for a chat, cut ones for the docs
# ----------------------------------------------------------------------------------

def probe(path: str) -> dict:
    need_ffmpeg()
    data = json.loads(_run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json",
                            os.path.abspath(path)]))
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    seconds = float(data["format"].get("duration", 0) or 0)
    if not video or seconds <= 0:
        raise VideoError(f"{path} is not a video")
    return {"seconds": seconds, "width": video["width"], "height": video["height"],
            "audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def export(source: str, out: str, start: float = 0.0, end: float | None = None, max_mb: float = 10.0,
           max_height: int = 720) -> dict:
    """An MP4 every browser and chat plays, at most max_mb: good quality if
    that fits, else two passes at the bit rate that does."""
    info = probe(source)
    end = info["seconds"] if end is None else min(end, info["seconds"])
    seconds = end - start
    if start < 0 or seconds <= 0:
        raise VideoError(f"nothing between {start} and {end} s (the video has {info['seconds']:.1f} s)")
    limit = int(max_mb * 1_000_000)
    height = min(max_height, info["height"]) & ~1
    source, out = os.path.abspath(source), os.path.abspath(out)
    if source == out:
        raise VideoError("source and destination are the same file")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    common = ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", source,
              "-map", "0:v:0", "-vf", f"scale=-2:{height}", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    sound = ["-map", "0:a:0", "-c:a", "aac", "-b:a", "96k"] if info["audio"] else []
    _run([*common, "-preset", "medium", "-crf", "24", *sound, "-movflags", "+faststart", out])
    if os.path.getsize(out) > limit:
        rate = limit * 8 * 0.94 / seconds - (96_000 if sound else 0)
        if rate < 100_000:
            os.remove(out)
            raise VideoError(f"{seconds:.0f} s do not fit into {max_mb} MB: cut it (start, end) or allow more (max_mb)")
        with tempfile.TemporaryDirectory() as tmp:
            passes = ["-preset", "medium", "-b:v", str(int(rate)), "-maxrate", str(int(rate * 1.5)),
                      "-bufsize", str(int(rate * 2)), "-passlogfile", os.path.join(tmp, "pass")]
            _run([*common, *passes, "-pass", "1", "-an", "-f", "null", os.devnull])
            _run([*common, *passes, "-pass", "2", *sound, "-movflags", "+faststart", out])
        if os.path.getsize(out) > limit:
            size = os.path.getsize(out)
            os.remove(out)
            raise VideoError(f"still {size / 1e6:.1f} MB at the lowest rate: cut it or allow more (max_mb)")
    return {"file": out, "seconds": round(seconds, 1), "bytes": os.path.getsize(out), "height": height,
            "audio": info["audio"]}


def sheet(path: str, out: str, columns: int = 4, rows: int = 3, width: int = 320) -> str:
    """Contact sheet (PNG): evenly spaced pictures, for readers that cannot
    play a video - a chat with Claude above all."""
    seconds = probe(path)["seconds"]
    _run(["ffmpeg", "-loglevel", "error", "-y", "-i", os.path.abspath(path), "-vf",
          f"fps={columns * rows}/{seconds:.3f}:round=up,scale={width}:-2,tile={columns}x{rows}:padding=4",
          "-frames:v", "1", os.path.abspath(out)])
    return out


def still(path: str, out: str, at: float) -> str:
    _run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{at:.3f}", "-i", os.path.abspath(path),
          "-frames:v", "1", "-q:v", "3", os.path.abspath(out)])
    return out
