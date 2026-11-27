"""Run records (.macdbg/runs/*.json in the project) and git commits with
Tested-on trailers."""

from __future__ import annotations

import glob
import hashlib
import json
import os
import subprocess
import time


def project_dir() -> str:
    return os.environ.get("MACDBG_PROJECT") or os.getcwd()


def runs_dir() -> str:
    path = os.path.join(project_dir(), ".macdbg", "runs")
    os.makedirs(path, exist_ok=True)
    return path


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=project_dir(), capture_output=True, text=True,
                              timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def new_run(target: dict, kind: str, binary: str = "", **fields) -> dict:
    run_id = time.strftime("%Y%m%d-%H%M%S")
    record = {
        "id": run_id, "kind": kind, "target": target.get("id"),
        "os": target.get("os", ""), "cpu": target.get("cpu", ""),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "result": "running",
        "git_head": _git("rev-parse", "--short", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain")),
        "binary": binary, "binary_sha256": sha256(binary) if binary and os.path.isfile(binary) else "",
        "artifacts": [], "notes": "",
    }
    record.update(fields)
    save(record)
    return record


def path_of(run_id: str) -> str:
    return os.path.join(runs_dir(), f"{run_id}.json")


def save(record: dict):
    with open(path_of(record["id"]), "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)


def load(run_id: str | None = None) -> dict:
    if run_id:
        with open(path_of(run_id), encoding="utf-8") as handle:
            return json.load(handle)
    runs = list_runs(1)
    if not runs:
        raise FileNotFoundError("no runs recorded in this project")
    return runs[0]


def list_runs(limit: int = 20) -> list[dict]:
    files = sorted(glob.glob(os.path.join(runs_dir(), "*.json")), reverse=True)[:limit]
    out = []
    for name in files:
        with open(name, encoding="utf-8") as handle:
            out.append(json.load(handle))
    return out


def update(run_id: str, **fields) -> dict:
    record = load(run_id)
    record.update({k: v for k, v in fields.items() if v is not None})
    save(record)
    return record


def trailer(record: dict) -> str:
    system = ", ".join(x for x in (f"Mac OS {record['os']}" if record.get("os") else "",
                                   record.get("cpu", "")) if x)
    return (f"Tested-on: {record['target']} ({system}): {record['result']}, "
            f"run {record['id']}")


def commit(message: str, run_ids: list[str] | None = None, add_all: bool = False,
           paths: list[str] | None = None) -> str:
    records = [load(r) for r in run_ids] if run_ids else [load()]
    trailers = "\n".join(trailer(r) for r in records)
    if add_all:
        _git("add", "-A")
    elif paths:
        _git("add", "--", *paths)
    full = f"{message.rstrip()}\n\n{trailers}\n"
    proc = subprocess.run(["git", "commit", "-F", "-"], input=full, cwd=project_dir(),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc.stdout.strip()
