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
        self.info = ""  # SITE INFO reply (volume lines)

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

    def put(self, data, remote, fork="DATA", callback=None):
        if isinstance(data, str):
            with open(data, "rb") as handle:
                data = handle.read()
        self.files[remote] = (data, fork)
        if callback:
            callback(len(data))
        return len(data)

    def get(self, remote):
        if remote not in self.files:
            import ftplib
            raise ftplib.error_perm("550 not found")
        return self.files[remote][0]

    def site(self, command):
        self.sites.append(command)
        if command == "INFO":
            return self.info
        if command == "PS":
            return ""
        if command.startswith("LAUNCH"):
            return "launched 0.1234"
        if command.startswith("ALIAS "):
            path, _, name = command[6:].partition("\t")
            name = name or posixpath.basename(path)
            return ("ALIAS\n alias=/HD/Desktop Folder/" + name + "\n target=" + path
                    + " type=adrp creator=GAME icon=custom\nEnd")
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

    def test_folder_on_other_target(self):
        p = {**self.p, "target": "pb", "playtest_dir": "/X/Y"}
        own, imac = {"id": "pb"}, {"id": "imac", "root": "Playtesting"}
        self.assertEqual(ops_playtest.playtest_dir(p, own), "/X/Y")
        self.assertEqual(ops_playtest.playtest_dir(p, imac), "/Playtesting/Game PPC")
        with self.assertRaises(ops.OpError):
            ops_playtest.playtest_dir(p, {"id": "other", "root": ""})
        p["playtest_dirs"] = {"imac": "/Mac HD/Spiele/Game/"}
        self.assertEqual(ops_playtest.playtest_dir(p, imac), "/Mac HD/Spiele/Game")
        self.assertEqual(ops_playtest.playtest_dir(p, own), "/X/Y")

    def test_playtest_root_of_target(self):
        p = {**self.p, "target": "pb"}
        imac = {"id": "imac", "root": "Old", "playtest_root": "/Mac HD/Playtests/"}
        self.assertEqual(ops_playtest.playtest_dir(p, imac), "/Mac HD/Playtests/Game PPC")
        own = {"id": "pb", "playtest_root": "/HD/Playtests"}
        self.assertEqual(ops_playtest.playtest_dir(p, own), "/HD/Playtests/Game PPC")
        # an explicit project folder still wins on the own target
        self.assertEqual(ops_playtest.playtest_dir({**p, "playtest_dir": "/X/Y"}, own), "/X/Y")
        self.assertEqual(ops_playtest.playtest_dir(
            {**p, "playtest_dirs": {"imac": "/A/B"}}, imac), "/A/B")

    def test_startup_volume(self):
        info = ("machine=iMac\nvolume=Mac CD size_mb=600 free_mb=0 locked\n"
                "volume=Macintosh HD size_mb=1984 free_mb=900\nvolume=Data size_mb=10 free_mb=5")
        self.assertEqual(ops_playtest.startup_volume(info), "Macintosh HD")
        self.assertIsNone(ops_playtest.startup_volume("machine=iMac"))
        self.fake.site = lambda command: "volume=Ruby HD size_mb=8000 free_mb=1984"
        t = {"id": "imac", "agent": {}}
        self.assertEqual(ops_playtest.detect_playtest_root(t), "/Ruby HD/Playtests")
        self.assertEqual(ops_playtest.detect_playtest_root(t, ""), "/Ruby HD")

    def test_deploy_to_other_target(self):
        p = {**self.p, "target": "pb"}
        out = ops_playtest.playtest_deploy({"id": "imac", "agent": {}, "root": "Play"}, p,
                                           self.binary, build=False)
        self.assertEqual(out["target"], "imac")
        self.assertEqual(out["folder"], "/Play/Game PPC")
        self.assertTrue(any(k.startswith("/Play/Game PPC/") for k in self.fake.files))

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

        self.assertIn(ops_playtest.DATA_MARK, names)

        # second run, data untouched: the marker says so, only the app is copied
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False)
        self.assertIn("only the app", out["data"])
        self.assertTrue(out["data_state"]["current"])

        # third run: unchanged files skipped, kept settings not overwritten
        with open(os.path.join(self.build, "Game Bundle/Game.set"), "wb") as handle:
            handle.write(b"changed!")
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False, launch=True)
        self.assertEqual(out["data"]["uploaded"], 0)
        self.assertEqual(out["data"]["unchanged"], 2)
        self.assertEqual(out["data"]["kept"], ["Game.set"])
        self.assertEqual(out["psn"], "0.1234")

    def test_desktop_alias(self):
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False,
                                           desktop_alias=True)
        self.assertIn("ALIAS /HD/Playtest/Game PPC/Game\tGame PPC", self.fake.sites)
        self.assertEqual(out["alias"], "/HD/Desktop Folder/Game PPC")
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False,
                                           desktop_alias=True, alias_name="Spiel")
        self.assertEqual(out["alias"], "/HD/Desktop Folder/Spiel")
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False)
        self.assertNotIn("alias", out)

    def test_alias_reply_and_names(self):
        info = ops.make_alias(self.fake, "/HD/Games/My Game/Game")
        self.assertEqual(info, {"alias": "/HD/Desktop Folder/Game", "target": "/HD/Games/My Game/Game",
                                "type": "adrp", "creator": "GAME", "icon": "custom"})
        with self.assertRaises(ops.OpError):
            ops.make_alias(self.fake, "/HD/Game", "a/b")

    def test_full_and_app_only(self):
        ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False)
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False, full=True)
        self.assertEqual(out["data"]["unchanged"], 2)
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False, data=False)
        self.assertIn("only the app", out["data"])

    def test_progress_meter(self):
        seen = []

        class Job:
            def say(self, text):
                seen.append(text)

            def set_progress(self, **fields):
                self.progress = {**getattr(self, "progress", {}), **fields}
        job = Job()
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False,
                                           progress=job.say)
        self.assertEqual(job.progress["files_done"], job.progress["files_total"])
        self.assertEqual(job.progress["files_total"], out["data"]["uploaded"])
        self.assertEqual(job.progress["bytes_done"], job.progress["bytes_total"])
        self.assertTrue(any(line.startswith("[1/3] put ") for line in seen))

    def test_space_check(self):
        self.fake.info = "os=9.2.2\nvolume=HD size_mb=1000 free_mb=1\nvolume=Other size_mb=9 free_mb=9"
        big = os.path.join(self.build, "Game Bundle/Data/big.dat")
        with open(big, "wb") as handle:
            handle.truncate(3 * 1048576)
        with self.assertRaises(ops.OpError) as caught:
            ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False)
        self.assertIn("not enough space", str(caught.exception))
        self.assertEqual(self.fake.files, {})  # nothing copied
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False, force=True)
        self.assertIn("force", out["space"]["note"])
        # volume above 2 GB: the Mac reports at most 2 GB, so only a note
        self.fake.files.clear()
        self.fake.info = "volume=hd size_mb=2047 free_mb=1"
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False)
        self.assertIn("2 GB", out["space"]["note"])
        self.fake.info = "volume=HD size_mb=1000 free_mb=500"
        out = ops_playtest.playtest_deploy(self.t, self.p, self.binary, build=False, full=True)
        self.assertTrue(out["space"]["enough"])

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
