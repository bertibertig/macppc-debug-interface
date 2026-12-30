"""The user's tick and the claims of sessions (no Mac needed)."""

import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from macdbg import access, cli, config, ftpd, jobs, ops
from macdbg.mcp_server import Server


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        os.makedirs(os.path.join(d, "share"))
        self.server, _ = ftpd.make_server(os.path.join(d, "share"), "127.0.0.1", 0)
        port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.patches = [mock.patch.object(config, "TARGETS_PATH", os.path.join(d, "targets.json")),
                        mock.patch.object(config, "LEGACY_PATH", os.path.join(d, "none.json")),
                        mock.patch.object(config, "STATE_PATH", os.path.join(d, "state.json")),
                        mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": d})]
        for patch in self.patches:
            patch.start()
        config.save_raw({"targets": {
            "mac": {"host": "127.0.0.1", "agent": {"port": port}},
            "mac-osx": {"host": "10.9.9.9", "machine": "twin", "ssh": {"user": "x"}},
            "mac-os9": {"host": "10.9.9.8", "machine": "twin", "power": {"type": "command", "on": "true"}}},
            "projects": {"s4": {"target": "mac", "repo": d}}})
        self.mac = config.target("mac")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for patch in self.patches:
            patch.stop()
        self.dir.cleanup()

    def session(self, name):
        return mock.patch.dict(os.environ, {"MACDBG_SESSION": name})

    def user(self):
        return mock.patch.object(access, "ACT_AS_USER", True)

    def call(self, name, **kwargs):
        return ops.OPS[name].func(**kwargs)

    def tick(self, on=True, target="mac"):
        with self.user():
            access.set_user(config.target(target), on)

    def test_free_without_state(self):
        with self.session("a"):
            self.call("ls", target="mac")
            self.assertTrue(self.call("mac_access")["mac"]["free"])

    def test_tick_keeps_sessions_off_but_not_the_user(self):
        self.tick()
        with self.session("a"):
            for op in ("ls", "status", "ps"):
                with self.assertRaises(access.MacInUse):
                    self.call(op, target="mac")
            with self.assertRaises(access.MacInUse):
                self.call("mac_claim", target="mac")
        with self.user():
            self.call("ls", target="mac")
        self.tick(False)
        with self.session("a"):
            self.call("ls", target="mac")

    def test_tick_beats_an_older_claim(self):
        with self.session("a"):
            self.call("mac_claim", target="mac")
            self.tick()
            with self.assertRaises(access.MacInUse):
                self.call("ls", target="mac")
            self.tick(False)
            self.call("ls", target="mac")  # the claim is still there
        with self.session("b"), self.assertRaises(access.MacInUse):
            self.call("ls", target="mac")

    def test_session_cannot_touch_the_tick(self):
        self.tick()
        with self.session("a"):
            with self.assertRaises(access.MacInUse):
                access.set_user(self.mac, False)
            self.assertEqual(cli.main(["in_use", "off", "--target", "mac"]), 2)
            self.assertEqual(cli.main(["in_use", "free", "--target", "mac"]), 2)
        self.assertTrue(access.user_has(self.mac))
        self.assertNotIn("in_use", ops.OPS)

    def test_tick_stops_a_running_transfer(self):
        with self.session("a"), ops.agent(self.mac) as a:
            blocks = []

            def block(n):
                blocks.append(n)
                self.tick()
            with self.assertRaises(access.MacInUse):
                a.put(b"x" * 32768 * 20, "/big", callback=block)
            self.assertLess(len(blocks), 3)
            with self.assertRaises(access.MacInUse):
                a.list("/")

    def test_claims_of_sessions_and_ports(self):
        with self.session("a"):
            self.call("mac_claim", target="mac", note="perf run")
        with self.session("b"):
            with self.assertRaisesRegex(access.MacInUse, "perf run"):
                self.call("ls", target="mac")
            self.assertEqual(self.call("mac_release", target="mac")["released"], 0)
        with self.session("a"):
            self.call("mac_claim", target="mac", scope="project")  # renews: still one claim
            self.assertEqual(len(self.call("mac_access", target="mac")["mac"]["claims"]), 1)
        with self.session("b"):
            self.call("ls", target="mac")  # same port
            with mock.patch.dict(os.environ, {"MACDBG_PROJECT_NAME": "ra2"}), \
                    self.assertRaises(access.MacInUse):
                self.call("ls", target="mac")
        with self.user():
            self.assertEqual(access.release(self.mac, everyone=True), 1)

    def test_claim_runs_out_and_can_be_waited_for(self):
        with self.session("a"):
            self.call("mac_claim", target="mac", minutes=0.01)
        with self.session("b"):
            with self.assertRaises(access.MacInUse):
                self.call("mac_claim", target="mac")
            self.call("mac_claim", target="mac", wait=5)

    def test_job_reserves_while_it_runs(self):
        go = threading.Event()
        with self.session("a"):
            job = jobs.start("demo", "mac", lambda progress: go.wait(5))
            with self.session("b"), self.assertRaisesRegex(access.MacInUse, "demo is running"):
                self.call("ls", target="mac")
            go.set()
            job.thread.join(5)
        with self.session("b"):
            self.call("ls", target="mac")

    def test_job_of_a_dead_process_does_not_count(self):
        dead = {"session": "a", "project": "", "id": "1", "scope": "session", "pid": 2 ** 22 + 1}
        with open(access._path(), "w") as handle:
            json.dump({"127.0.0.1": {"claims": [dead]}}, handle)
        with self.session("b"):
            self.call("ls", target="mac")

    def test_all_systems_of_one_mac(self):
        self.tick(target="mac-osx")
        with self.session("a"):
            with self.assertRaises(access.MacInUse):
                ops.ssh(config.target("mac-osx")).run("true")
            with self.assertRaises(access.MacInUse):
                self.call("power", target="mac-os9", action="on", confirm="YES")
            self.call("ls", target="mac")  # another Mac

    def test_broken_state_lets_nobody_on(self):
        with open(access._path(), "w") as handle:
            handle.write("{")
        with self.session("a"), self.assertRaises(ValueError):
            self.call("ls", target="mac")

    def test_mcp_answer_is_plain(self):
        self.tick()
        with self.session("a"):
            out = Server(open(os.devnull, "w")).call_tool("ls", {"target": "mac"})
        self.assertTrue(out["isError"])
        self.assertIn("in use by the user", out["content"][0]["text"])
        self.assertNotIn("Traceback", out["content"][0]["text"])

    def test_many_at_once(self):
        def one(n):
            access.claim(self.mac, 5, str(n), job=True)
        with self.session("a"):
            threads = [threading.Thread(target=one, args=(n,)) for n in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(len(access.view(self.mac)["claims"]), 12)


if __name__ == "__main__":
    unittest.main()
