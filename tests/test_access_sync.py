"""Tick and claims in step with the agent's panel (a stand-in agent, no Mac)."""

import os
import socketserver
import tempfile
import threading
import time
import unittest
from unittest import mock

from macdbg import access, config, ops


class FakeAgent(socketserver.ThreadingTCPServer):
    """SITE ACCESS as in agent/src/access.c, and SITE PS as a real command."""
    allow_reuse_address = daemon_threads = True
    version = "0.4.0"

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.id, self.user, self.rev, self.claims, self.new, self.cancelled = "a1", 0, "-", [], [], []
        self.commands = []
        self.stop = 0  # connections older than this were stopped by Cancel
        self.count = 0

    def cancel(self):
        self.cancelled = [c[1] for c in self.claims]
        self.claims, self.rev, self.stop = [], "-", self.count

    def take(self):
        self.claims, self.rev = self.new, self.new_rev
        self.cancelled = [i for i in self.cancelled if i in [c[1] for c in self.claims]]


class Handler(socketserver.StreamRequestHandler):
    def say(self, text):
        self.wfile.write((text + "\r\n").encode("mac_roman"))

    def handle(self):
        a, is_user = self.server, False
        a.count += 1
        number = a.count
        self.say(f"220 MacDbgAgent {a.version} ready")
        for raw in self.rfile:
            line = raw.decode("mac_roman").rstrip("\r\n")
            verb, _, rest = line.partition(" ")
            if verb == "USER":
                self.say("230 Logged in")
            elif verb == "QUIT":
                return self.say("221 Bye")
            elif rest == "ACCESS USER":
                is_user = True
                self.say("200 OK")
            elif rest == "ACCESS":
                self.say("\r\n".join(["200-ACCESS", f" id={a.id}", f" user={a.user}", f" rev={a.rev}",
                                      *(f" cancelled={c}" for c in a.cancelled), "200 End"]))
            elif rest.startswith("ACCESS TICK"):
                old, new = map(int, rest.split()[2:])
                if old == a.user:
                    a.user = new
                self.say("200 OK" if a.user == new else "550 changed")
            elif rest.startswith("ACCESS LIST"):
                a.new_rev, count = rest.split()[2:]
                a.new = []
                if count == "0":
                    a.take()
                self.say("200 OK")
            elif rest.startswith("ACCESS CLAIM "):
                fields = rest[13:].split("\t")
                a.new.append(fields)
                if fields[0] == "1":
                    a.take()
                self.say("200 OK")
            elif a.user and not is_user:
                self.say("450 MACDBG-IN-USE the user has ticked this Mac")
            elif number <= a.stop and not is_user:
                self.say("450 MACDBG-CANCELLED the user cancelled")
            else:
                a.commands.append(line)
                self.say("200-PS\r\n 0.1 APPL demo\r\n200 End")


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        self.agent = FakeAgent()
        threading.Thread(target=self.agent.serve_forever, daemon=True).start()
        self.patches = [mock.patch.object(config, "TARGETS_PATH", os.path.join(d, "targets.json")),
                        mock.patch.object(config, "LEGACY_PATH", os.path.join(d, "none.json")),
                        mock.patch.object(config, "STATE_PATH", os.path.join(d, "state.json")),
                        mock.patch.object(access, "_asked", {}),
                        mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": d})]
        for patch in self.patches:
            patch.start()
        config.save_raw({"auto_update": False, "targets": {
            "mac": {"host": "127.0.0.1", "agent": {"port": self.agent.server_address[1]}}},
            "projects": {"s4": {"target": "mac", "repo": d}}})
        self.mac = config.target("mac")
        self.key = access.mac_key(self.mac)

    def tearDown(self):
        self.agent.shutdown()
        self.agent.server_close()
        for patch in self.patches:
            patch.stop()
        self.dir.cleanup()

    def session(self, name):
        return mock.patch.dict(os.environ, {"MACDBG_SESSION": name})

    def user(self):
        return mock.patch.object(access, "ACT_AS_USER", True)

    def ps(self, name="a"):
        access._asked.clear()
        with self.session(name):
            return ops.OPS["ps"].func(target="mac")

    def claim(self, name="a", **kwargs):
        with self.session(name):
            ops.OPS["mac_claim"].func(target="mac", **kwargs)

    def tick_here(self, on):
        with self.user():
            access.set_user(self.mac, on)

    def test_tick_at_the_mac_and_back(self):
        self.ps()
        self.agent.user = 1
        with self.assertRaises(access.MacInUse):
            self.ps()
        self.assertTrue(access.user_has(self.mac))
        self.agent.user = 0  # cleared at the Mac, no TUI running
        self.ps()
        self.assertFalse(access.user_has(self.mac))

    def test_mac_access_sees_a_tick_cleared_at_the_mac(self):
        self.agent.user = 1
        access.exchange(self.key)
        with self.session("a"):
            view = ops.OPS["mac_access"].func()["mac"]
            self.assertFalse(view["free"])
            self.assertNotIn("min ago", view["why"])
            self.agent.user = 0  # cleared at the Mac, no TUI running
            access._asked.clear()
            view = ops.OPS["mac_access"].func()["mac"]
        self.assertTrue(view["free"])
        self.assertIsNone(view["user"])

    def test_mac_access_tells_the_age_of_a_tick_it_cannot_check(self):
        self.agent.user = 1
        access.exchange(self.key)
        self.agent.shutdown()
        self.agent.server_close()
        with access._edit() as state:
            state[self.key]["user"].update(since=time.time() - 7200, seen=time.time() - 3600)
        with self.session("a"):
            view = ops.OPS["mac_access"].func()["mac"]
        self.assertFalse(view["free"])  # stays off limits
        self.assertIn("as of 60 min ago", view["why"])

    def test_mac_access_leaves_an_unticked_mac_alone(self):
        self.claim("b")
        before = self.agent.count
        with self.session("a"):
            self.assertFalse(ops.OPS["mac_access"].func()["mac"]["free"])
        self.assertEqual(self.agent.count, before)

    def test_tick_here_reaches_the_mac_and_back(self):
        self.ps()
        self.tick_here(True)
        access.publish(self.mac)
        self.assertEqual(self.agent.user, 1)
        self.tick_here(False)
        access.publish(self.mac)
        self.assertEqual(self.agent.user, 0)
        self.assertFalse(access.user_has(self.mac))

    def test_tick_made_while_the_mac_was_away(self):
        self.tick_here(True)
        self.assertEqual(access.exchange(self.key), "ok")  # first meeting
        self.assertEqual(self.agent.user, 1)
        self.agent.id = "b2"  # its other system, never met
        self.agent.user = 0
        access.exchange(self.key)
        self.assertEqual(self.agent.user, 1)

    def test_the_user_gets_on_a_ticked_mac(self):
        self.agent.user = 1
        with self.user():
            ops.OPS["ps"].func(target="mac")
        self.assertEqual([c for c in self.agent.commands if c != "SITE VERSION"], ["SITE PS"])

    def test_tick_stops_an_open_connection(self):
        with self.session("a"), ops.agent(self.mac) as a:
            a.site("PS")
            self.agent.user = 1
            with self.assertRaisesRegex(access.MacInUse, "ticked"):
                a.site("PS")

    def test_claims_are_shown_at_the_mac(self):
        self.claim(note="perf\trun", minutes=30)
        last, _, left, _, who, note = self.agent.claims[0]
        self.assertEqual((last, who, note), ("1", "s4 (session a)", "perf run"))
        self.assertTrue(1790 <= int(left) <= 1800)
        rev = self.agent.rev
        self.ps()
        self.assertEqual(self.agent.rev, rev)
        with self.session("a"):
            ops.OPS["mac_release"].func(target="mac")
        self.assertEqual((self.agent.claims, self.agent.rev), ([], "empty"))

    def test_cancel_at_the_mac_stops_the_session_only(self):
        self.claim()
        with self.session("a"), ops.agent(self.mac) as a:
            self.agent.cancel()
            with self.assertRaisesRegex(access.MacInUse, "cancelled"):
                a.site("PS")
        with self.assertRaisesRegex(access.MacInUse, "took"):
            self.ps("a")
        self.assertEqual(self.agent.cancelled, [])  # settled
        self.ps("b")
        self.claim("a")  # after asking the user
        self.ps("a")

    def test_cancel_lets_a_waiting_session_on(self):
        self.claim("a")
        self.agent.cancel()
        self.ps("b")

    def test_cancel_here_is_the_same(self):
        self.claim("a")
        with self.user():
            access.release(self.mac, everyone=True)
        access.publish(self.mac)
        self.assertEqual(self.agent.claims, [])
        with self.assertRaises(access.MacInUse):
            self.ps("a")
        self.ps("b")

    def test_more_claims_than_fit(self):
        with self.session("a"):
            for n in range(9):
                access.claim(self.mac, 5, str(n), job=True)
        access.publish(self.mac)
        self.assertEqual(len(self.agent.claims), access.SHOWN)

    def test_old_agent_is_left_alone(self):
        self.agent.version = "0.3.9"
        self.tick_here(True)
        self.assertEqual(access.exchange(self.key), "old")
        self.tick_here(False)
        self.ps()
        self.assertEqual(self.agent.user, 0)

    def test_waiting_for_a_mac_hardly_disturbs_it(self):
        self.claim("a")
        before = self.agent.count
        for _ in range(5):
            with self.session("b"), self.assertRaises(access.MacInUse):
                ops.OPS["ps"].func(target="mac")
        self.assertEqual(self.agent.count, before + 1)

    def test_mac_away(self):
        self.agent.shutdown()
        self.agent.server_close()
        self.claim()
        self.assertEqual(access.exchange(self.key), "away")


if __name__ == "__main__":
    unittest.main()
