"""project_playtest: build, copy app + game data into the playtest folder (fake agent)."""

import contextlib
import os
import posixpath
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from macdbg import ops, ops_playtest


class FakeAgent:
    def __init__(self):
        self.root = ""
        self.files = {}   # path -> (bytes, fork)
        self.dirs = set()
        self.sites = []

    def list(self, remote):
        if remote not in self.dirs:
            import ftplib
            raise ftplib.error_perm("550 no such folder")
        out = []
        for path, (data, _) in self.files.items():
            if posixpath.dirname(path) == remote:
                out.append(SimpleNamespace(name=posixpath.basename(path), size=len(data)))
        return out

    def mkdir(self, remote):
        parts = [p for p in remote.split("/") if p]
        for i in range(1, len(parts) + 1):
            self.dirs.add("/" + "/".join(parts[:i]))

    def put(self, data, remote, fork="DATA"):
        if isinstance(data, str):
            with open(data, "rb") as handle:
                data = handle.read()
        self.files[remote] = (data, fork)
        return len(data)

    def site(self, command):
        self.sites.append(command)
        if command == "PS":
            return ""
        if command.startswith("LAUNCH"):
            return "launched 0.1234"
        return "ok"


class PlaytestTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        self.build = os.path.join(d, "build")
        bundle = os.path.join(self.build, "Game Bundle")
        os.makedirs(os.path.join(bundle, "Data", ".hidden"))
        self.binary = os.path.join(self.build, "Game.bin")
        for path, size in (("Game.bin", 10), ("Game Bundle/Game.bin", 10), ("Game Bundle/Game.APPL", 9),
                           ("Game Bundle/.bundle-complete", 0), ("Game Bundle/Data/a.dat", 5),
                           ("Game Bundle/Data/screen (Battle End - Victory).cfg", 3),
                           ("Game Bundle/Game.set", 4)):
            with open(os.path.join(self.build, path), "wb") as handle:
                handle.write(b"x" * size)
        self.p = {"id": "g", "name": "Game PPC", "app": "Game", "mac_dir": "/HD/Coding/Game",
                  "build": self.binary, "repo": d, "playtest_keep": ["Game.set"]}
        self.t = {"id": "pb", "agent": {}}
        self.fake = FakeAgent()

        @contextlib.contextmanager
        def fake_agent(t, probe=False):
            yield self.fake
        self.patch = mock.patch.object(ops_playtest, "agent", fake_agent)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.dir.cleanup()

    def test_hfs_name_matches_ports(self):
        self.assertEqual(ops_playtest.hfs_name("short.dat"), "short.dat")
        long = ops_playtest.hfs_name("screen (Battle End - Victory).cfg")
        self.assertEqual(len(long), 31)
        self.assertTrue(long.startswith("screen (Battle End - ") and long.endswith(".cfg"))
        self.assertRegex(long, r"#[0-9A-F]{4}\.cfg$")

    def test_default_folder(self):
        self.assertEqual(ops_playtest.playtest_dir(self.p), "/HD/Playtest/Game PPC")
        self.assertEqual(ops_playtest.playtest_dir({**self.p, "playtest_dir": "/X/Y/"}), "/X/Y")
        with self.assertRaises(ops.OpError):
            ops_playtest.playtest_dir({"id": "n"})

    def test_deploy_copies_data_and_app(self):
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False)
        folder = "/HD/Playtest/Game PPC"
        names = {path[len(folder) + 1:]: fork for path, (_, fork) in self.fake.files.items()}
        self.assertEqual(names["Game"], "MACB")
        self.assertIn("Data/a.dat", names)
        self.assertIn("Game.set", names)
        self.assertIn(ops_playtest.BUILD_INFO, names)
        self.assertIn(ops_playtest.hfs_name("screen (Battle End - Victory).cfg"),
                      [posixpath.basename(n) for n in names])
        for skipped in ("Game.bin", "Game.APPL", ".bundle-complete"):
            self.assertNotIn(skipped, names)
        self.assertEqual(out["data"]["uploaded"], 3)
        self.assertEqual(out["data"]["hfs_short_names"], 1)

        # second run: unchanged files skipped, kept settings not overwritten
        with open(os.path.join(self.build, "Game Bundle/Game.set"), "wb") as handle:
            handle.write(b"changed!")
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False, launch=True)
        self.assertEqual(out["data"]["uploaded"], 0)
        self.assertEqual(out["data"]["unchanged"], 2)
        self.assertEqual(out["data"]["kept"], ["Game.set"])
        self.assertEqual(out["psn"], "0.1234")

    def test_patterns(self):
        pats = ["Data/", "Game.set", "!Data/*.cfg  # not needed", "# comment"]
        self.assertTrue(ops_playtest.selected("Data/a.dat", pats))
        self.assertTrue(ops_playtest.selected("data/A.DAT", pats))
        self.assertFalse(ops_playtest.selected("Data/x.cfg", pats))
        self.assertFalse(ops_playtest.selected("Readme.txt", pats))
        self.assertTrue(ops_playtest.selected("Readme.txt", ["!*.exe"]))
        self.assertFalse(ops_playtest.selected("Setup.EXE", ["!*.exe"]))

    def test_list_and_game_dir(self):
        game = os.path.join(self.dir.name, "original")
        os.makedirs(os.path.join(game, "data"))
        for rel in ("data/a.dat", "data/b.dat", "Setup.exe", "Manual.pdf"):
            with open(os.path.join(game, rel), "wb") as handle:
                handle.write(b"orig")
        with open(os.path.join(self.dir.name, ops_playtest.LIST_NAME), "w") as handle:
            handle.write("# test\nData/\nGame.set\n!Data/*.cfg\n")
        out = ops_playtest.playtest_deploy(self.t, {**self.p, "game_dir": game}, self.binary,
                                           build=False)
        self.assertTrue(out["list"].endswith(ops_playtest.LIST_NAME))
        folder = "/HD/Playtest/Game PPC/"
        got = {k[len(folder):]: v[0] for k, v in self.fake.files.items() if k.startswith(folder)}
        # bundle wins over the original folder (case-insensitive), b.dat only in the original
        self.assertEqual(got["Data/a.dat"], b"xxxxx")
        self.assertNotIn("data/a.dat", got)
        self.assertEqual(got["data/b.dat"], b"orig")
        for absent in ("Setup.exe", "Manual.pdf", "Data/screen (Battle End - Victory).cfg"):
            self.assertNotIn(absent, got)
        self.assertEqual(out["data"]["selected"], 3)

    def test_check_and_empty_folder(self):
        os.makedirs(os.path.join(self.build, "Game Bundle", "Save"))
        p = {**self.p, "target": "pb", "playtest_files": ["Data/", "Save/", "Music/", "!*.cfg"]}
        check = ops_playtest.check_data(p, self.binary)
        self.assertFalse(check["game_dir_set"])
        self.assertEqual(check["missing"], ["Music/"])
        self.assertIn("no original game folder", ops_playtest.describe_check(p, check))
        with mock.patch.object(ops_playtest, "_target", return_value={"id": "pb", "agent": {}}), \
                mock.patch.object(ops_playtest, "_project", return_value=p), \
                mock.patch.object(ops_playtest, "_auto_update", return_value=None):
            with self.assertRaises(ops_playtest.GameDataMissing):
                ops_playtest.op_project_playtest(project="g", build=False)
            out = ops_playtest.op_project_playtest(project="g", build=False, force=True, wait=10)
        self.assertEqual(out["job"]["state"], "done")
        self.assertIn("notice", out)
        self.assertIn("/HD/Playtest/Game PPC/Save", self.fake.dirs)
        self.assertEqual(out["job"]["result"]["data"]["selected"], 1)

    def test_build_command(self):
        with self.assertRaises(ops.OpError):
            ops_playtest.build_command(self.p, self.binary)
        open(os.path.join(self.build, "CMakeCache.txt"), "w").close()
        command, cwd = ops_playtest.build_command(self.p, self.binary)
        self.assertEqual(command[:3], ["cmake", "--build", self.build])
        self.assertEqual(ops_playtest.build_command({**self.p, "build_cmd": "make"}, self.binary)[0], "make")

    def test_build_failure_stops(self):
        p = {**self.p, "build_cmd": "echo broken >&2; exit 3"}
        with self.assertRaises(ops.OpError) as caught:
            ops_playtest.playtest_deploy(self.t, p, self.binary, build=True)
        self.assertIn("broken", str(caught.exception))
        self.assertEqual(self.fake.files, {})

    def test_registered(self):
        self.assertIn("project_playtest", ops.OPS)


if __name__ == "__main__":
    unittest.main()
