"""indexing op against a fake agent connection."""

import contextlib
import ftplib
import unittest
from unittest import mock

from macdbg import ops


class IndexingTest(unittest.TestCase):
    def run_op(self, replies, **kwargs):
        sent = []

        class Agent:
            def site(self, command):
                sent.append(command)
                reply = replies.pop(0) if len(replies) > 1 else replies[0]
                if isinstance(reply, Exception):
                    raise reply
                return reply

        @contextlib.contextmanager
        def agent(t):
            yield Agent()

        with mock.patch.object(ops, "agent", agent), mock.patch.object(ops, "_target", lambda t: {}), \
                mock.patch.object(ops.time, "sleep", lambda s: None):
            return ops.op_indexing(**kwargs), sent

    def test_status_asks_once(self):
        state, sent = self.run_op(["indexing=off scheduler=stopped indexer=running"])
        self.assertEqual(state, {"indexing": "off", "scheduler": "stopped", "indexer": "running"})
        self.assertEqual(sent, ["INDEXING"])

    def test_stop_waits_until_it_has_ended(self):
        state, sent = self.run_op(["indexing=on scheduler=running indexer=stopping"] * 2
                                  + ["indexing=on scheduler=running indexer=none"], action="stop")
        self.assertEqual((state["indexer"], "hint" in state), ("none", False))
        self.assertEqual(sent, ["INDEXING STOP", "INDEXING", "INDEXING"])

    def test_off_waits_for_the_scheduler_too(self):
        state, sent = self.run_op(["indexing=off scheduler=running indexer=none",
                                   "indexing=off scheduler=stopped indexer=none"], action="off")
        self.assertEqual((state["scheduler"], len(sent)), ("stopped", 2))

    def test_not_ended_is_said(self):
        state, _ = self.run_op(["indexing=off scheduler=stopped indexer=running"], action="off", timeout=0)
        self.assertIn("hint", state)

    def test_old_agent(self):
        with self.assertRaises(ops.OpError):
            self.run_op([ftplib.error_perm("500 unknown SITE command")])


if __name__ == "__main__":
    unittest.main()
