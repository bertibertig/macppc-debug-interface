"""Debug/test helpers of macdbg 0.3 that need no Mac: PNG compare, recorder
conversion, profile parsing, memory summary, scenario expectations."""

import os
import struct
import tempfile
import time
import unittest
import zlib

from macdbg import image
from macdbg import ops_debug as dbg
from macdbg import ops_test


def write_png(path, w, h, pixel):
    rows = b"".join(b"\0" + b"".join(bytes(pixel(x, y)) for x in range(w)) for y in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
                     chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class ImageTest(unittest.TestCase):
    def test_read_and_compare(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.png"), os.path.join(d, "b.png")
            write_png(a, 20, 10, lambda x, y: (x * 10, y * 20, 0))
            write_png(b, 20, 10, lambda x, y: (255, 255, 255) if (x < 2 and y < 5) else (x * 10, y * 20, 0))
            wa, ha, ra = image.read_png(a)
            wb, hb, rb = image.read_png(b)
            self.assertEqual((wa, ha, wb, hb), (20, 10, 20, 10))
            diff, _ = image.compare(ra, rb, 20, 10, None, 24)
            self.assertAlmostEqual(diff, 10 / 200)
            diff, _ = image.compare(ra, rb, 20, 10, [5, 0, 15, 10], 24)  # region x y w h
            self.assertEqual(diff, 0.0)


class RecorderTest(unittest.TestCase):
    def test_click_and_key_merging(self):
        events = [(100, 1, 0, 10, 20), (102, 2, 0, 10, 20), (110, 3, 0, 10, 20),
                  (120, 4, 0, 0, 0), (123, 5, 0, 0, 0)]
        steps = dbg.events_to_steps(events)
        self.assertEqual(steps[0], {"move": [10, 20]})
        self.assertIn({"click": [10, 20], "ticks": 8}, steps)
        self.assertIn({"key": 0}, steps)

    def test_modifiers_wrap_keys_in_one_sample(self):
        # shift (56) and y (16) went down and up in the same samples, bit order puts 16 first
        events = [(200, 4, 16, 0, 0), (200, 4, 56, 0, 0), (201, 5, 16, 0, 0), (201, 5, 56, 0, 0)]
        steps = [s for s in dbg.events_to_steps(events) if "sleep" not in s]
        self.assertEqual(steps, [{"keydown": 56}, {"key": 16}, {"keyup": 56}])

    def test_drag_stays_down_up(self):
        events = [(1, 2, 0, 10, 10), (5, 1, 0, 50, 50), (9, 3, 0, 50, 50)]
        kinds = [next(iter(s)) for s in dbg.events_to_steps(events) if "sleep" not in s]
        self.assertEqual(kinds, ["down", "move", "up"])


class ProfileTest(unittest.TestCase):
    TEXT = ("# MacDbgProfile app=Test anchor=16f0bd8c dropped=0 ticks=120 tb0=0:00000000 us0=0:00000000 "
            "tb1=0:01000000 us1=0:00100000\n"
            "F 16f0bd40 10 0:00002000 0:00001000\n"
            "E 0 16f0bd40 10 0:00002000\n")

    def test_parse_64bit_hex(self):
        prof = dbg.parse_profile(self.TEXT)
        self.assertEqual(prof["funcs"][0]["incl"], 0x2000)
        self.assertEqual(prof["funcs"][0]["self"], 0x1000)
        self.assertEqual(prof["edges"][0]["calls"], 10)
        self.assertAlmostEqual(prof["tb_per_us"], 16.0)


class MemoryTest(unittest.TestCase):
    def sample(self, minute, free, source="app", part=100000):
        return {"tick": int(minute * 3600), "source": source, "partition": part, "free": free,
                "maxblock": free}

    def test_leak_only_for_app_heap(self):
        app = [self.sample(m, 90000 - m * 10000) for m in range(5)]
        agent = [self.sample(m, 90000 - m * 10000, "agent", 1000000) for m in range(5)]
        out = dbg.mem_summary(app + agent)
        self.assertTrue(any("leak" in w for w in out["app"]["warnings"]))
        self.assertFalse(any("leak" in w for w in out["agent"]["warnings"]))

    def test_small_partition_warning(self):
        out = dbg.mem_summary([self.sample(0, 5000, "agent", 100000), self.sample(1, 5000, "agent", 100000)])
        self.assertTrue(any("SIZE" in w for w in out["agent"]["warnings"]))


class ExpectationTest(unittest.TestCase):
    def check(self, expect, lines, **out):
        scenario = ops_test.Scenario.__new__(ops_test.Scenario)
        scenario.s = {"name": "x", "expect": expect}
        base = {"psn": "0.1", "app_state": "exited", "asserts": [], "seconds": 3, "memory": {}}
        return {c["check"]: c["ok"] for c in scenario.expectations(lines, {**base, **out})}

    def test_defaults_and_patterns(self):
        got = self.check({"log_present": ["loaded"], "log_absent": ["ERROR"], "max_seconds": 2},
                         ["1 loaded map", "2 ERROR x"])
        self.assertEqual(got, {"clean exit": True, "no asserts": True, "log has /loaded/": True,
                               "log lacks /ERROR/": False, "<= 2 s": False})

    def test_crash_fails_clean_exit(self):
        self.assertFalse(self.check({}, [], app_state="crashed")["clean exit"])


class ClockTest(unittest.TestCase):
    def test_mac_time_arg(self):
        from macdbg import ops
        when = time.mktime((2026, 11, 28, 1, 2, 3, 0, 0, -1))
        self.assertEqual(ops.mac_time_arg(when), "2026-11-28 01:02:03")
        with self.assertRaises(ops.OpError):
            ops.mac_time_arg(time.mktime((2041, 1, 1, 0, 0, 0, 0, 0, -1)))


if __name__ == "__main__":
    unittest.main()
