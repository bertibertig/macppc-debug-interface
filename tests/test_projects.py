"""Project registry, legacy merge and update helpers (no Mac needed)."""

import json
import os
import tempfile
import unittest
from unittest import mock

from macdbg import config, ops, update


class ProjectRegistryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        self.legacy = os.path.join(d, "machines.json")
        with open(self.legacy, "w") as handle:
            json.dump({"pb": {"name": "PowerBook", "system": "Mac OS 9.2.2",
                              "ftp": {"host": "10.0.0.5", "port": 21, "username": "mac",
                                      "password": "secret"},
                              "launchappl": {"host": "10.0.0.5", "port": 1984}}}, handle)
        self.repo = os.path.join(d, "repo")
        os.makedirs(os.path.join(self.repo, "sub"))
        self.patches = [mock.patch.object(config, "TARGETS_PATH", os.path.join(d, "targets.json")),
                        mock.patch.object(config, "LEGACY_PATH", self.legacy),
                        mock.patch.object(config, "STATE_PATH", os.path.join(d, "state.json"))]
        for patch in self.patches:
            patch.start()
        ops.op_targets_import()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.dir.cleanup()

    def call(self, op_name, **kwargs):
        return ops.OPS[op_name].func(**kwargs)

    def test_auto_update_switch(self):
        from macdbg import ops_projects
        raw = config.load_for_write()
        raw["targets"].setdefault("pb", {})["agent"] = {"port": 2121}
        config.save_raw(raw)
        self.assertEqual(self.call("auto_update")["targets"], {"pb": "on"})
        self.call("auto_update", target="pb", state="off")
        self.assertFalse(ops_projects.auto_update_enabled(config.target("pb")))
        self.assertIsNone(ops_projects._auto_update(config.target("pb")))
        self.call("auto_update", target="pb", state="on")
        self.assertTrue(ops_projects.auto_update_enabled(config.target("pb")))
        self.call("auto_update", state="off")
        self.assertEqual(self.call("auto_update")["targets"], {"pb": "off"})
        self.call("auto_update", state="on")
        with mock.patch.dict(os.environ, {"MACDBG_AUTO_UPDATE": "0"}):
            self.assertFalse(ops_projects.auto_update_enabled(config.target("pb")))
        self.assertTrue(ops_projects.auto_update_enabled(config.target("pb")))

    def test_target_playtest_root(self):
        out = self.call("target_playtest_root", target="pb", folder="/Mac HD/Playtests/")
        self.assertEqual(out["playtest_root"], "/Mac HD/Playtests")
        self.assertEqual(config.target("pb")["playtest_root"], "/Mac HD/Playtests")
        self.call("target_playtest_root", target="pb", folder="")
        self.assertNotIn("playtest_root", config.target("pb"))
        with self.assertRaises(ops.OpError):
            self.call("target_playtest_root", target="pb", folder="Mac HD:Playtests")

    def test_import_keeps_passwords_out(self):
        with open(config.TARGETS_PATH) as handle:
            self.assertNotIn("secret", handle.read())
        self.assertEqual(config.target("pb")["ftp"]["password"], "secret")

    def test_add_edit_select_remove(self):
        self.call("project_add", name="s4", target="pb", app="S4PPC", repo=self.repo,
                  build="build/S4PPC.bin", logs=["S4PPC-Debug.log"])
        p = config.project("s4")
        self.assertEqual(p["build"], os.path.join(self.repo, "build/S4PPC.bin"))
        self.assertEqual(p["clean"], ["S4PPC-Debug.log"])
        self.assertEqual(p["launch"], "agent")
        self.call("project_edit", name="s4", mac_dir="/HD/S4", notes="")
        self.assertEqual(config.project("s4")["mac_dir"], "/HD/S4")
        with self.assertRaises(ops.OpError):
            self.call("project_add", name="bad", target="pb", app="x" * 32)
        with self.assertRaises(ops.OpError):
            self.call("project_add", name="bad", target="nope", app="App")
        # selection without an agent entry: saved on the host only
        self.assertEqual(self.call("project_select", name="s4")["selected"], "s4")
        self.assertEqual(config.selected_project(), "s4")
        self.call("project_remove", name="s4")
        self.assertIsNone(config.selected_project())
        with open(config.TARGETS_PATH) as handle:
            self.assertNotIn("secret", handle.read())

    def test_cwd_beats_selection(self):
        self.call("project_add", name="a", target="pb", app="A", repo=self.repo)
        self.call("project_add", name="b", target="pb", app="B")
        config.save_state(project="b")
        with mock.patch("os.getcwd", return_value=os.path.join(self.repo, "sub")):
            self.assertEqual(config.project()["id"], "a")
        with mock.patch("os.getcwd", return_value=self.dir.name):
            self.assertEqual(config.project()["id"], "b")
        self.assertEqual(config.project("b")["id"], "b")

    def test_strip_legacy(self):
        merged = config.target("pb")
        entry = {k: v for k, v in merged.items() if k not in ("id", "root")}
        entry["agent"] = {"port": 2121}
        self.assertEqual(config.strip_legacy("pb", entry), {"agent": {"port": 2121}})


class UpdateTest(unittest.TestCase):
    def test_hash_and_version(self):
        build = update.agent_source_hash()
        self.assertRegex(build, r"^[0-9a-f]{8}$")
        self.assertEqual(update.parse_version("MacDbgAgent 0.2.0 build 1a2b3c4d PPC OpenTransport"),
                         ("0.2.0", "1a2b3c4d"))
        self.assertEqual(update.parse_version("MacDbgAgent 0.1.0 PPC OpenTransport"), ("0.1.0", None))

    def test_installed_copy_skips_agent_update(self):
        # a non-editable install has no agent sources: no build attempt, a note instead
        self.assertTrue(update.checkout_present())
        with tempfile.TemporaryDirectory() as empty, mock.patch.object(update, "REPO", empty):
            self.assertFalse(update.checkout_present())
            from macdbg import ops_projects
            with mock.patch.object(update, "build_agent") as build:
                out = ops_projects.ensure_agent_current({"id": "m", "agent": {}})
            self.assertIn("no macdbg checkout", out["skipped"])
            build.assert_not_called()
            with self.assertRaises(ops.OpError):
                ops.OPS["framework_update"].func()

    def test_version_compare(self):
        self.assertTrue(update.is_newer("0.3.10", "0.3.8"))
        self.assertFalse(update.is_newer("0.3.8", "0.3.8"))
        self.assertFalse(update.is_newer("0.3.7", "0.3.8"))
        self.assertFalse(update.is_newer(None, "0.3.8"))
        self.assertEqual(update.checkout_agent_version().count("."), 2)

    def test_no_downgrade(self):
        # an agent newer than this checkout is left alone (unless forced)
        from macdbg import ops_projects
        with mock.patch.object(ops_projects, "_agent_version",
                               return_value="MacDbgAgent 9.9.9 build deadbeef PPC OpenTransport"), \
                mock.patch.object(ops_projects, "op_agent_deploy") as deploy:
            out = ops_projects.ensure_agent_current({"id": "m", "agent": {}})
        self.assertIn("not downgraded", out["skipped"])
        deploy.assert_not_called()

    def test_tools_registered(self):
        for name in ("projects", "project_add", "project_select", "project_run", "project_logs",
                     "project_status", "framework_version", "framework_update", "agent_update"):
            self.assertIn(name, ops.OPS)


if __name__ == "__main__":
    unittest.main()
