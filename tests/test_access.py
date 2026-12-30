"""The user's tick and the claims of sessions (no Mac needed)."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from macdbg import access, cli, config, ftpd, jobs, ops, ops_projects, update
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

    def later(self, seconds):
        now = access.time.time
        return mock.patch.object(access.time, "time", lambda: now() + seconds)

    def raw(self):
        return access._load().get("127.0.0.1", {})

    def test_unused_claim_ends_and_its_session_is_told_once(self):
        with self.session("a"):
            self.call("mac_claim", target="mac", minutes=60)
        with self.later(300), self.session("a"):
            self.call("ls", target="mac")  # used: counts from here
        with self.later(800), self.session("b"), self.assertRaises(access.MacInUse):
            self.call("ls", target="mac")
        with self.later(950):
            with self.session("b"):
                self.call("mac_claim", target="mac")
            with self.session("a"):
                self.assertIn("not used", access.notes()[0])
                self.assertEqual(access.notes(), [])

    def test_running_job_counts_as_use(self):
        with self.session("a"):
            self.call("mac_claim", target="mac", minutes=60)
            job = access.claim(self.mac, note="job", job=True)
        with self.later(900):
            with self.session("a"):
                access.release(self.mac, job)
            with self.session("b"), self.assertRaises(access.MacInUse):
                self.call("ls", target="mac")

    def test_claims_are_short(self):
        with self.session("a"):
            self.call("mac_claim", target="mac", minutes=240)
        self.assertLess(self.raw()["claims"][0]["until"], access.time.time() + 3601)

    def queue_up(self, name, **kwargs):
        with self.session(name), self.assertRaises(access.MacInUse):
            self.call("mac_claim", target="mac", wait=0.01, **kwargs)

    def test_queue_is_served_in_order(self):
        with self.session("a"):
            self.call("mac_claim", target="mac", minutes=10)
        self.queue_up("b", note="perf")
        self.queue_up("c")
        with self.session("a"):
            self.assertIn("perf", access.notes()[0])
            until = self.raw()["claims"][0]["until"]
            self.call("mac_claim", target="mac", minutes=60)  # not extended: others wait
            self.assertAlmostEqual(self.raw()["claims"][0]["until"], until, delta=1)
            self.call("mac_release", target="mac")
            for op in ("mac_claim", "ls"):  # no pushing in
                with self.assertRaisesRegex(access.MacInUse, "waited for it first"):
                    self.call(op, target="mac")
        with self.session("c"), self.assertRaises(access.MacInUse):
            self.call("mac_claim", target="mac")
        with self.session("b"):
            self.call("mac_claim", target="mac")
        self.assertEqual([w["session"] for w in self.raw()["queue"]], ["c"])

    def test_absent_waiter_does_not_block_the_free_mac(self):
        with self.session("a"):
            self.call("mac_claim", target="mac")
        self.queue_up("b")
        with self.session("a"):
            self.call("mac_release", target="mac")
        with self.session("c"):
            with self.assertRaises(access.MacInUse):
                self.call("ls", target="mac")  # b's turn starts
            with self.later(access.TURN + 1):
                self.call("ls", target="mac")

    def test_waiting_session_gets_the_mac_on_release(self):
        with self.session("a"):
            self.call("mac_claim", target="mac")
            self.assertEqual(self.call("mac_release", target="mac")["released"], 1)
            self.call("mac_claim", target="mac")
        env = {**os.environ, "MACDBG_SESSION": "b"}
        code = ("import sys; from macdbg import access, config; config.TARGETS_PATH = sys.argv[1]; "
                "access.claim(config.target('mac'), 5, 'b', wait=20)")
        waiter = subprocess.Popen([sys.executable, "-c", code, config.TARGETS_PATH], env=env)
        try:
            end = access.time.time() + 10
            while not self.raw().get("queue") and access.time.time() < end:
                access.time.sleep(0.05)
            with self.session("a"):
                self.call("mac_release", target="mac")
            self.assertEqual(waiter.wait(10), 0)
        finally:
            waiter.kill()
            waiter.wait()
        self.assertEqual([c["session"] for c in self.raw()["claims"]], ["b"])

    def test_no_waiting_while_holding_another_mac(self):
        with self.session("a"):
            self.call("mac_claim", target="mac")
        with self.session("b"):
            access.claim(config.target("mac-osx"), 5)
            with self.assertRaisesRegex(access.MacInUse, "You hold twin"):
                self.call("mac_claim", target="mac", wait=30)
            self.assertFalse(self.raw().get("queue"))
            self.call("mac_release", target="mac-osx")
        self.queue_up("b")

    def test_leaving_the_queue(self):
        with self.session("a"):
            self.call("mac_claim", target="mac")
        self.queue_up("b")
        with self.session("b"):
            self.call("mac_release", target="mac")
        self.assertFalse(self.raw().get("queue"))

    def test_mcp_tells_the_holder_who_waits(self):
        with self.session("a"):
            self.call("mac_claim", target="mac")
        self.queue_up("b", note="perf run")
        with self.session("a"):
            out = Server(open(os.devnull, "w")).answer("mac_access", {})
        self.assertIn("perf run", out["content"][-1]["text"])
        self.assertIn("mac_release", out["content"][-1]["text"])

    def contact(self, reply, **patches):
        """The first op of a session on an agent that answers so."""
        ops._CONTACTED.clear()
        self.addCleanup(ops._CONTACTED.clear)
        self.addCleanup(update.NEWS.clear)
        result = {"updated": True, "from": "0ld", "to": "new"}
        with self.session("a"), mock.patch.object(ops.MacFTP, "site", return_value=reply), \
                mock.patch.object(ops_projects, "_auto_update", return_value=result) as up:
            self.call("ls", target="mac")
            self.call("ls", target="mac")
        return up.call_count

    def test_first_access_updates_an_old_agent_once(self):
        self.assertEqual(self.contact("MacDbgAgent 0.3.9 build 0ld PPC"), 1)
        self.assertIn("0ld -> new", update.NEWS[0])

    def test_current_agent_is_left_alone(self):
        self.assertEqual(self.contact(f"MacDbgAgent 0.4.0 build {update.agent_source_hash()} PPC"), 0)

    def test_no_agent_update_under_a_job(self):
        with self.session("a"):
            job = access.claim(self.mac, note="job", job=True)
        self.assertEqual(self.contact("MacDbgAgent 0.3.9 build 0ld PPC"), 0)
        with self.session("a"):
            access.release(self.mac, job)
        self.assertEqual(self.contact("MacDbgAgent 0.3.9 build 0ld PPC"), 1)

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
