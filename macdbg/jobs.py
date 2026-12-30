"""Background jobs: long runs (LaunchAPPL sessions, waits for an app to quit,
ssh commands) that must outlive a single MCP call."""

from __future__ import annotations

import itertools
import threading
import time
import traceback

from . import access, config

_counter = itertools.count(1)
_jobs: dict[str, "Job"] = {}
_lock = threading.Lock()


class Job:
    def __init__(self, kind: str, target: str, func, args: tuple, kwargs: dict):
        self.id = f"job{next(_counter)}"
        self.kind, self.target = kind, target
        self.started = time.time()
        self.finished: float | None = None
        self.result = None
        self.error: str | None = None
        self.log: list[str] = []
        self.claims: list[tuple[dict, str]] = []  # the Macs, reserved while it runs
        self.fetched = False  # its result was asked for after the end
        self.said = 0  # lines ever logged (the log keeps the last 200)
        self.progress: dict | None = None  # x/y meter of a long copy (set_progress)
        self.thread = threading.Thread(target=self._run, args=(func, args, kwargs), daemon=True)

    def say(self, message: str):
        self.log.append(f"{time.strftime('%H:%M:%S')} {message}")
        self.said += 1
        del self.log[:-200]

    def set_progress(self, **fields):
        """Counters of a long run (files/bytes done and total, current file);
        shown by job_status and the TUI's status line."""
        self.progress = {**(self.progress or {}), **fields}

    def _run(self, func, args, kwargs):
        try:
            self.result = func(*args, progress=self.say, **kwargs)
        except Exception as error:  # reported through job_status
            self.error = f"{type(error).__name__}: {error}"
            self.say(traceback.format_exc(limit=3))
        finally:
            self.finished = time.time()
            for t, claim in self.claims:
                access.release(t, claim)
                access.publish(t)

    @property
    def state(self) -> str:
        if self.finished is None:
            return "running"
        return "failed" if self.error else "done"

    def as_dict(self) -> dict:
        end = self.finished or time.time()
        return {"id": self.id, "kind": self.kind, "target": self.target, "state": self.state,
                "seconds": round(end - self.started, 1), "result": self.result,
                "error": self.error, "progress": self.progress, "log": self.log[-20:]}


def start(kind: str, target: str, func, *args, **kwargs) -> Job:
    job = Job(kind, target, func, args, kwargs)
    known = config.all_targets()
    try:
        for name in target.split(","):  # project_matrix runs on several
            if name in known:
                job.claims.append((known[name], access.claim(known[name], note=f"{kind} is running", job=True)))
    except access.MacInUse:
        for t, claim in job.claims:
            access.release(t, claim)
        raise
    with _lock:
        _jobs[job.id] = job
    job.thread.start()
    return job


def get(job_id: str) -> Job:
    if job_id not in _jobs:
        raise KeyError(f"unknown job {job_id} (jobs live only as long as this macdbg process)")
    job = _jobs[job_id]
    job.fetched = job.fetched or job.finished is not None
    return job


def wait(job_id: str, timeout: float) -> Job:
    job = get(job_id)
    job.thread.join(timeout)
    return get(job_id)


def unfinished() -> bool:
    """A job runs, or ended lately and nobody has asked for its result yet."""
    return any(job.finished is None or not job.fetched and job.finished > time.time() - 1800
               for job in list(_jobs.values()))


def all_jobs() -> list[dict]:
    return [job.as_dict() for job in _jobs.values()]
