"""Run records (.macdbg/runs/*.json in the project) and git commits with
Tested-on trailers."""

from __future__ import annotations

import glob
import hashlib
import json
import os
import subprocess
import time


def project_dir(base: str | None = None) -> str:
    """Where run records live: `base` (a registered project's repo), else
    $MACDBG_PROJECT, else the current directory."""
    return base or os.environ.get("MACDBG_PROJECT") or os.getcwd()


def runs_dir(base: str | None = None) -> str:
    path = os.path.join(project_dir(base), ".macdbg", "runs")
    os.makedirs(path, exist_ok=True)
    return path


def _git(*args: str, base: str | None = None) -> str:
    try:
        return subprocess.run(["git", *args], cwd=project_dir(base), capture_output=True, text=True,
                              timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def new_run(target: dict, kind: str, binary: str = "", base: str | None = None,
            **fields) -> dict:
    run_id = time.strftime("%Y%m%d-%H%M%S")
    while os.path.exists(path_of(run_id, base)):
        run_id = run_id[:15] + f"-{int(run_id[16:] or 1) + 1}"
    record = {
        "id": run_id, "kind": kind, "target": target.get("id"),
        "os": target.get("os", ""), "cpu": target.get("cpu", ""),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "result": "running",
        "git_head": _git("rev-parse", "--short", "HEAD", base=base),
        "git_dirty": bool(_git("status", "--porcelain", base=base)),
        "binary": binary, "binary_sha256": sha256(binary) if binary and os.path.isfile(binary) else "",
        "artifacts": [], "notes": "",
    }
    if base:
        record["project_dir"] = base
    record.update(fields)
    save(record)
    return record


def path_of(run_id: str, base: str | None = None) -> str:
    return os.path.join(runs_dir(base), f"{run_id}.json")


def artifact_dir(run_id: str, base: str | None = None) -> str:
    path = os.path.join(runs_dir(base), run_id)
    os.makedirs(path, exist_ok=True)
    return path


def save(record: dict):
    with open(path_of(record["id"], record.get("project_dir")), "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)


def load(run_id: str | None = None, base: str | None = None) -> dict:
    if run_id:
        with open(path_of(run_id, base), encoding="utf-8") as handle:
            return json.load(handle)
    runs = list_runs(1, base)
    if not runs:
        raise FileNotFoundError("no runs recorded in this project")
    return runs[0]


def list_runs(limit: int = 20, base: str | None = None) -> list[dict]:
    files = sorted(glob.glob(os.path.join(runs_dir(base), "*.json")), reverse=True)[:limit]
    out = []
    for name in files:
        with open(name, encoding="utf-8") as handle:
            out.append(json.load(handle))
    return out


def update(run_id: str, base: str | None = None, **fields) -> dict:
    record = load(run_id, base)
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
