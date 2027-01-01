"""The MCP server restarts itself on new committed code (a copy of the
package in a repo of its own; no Mac)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from macdbg import jobs

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SelfUpdateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        shutil.copytree(os.path.join(REPO, "macdbg"), os.path.join(self.dir, "macdbg"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.change("mcp_server.py", "LOOK_FOR_CODE = 30.0", "LOOK_FOR_CODE = 0.5")
        self.git("init", "-q")
        self.commit("first")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                        "commit.gpgsign=false", *args], cwd=self.dir, check=True, capture_output=True)

    def commit(self, subject):
        self.git("add", "macdbg/*.py")
        self.git("commit", "-q", "-m", subject)

    def change(self, name, old, new):
        path = os.path.join(self.dir, "macdbg", name)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn(old, text)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text.replace(old, new))

    def test_restart_on_a_commit_and_the_session_is_told(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MACDBG")}
        env.update(HOME=self.dir, XDG_CONFIG_HOME=self.dir, PYTHONPATH=self.dir, MACDBG_SESSION="a",
                   PYTHONDONTWRITEBYTECODE="1")
        server = subprocess.Popen([sys.executable, "-m", "macdbg", "mcp"], cwd=self.dir, env=env, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        self.addCleanup(server.stdin.close)
        lines = []
        threading.Thread(target=lambda: lines.extend(iter(server.stdout.readline, "")), daemon=True).start()

        def until(text, seconds=15):
            end = time.time() + seconds
            while time.time() < end:
                if any(text in line for line in lines):
                    return True
                time.sleep(0.05)
            return False

        def call(number):
            server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": {
                "name": "job_list", "arguments": {}}}) + "\n")
            server.stdin.flush()
            self.assertTrue(until(f'"id": {number}'))
            return next(line for line in lines if f'"id": {number}' in line)
        self.assertNotIn("NOTE", call(1))
        self.change("mcp_server.py", "macdbg drives real", "macdbg NEWLY drives real")
        self.assertFalse(until("list_changed", 3))  # not committed: no restart
        self.commit("a new rule")
        self.assertTrue(until("list_changed"))
        told = call(2)
        self.assertIn("a new rule", told)
        self.assertIn("NEWLY", told)
        self.assertNotIn("NOTE", call(3))

    def test_result_of_a_job_is_not_lost(self):
        alone = mock.patch.object(jobs, "_jobs", {})  # without the jobs other tests left behind
        alone.start()
        self.addCleanup(alone.stop)
        job = jobs.Job("demo", "x", lambda progress: 1, (), {})
        jobs._jobs[job.id] = job
        self.assertTrue(jobs.unfinished())
        job.thread.start()
        job.thread.join()
        jobs.all_jobs()
        self.assertTrue(jobs.unfinished())  # nobody has its result yet
        jobs.wait(job.id, 1)
        self.assertFalse(jobs.unfinished())


if __name__ == "__main__":
    unittest.main()
