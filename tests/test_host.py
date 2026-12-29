"""Host-side tests: MacBinary, host ftpd <-> FTP client, native LaunchAPPL
client against a fake LaunchAPPLServer, PNG/MDSH, MCP protocol, CLI."""

import io
import json
import os
import socket
import struct
import tempfile
import threading
import unittest

from macdbg import ftpd, image, launchappl, macbinary
from macdbg.ftp import MacFTP, hfs_problems, parse_list_line, parse_mlsd_line
from macdbg.mcp_server import Server


class MacBinaryTest(unittest.TestCase):
    def test_roundtrip(self):
        f = macbinary.MacFile("Test App", b"APPL", b"MDbA", b"data" * 100, b"rsrc" * 33, 0x2100)
        blob = macbinary.encode(f)
        self.assertEqual(len(blob) % 128, 0)
        self.assertTrue(macbinary.is_macbinary(blob))
        g = macbinary.decode(blob)
        self.assertEqual((g.name, g.type, g.creator, g.data, g.rsrc, g.flags),
                         (f.name, f.type, f.creator, f.data, f.rsrc, f.flags))

    def test_plain_file_is_not_macbinary(self):
        self.assertFalse(macbinary.is_macbinary(b"hello" * 100))

    def test_retro68_launchapplserver_bin(self):
        path = os.path.expanduser("~/Retro68-build/build-target-ppc/LaunchAPPL/Server/LaunchAPPLServer.bin")
        if not os.path.exists(path):
            self.skipTest("no Retro68 build")
        app = macbinary.load_app(path)
        self.assertEqual((app.type, app.creator), (b"APPL", b"R68L"))
        self.assertTrue(app.rsrc)


class ListingTest(unittest.TestCase):
    def test_rumpus(self):
        e = parse_list_line("-r--r--r--   120  4096  4216 Nov 27 12:00 S4PPC-Debug.log")
        self.assertEqual((e.name, e.size, e.rsrc, e.is_dir), ("S4PPC-Debug.log", 4096, 120, False))
        d = parse_list_line("dr--r--r-- folder 3 Nov 27 12:00 Data Files")
        self.assertEqual((d.name, d.is_dir), ("Data Files", True))

    def test_agent_list_and_mlsd(self):
        e = parse_list_line("-rw-r--r-- 1 APPL MDbA      12345 Nov 27  2026 My App")
        self.assertEqual((e.name, e.type, e.creator, e.size), ("My App", "APPL", "MDbA", 12345))
        m = parse_mlsd_line("type=file;size=10;x.rsrc=5;x.type=TEXT;x.creator=ttxt; Read Me")
        self.assertEqual((m.name, m.size, m.rsrc, m.type), ("Read Me", 10, 5, "TEXT"))

    def test_hfs_names(self):
        self.assertEqual(hfs_problems("ok.txt"), [])
        self.assertTrue(hfs_problems("x" * 32))
        self.assertTrue(hfs_problems("a:b"))


class FtpdTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server, self.state = ftpd.make_server(self.tmp.name, "127.0.0.1", 0, password="pw")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_transfer_cycle(self):
        with MacFTP("127.0.0.1", self.port, "mac", "pw") as f:
            f.mkdir("/a/b")
            payload = os.urandom(300000)
            f.put(payload, "/a/b/file.bin")
            self.assertEqual(f.size("/a/b/file.bin"), len(payload))
            self.assertEqual(f.get("/a/b/file.bin"), payload)
            self.assertEqual(f.get("/a/b/file.bin", offset=1000), payload[1000:])
            names = [e.name for e in f.list("/a/b")]
            self.assertEqual(names, ["file.bin"])
            f.rename("/a/b/file.bin", "/a/moved.bin")
            f.delete("/a", recursive=True)
            self.assertEqual(f.list("/"), [])
        self.assertEqual(self.state.received[0]["bytes"], 300000)

    def test_root_escape_refused(self):
        with MacFTP("127.0.0.1", self.port, "mac", "pw") as f:
            with self.assertRaises(Exception):
                f.ftp.retrbinary("RETR ../../etc/passwd", lambda b: None)

    def test_wrong_password(self):
        with self.assertRaises(Exception):
            MacFTP("127.0.0.1", self.port, "mac", "nope")


