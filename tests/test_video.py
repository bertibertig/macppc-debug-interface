"""Recordings: the record stream, the MP4 made of it, import, and start/stop
against a stand-in agent. Needs ffmpeg."""

import contextlib
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from macdbg import config, ops, ops_video, video  # noqa: E402

RED, BLUE = 0x7C00, 0x001F


def record(kind, seconds, a=0, b=0, body=b"", key=0):
    total = (32 + len(body) + 31) & ~31
    head = struct.pack(">4sBBHIIQII", b"MDRF", ord(kind), key, 0, total, len(body), round(seconds * 1e6), a, b)
    return (head + body).ljust(total, b"\0")


def picture(seconds, width, height, colour, key=True, blocks=None, step=1):
    """All blocks (key) or the given ones of every line in one colour."""
    count = width // 16
    chosen = range(count) if blocks is None else blocks
    mask = sum(1 << (31 - i % 32) << 32 * ((count + 31) // 32 - 1 - i // 32) for i in chosen)
    line = mask.to_bytes((count + 31) // 32 * 4, "big") + struct.pack(">H", colour) * 16 * len(chosen)
    return record("V", seconds, width << 16 | height, step << 16, line * height, key)


def tone(seconds, frames=2205, rate=22050):
    body = struct.pack(f">{frames}h", *(int(9000 * math.sin(i * 440 * 2 * math.pi / rate)) for i in range(frames)))
    return record("A", seconds, rate, 1 << 16 | 16, body)


def pixel(path, at, x, y):
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", path, "-frames:v", "1", "-vf",
                          f"crop=2:2:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return "".join("rgb"[i] for i in range(3) if out[i] > 128)


class PictureTest(unittest.TestCase):
    def test_changed_blocks_only(self):
        frame = bytearray(64 * 2 * 2)
        for raw in (picture(0, 64, 2, RED), picture(0, 64, 2, BLUE, False, [1, 3])):
            video.apply_picture(frame, 64, 2, next(video.records(io.BytesIO(raw)))[5])
        line = [struct.unpack_from(">H", frame, 32 * i)[0] for i in range(8)]
        self.assertEqual(line, [RED, BLUE, RED, BLUE] * 2)

    def test_more_than_32_blocks(self):
        frame = bytearray(640 * 2)
        video.apply_picture(frame, 640, 1, next(video.records(io.BytesIO(picture(0, 640, 1, BLUE, False, [0, 31, 39]))))[5])
        self.assertEqual([i for i in range(40) if frame[32 * i + 1]], [0, 31, 39])

    def test_cut_off_and_damaged_streams(self):
        whole = picture(0, 64, 2, RED) + picture(1, 64, 2, BLUE)
        self.assertEqual(len(list(video.records(io.BytesIO(whole[:-5])))), 1)
        with self.assertRaises(video.VideoError):
            list(video.records(io.BytesIO(b"x" * 64)))


class SoundTest(unittest.TestCase):
    def test_gap_becomes_silence(self):
        sound = video._Sound()
        sound.add(0, 1000, 1, 16, b"\x10\x00" * 100)
        sound.add(0.11, 1000, 1, 16, b"\x10\x00" * 100)  # a little late: no gap
        sound.add(1.0, 1000, 1, 16, b"\x10\x00" * 100)
        self.assertEqual(len(sound.data), 1100)
        self.assertEqual((sound.data[199], sound.data[500], sound.data[1000]), (4096, 0, 4096))

    def test_other_formats_follow_the_first(self):
        sound = video._Sound()
        sound.add(0, 1000, 2, 16, b"\x10\x00" * 200)
        sound.add(0.1, 500, 1, 8, b"\xff" * 50)
        self.assertEqual(len(sound.data), 400)
        self.assertEqual(sound.data[399], 127 << 8)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class ConvertTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def path(self, name):
        return os.path.join(self.dir, name)

    def make(self, *parts, **kwargs):
        with open(self.path("a.mdr"), "wb") as handle:
            handle.write(b"".join(parts))
        return video.convert(self.path("a.mdr"), self.path("a.mp4"), **kwargs)

    def test_times_sizes_and_sound(self):
        out = self.make(picture(0, 64, 48, RED), record("P", 0), *(tone(i / 10) for i in range(30)),
                        picture(1, 64, 48, BLUE, False), picture(2, 128, 96, RED, step=1), record("E", 3))
        self.assertEqual((out["width"], out["height"], out["audio"]), (64, 48, "app"))
        self.assertAlmostEqual(out["seconds"], 3, delta=0.1)
        self.assertAlmostEqual(video.probe(out["file"])["seconds"], 3, delta=0.15)
        self.assertEqual([pixel(out["file"], t, 30, 20) for t in (0.5, 1.5, 2.5)], ["r", "b", "r"])

    def test_no_picture(self):
        with self.assertRaises(video.VideoError):
            self.make(record("E", 1))

    def test_export_keeps_the_limit(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x480:d=4,noise=alls=60:allf=t",
                        self.path("n.mp4")], check=True)
        out = video.export(self.path("n.mp4"), self.path("s.mp4"), 1, 3, max_mb=0.4)
        self.assertLessEqual(out["bytes"], 400_000)
        self.assertAlmostEqual(video.probe(self.path("s.mp4"))["seconds"], 2, delta=0.1)
        with self.assertRaises(video.VideoError):
            video.export(self.path("n.mp4"), self.path("t.mp4"), max_mb=0.01)
        self.assertFalse(os.path.exists(self.path("t.mp4")))


class FakeAgent:
    """SITE VIDEO of an agent in bench mode."""
    stream = picture(0, 64, 48, RED) + record("E", 1)
    dead = False

    def __init__(self):
        self.said, self.ftp = [], self

    def site(self, command):
        if FakeAgent.dead:
            raise ConnectionResetError("gone")
        self.said.append(command)
        return "200 on=0 mode=bench elapsed_ms=1000 cost_us=4000 worst_us=4000 dropped=0 full=0 pending=99"

    def retrbinary(self, command, sink):
        self.said.append(command)
        sink(self.stream)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class OpsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.fake = FakeAgent()
        FakeAgent.dead = False

        @contextlib.contextmanager
        def agent(t, probe=False):
            yield self.fake
        for patch in (mock.patch.object(ops_video, "agent", agent),
                      mock.patch.object(config, "TARGETS_PATH", os.path.join(self.dir, "targets.json")),
                      mock.patch.dict(os.environ, {"MACDBG_PROJECT": self.dir}),
                      mock.patch.object(ops_video.dbg, "_project_repo", lambda: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.t = {"id": "mac", "agent": {}}

    def test_bench_recording_and_import(self):
        path = os.path.join(self.dir, ".macdbg", "video", "a.mp4")
        ops_video.video_start(self.t, path, "bench")
        self.assertIn("mode=bench fps100=200 budget=5 step=0 audio=0", self.fake.said[0])
        with self.assertRaises(ops.OpError):
            ops_video.video_start(self.t, path, "bench")
        out = ops_video.video_stop(self.t)
        self.assertEqual((out["load_percent"], out["width"]), (0.4, 64))
        self.assertEqual(self.fake.said[1:], ["VIDEO STOP", "SITE VIDEO STREAM", "VIDEO FREE"])
        self.assertFalse(os.path.exists(path[:-4] + ".mdr"))
        self.assertEqual(ops_video.video_stop(self.t), {"recording": None})
        self.assertEqual(ops_video.op_video_list()["recordings"][0]["file"], path)

        chat = ops_video.op_video_import("chat")
        self.assertTrue(os.path.exists(chat["file"]) and chat["png_base64"])
        for title in ("Größter Kampf", "Zweites Video"):
            out = ops_video.op_video_import("milestone", title=title, milestone="M7")
            self.assertTrue(os.path.exists(out["file"]) and os.path.exists(out["preview"]))
        with open(out["index"], encoding="utf-8") as handle:
            index = handle.read()
        self.assertIn("-groesster-kampf.mp4)", index)
        self.assertIn("## M7: Zweites Video", index)
        with self.assertRaises(ops.OpError):
            ops_video.op_video_import("milestone", title=title, milestone="M7")
        with self.assertRaises(ops.OpError):
            ops_video.op_video_import("milestone", title="no milestone")

    def test_frozen_mac_does_not_block_the_next_recording(self):
        path = os.path.join(self.dir, "a.mp4")
        ops_video.video_start(self.t, path, "bench")
        FakeAgent.dead = True
        self.assertIn("error", ops_video.stop_quietly(self.t))
        self.assertIsNone(ops_video.active(self.t))

    def test_capture_card(self):
        self.t["video"] = {"input": ["-re", "-f", "lavfi", "-i", "testsrc=s=64x48"],
                           "audio": ["-re", "-f", "lavfi", "-i", "sine"]}
        path = os.path.join(self.dir, "c.mp4")
        out = ops_video.video_start(self.t, path)
        self.assertEqual((out["source"], out["sound"]), ("capture", True))
        out = ops_video.video_stop(self.t)
        self.assertEqual((out["load_percent"], self.fake.said), (0.0, []))
        self.assertTrue(video.probe(path)["audio"])
        with open(path[:-4] + ".json", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["source"], "capture")

    def test_capture_that_fails_says_why(self):
        self.t["video"] = {"input": ["-i", "/nowhere"]}
        with self.assertRaisesRegex(ops.OpError, "nowhere"):
            ops_video.video_start(self.t, os.path.join(self.dir, "c.mp4"))
        self.assertIsNone(ops_video.active(self.t))


if __name__ == "__main__":
    unittest.main()