class FakeLaunchServer(threading.Thread):
    def __init__(self, output=b"hello from mac\r"):
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.output = output
        self.received = None

    def run(self):
        conn, _ = self.sock.accept()
        with conn:
            def read(n):
                buf = b""
                while len(buf) < n:
                    buf += conn.recv(n - len(buf))
                return buf
            cmd, ftype, creator, dlen, rlen = struct.unpack(">B4s4sII", read(17))
            data, rsrc = read(dlen), read(rlen)
            self.received = (cmd, ftype, creator, data, rsrc)
            conn.sendall(struct.pack(">II", 0, len(self.output)) + self.output)


class LaunchApplTest(unittest.TestCase):
    def test_protocol(self):
        server = FakeLaunchServer()
        server.start()
        app = macbinary.MacFile("X", b"APPL", b"TEST", b"D" * 1000, b"R" * 500)
        result = launchappl.run("127.0.0.1", app, server.port)
        server.join(5)
        self.assertEqual(server.received, (1, b"APPL", b"TEST", b"D" * 1000, b"R" * 500))
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "hello from mac\n")


class ImageTest(unittest.TestCase):
    def test_mdsh_depths(self):
        for depth, row in ((8, bytes([0, 1, 1, 0])), (16, b"\x7c\x00\x03\xe0\x00\x1f\x7f\xff"),
                           (32, b"\0\xff\0\0" * 4)):
            colours = [(0, 0, 0), (0xFFFF, 0, 0)] if depth == 8 else []
            header = b"MDSH" + struct.pack(">HHHHIH", 1, 4 if depth != 16 else 4, 2, depth,
                                           len(row), len(colours))
            table = b"".join(struct.pack(">HHH", *c) for c in colours)
            w, h, rows = image.decode_mdsh(header + table + row * 2)
            self.assertEqual((w, h, len(rows[0])), (4, 2, 12))
        with tempfile.TemporaryDirectory() as tmp:
            image.write_png(os.path.join(tmp, "x.png"), 1, 1, [b"\xff\0\0"])
            self.assertTrue(open(os.path.join(tmp, "x.png"), "rb").read().startswith(b"\x89PNG"))


class McpTest(unittest.TestCase):
    def exchange(self, *messages):
        out = io.StringIO()
        server = Server(out)
        for message in messages:
            server.handle(message)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_initialize_and_list(self):
        replies = self.exchange(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2024-11-05")
        names = {t["name"] for t in replies[1]["result"]["tools"]}
        for needed in ("status", "put", "get", "launchappl_run", "screenshot", "ps", "ftpd_start",
                       "commit", "click", "sysinfo"):
            self.assertIn(needed, names)

    def test_ftpd_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            replies = self.exchange(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "ftpd_start", "arguments": {"root": tmp, "port": 0,
                                                                "host": "127.0.0.1"}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "ftpd_stop", "arguments": {}}})
            self.assertFalse(replies[0]["result"].get("isError"), replies[0])
            self.assertIn("127.0.0.1", replies[0]["result"]["content"][0]["text"])

    def test_missing_argument(self):
        reply = self.exchange({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "get", "arguments": {}}})[0]
        self.assertTrue(reply["result"]["isError"])


if __name__ == "__main__":
    unittest.main()


class AutotestHelpersTest(unittest.TestCase):
    def test_build_options_replaces_and_appends(self):
        from macdbg import ops_autotest
        text = ops_autotest.build_options("# base\r\nskip_intros=0\r\nvolume=5\r\n\r\n",
                                          [("autotest", "smoke.txt"), ("skip_intros", "1")])
        self.assertEqual(text, "# base\nskip_intros=1\nvolume=5\nautotest=smoke.txt\n")
        self.assertEqual(ops_autotest.parse_overrides(["a=b=c"]), [("a", "b=c")])
        with self.assertRaises(Exception):
            ops_autotest.parse_overrides(["novalue"])
        self.assertFalse(ops_autotest.hfs_ok("x" * 32))

    def test_bmp_bottom_up_24_bit(self):
        import struct
        from macdbg import image
        rows = [bytes([0, 0, 255] * 3) + b"\0\0\0", bytes([255, 0, 0] * 3) + b"\0\0\0"]
        pixels = b"".join(rows)
        blob = (b"BM" + struct.pack("<IHHI", 54 + len(pixels), 0, 0, 54)
                + struct.pack("<IiiHHIIiiII", 40, 3, 2, 1, 24, 0, len(pixels), 0, 0, 0, 0) + pixels)
        width, height, out = image.decode_bmp(blob)
        self.assertEqual((width, height), (3, 2))
        self.assertEqual(out[0], bytes([0, 0, 255] * 3))   # top row: blue
        self.assertEqual(out[1], bytes([255, 0, 0] * 3))   # bottom row: red


class ReachTest(unittest.TestCase):
    """status and the autotest say how a Mac is missing."""

    def setUp(self):
        from macdbg import ops
        self.reach = ops.reach
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]

    def tearDown(self):
        self.server.close()

    def test_agent_answers(self):
        def greet():
            conn, _ = self.server.accept()
            conn.sendall(b"220 ready\r\n")
            conn.close()
        thread = threading.Thread(target=greet)
        thread.start()
        self.assertEqual(self.reach("127.0.0.1", self.port, 2), "ok")
        thread.join()

    def test_connection_nobody_takes(self):
        self.assertIn(self.reach("127.0.0.1", self.port, 0.3), ("deaf", "gone"))  # gone: no ping in a sandbox

    def test_no_agent(self):
        self.server.close()
        self.assertEqual(self.reach("127.0.0.1", self.port, 2), "refused")


class WakeOnLanTest(unittest.TestCase):
    def test_magic_packet(self):
        from macdbg import wol
        packet = wol.magic_packet("00:03:93:d6:5f:ec")
        self.assertEqual(len(packet), 102)
        self.assertEqual(packet[:6], b"\xff" * 6)
        self.assertEqual(packet[6:12], bytes.fromhex("000393d65fec"))
        self.assertEqual(packet[-6:], bytes.fromhex("000393d65fec"))
        with self.assertRaises(ValueError):
            wol.magic_packet("00:03:93")

    def test_direct_and_relay(self):
        import importlib.util
        from http.server import ThreadingHTTPServer
        from macdbg import wol
        recv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        recv.bind(("127.0.0.1", 0))
        recv.settimeout(5)
        port = recv.getsockname()[1]
        self.addCleanup(recv.close)
        wol.send({"mac": "00-03-93-D6-5F-EC", "broadcast": "127.0.0.1", "port": port})
        self.assertEqual(recv.recvfrom(200)[0], wol.magic_packet("000393d65fec"))
        path = os.path.join(os.path.dirname(__file__), "..", "tools", "wol-relay", "wolrelay.py")
        spec = importlib.util.spec_from_file_location("wolrelay", path)
        relay = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(relay)
        server = ThreadingHTTPServer(("127.0.0.1", 0), relay.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        reply = wol.send({"mac": "00:03:93:d6:5f:ec", "broadcast": "127.0.0.1", "port": port,
                          "relay": url})
        self.assertIn("relay: magic packet", reply)
        self.assertEqual(recv.recvfrom(200)[0], wol.magic_packet("000393d65fec"))


class StartupDiskTest(unittest.TestCase):
    def test_boot_device_partition(self):
        from macdbg.ops import OpError
        from macdbg.ops_boot import boot_device_for
        self.assertEqual(boot_device_for(r"mac-io/ata-4@1f000/@0:10,\\:tbxi", 9),
                         r"mac-io/ata-4@1f000/@0:9,\\:tbxi")
        self.assertEqual(boot_device_for(r"hd:9,\\:tbxi", 10), r"hd:10,\\:tbxi")
        with self.assertRaises(OpError):
            boot_device_for("enet:bootp", 9)


class VNCTest(unittest.TestCase):
    def test_des_vector(self):
        from macdbg.vnc import des_encrypt
        self.assertEqual(des_encrypt(bytes.fromhex("133457799BBCDFF1"), bytes.fromhex("0123456789ABCDEF")).hex(),
                         "85e813540f0ab405")

    def test_keys(self):
        from macdbg.vnc import VNCError, keysym
        self.assertEqual(keysym("q"), ord("q"))
        self.assertEqual(keysym("cmd"), 0xFFE9)     # ARD: Alt_L = Command
        self.assertEqual(keysym("option"), 0xFFE7)  # ARD: Meta_L = Option
        with self.assertRaises(VNCError):
            keysym("nosuchkey")
