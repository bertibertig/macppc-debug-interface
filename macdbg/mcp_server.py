"""Minimal MCP server (JSON-RPC 2.0 over stdio, newline delimited), no
dependencies. Every op in ops.OPS becomes a tool."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback

from . import __version__, access, ftpd, jobs, update
from .ops import OPS, Image, OpError, REQUIRED  # first: it registers the other ops_*
from . import ops_projects, ops_test  # noqa: E402

LOOK_FOR_CODE = 30.0  # seconds between two looks for new host code
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "macdbg drives real PowerPC Macs (Mac OS 8.6-9.2.2 via MacDbgAgent/LaunchAPPL/FTP, "
    "OS X 10.0-10.4 via ssh). Start with `targets` and `status`. Long runs "
    "(launchappl_run, wait_exit, shell background) return a job id: poll with job_wait. "
    "Remote paths are POSIX style; '/' on the agent lists volumes; target 'root' is "
    "prepended. Record results with run_mark and commit with `commit`. Ports are registered "
    "as projects: `projects`, `project_select`, `project_run` (upload + launch in the "
    "project's Mac folder, logs collected), `project_status`. The agent is updated "
    "automatically when it differs from this checkout; `framework_update` pulls, tests, "
    "rebuilds and rolls out bug fixes of macdbg itself. A Mac can be in use: `mac_access` shows the "
    "user's tick (stop using that Mac until the user clears it, never work around it) and the "
    "claims of other sessions; reserve a Mac for a series of tests with `mac_claim`, right "
    "before you test. Never hoard it: call `mac_release` the moment you are done, and also before you build, "
    "wait for anything, are blocked, ask the user or end your turn; claim it again later. If a tool result "
    "says that others wait, finish the current test and release. If you wait yourself, hold no other Mac, "
    "wait in the queue (`mac_claim` with wait, or `macdbg mac_claim --wait` as a background command) and do "
    "work that needs no Mac meanwhile.")

_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array"}


def tool_schema(spec) -> dict:
    props, required = {}, []
    for name, param in spec.params.items():
        prop = {"type": _JSON_TYPES[param.type]}
        if param.type is list:
            prop["items"] = {"type": "string"}
        if param.help:
            prop["description"] = param.help
        if param.choices:
            prop["enum"] = param.choices
        if param.required:
            required.append(name)
        elif param.default is not None:
            prop["default"] = param.default
        props[name] = prop
    schema = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return {"name": spec.name, "description": f"[{spec.group}] {spec.help}", "inputSchema": schema}


class Server:
    def __init__(self, out=sys.stdout):
        self.out = out
        self.lock = threading.Lock()
        self.active = 0

    def send(self, message: dict):
        with self.lock:
            self.out.write(json.dumps(message, default=str) + "\n")
            self.out.flush()

    def call_tool(self, name: str, arguments: dict) -> dict:
        spec = OPS.get(name)
        if spec is None:
            return {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True}
        unknown = set(arguments) - set(spec.params)
        if unknown:
            return {"content": [{"type": "text", "text": f"unknown arguments: {sorted(unknown)}"}],
                    "isError": True}
        missing = [n for n, p in spec.params.items() if p.default is REQUIRED and n not in arguments]
        if missing:
            return {"content": [{"type": "text", "text": f"missing arguments: {missing}"}],
                    "isError": True}
        with self.lock:
            self.active += 1
        try:
            result = spec.func(**arguments)
        except (OpError, access.MacInUse) as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
        except Exception as error:
            return {"content": [{"type": "text", "text": f"{type(error).__name__}: {error}\n"
                                 + traceback.format_exc(limit=4)}], "isError": True}
        finally:
            with self.lock:
                self.active -= 1
        content = []
        if isinstance(result, Image):
            png = result.pop("png_base64")
            content.append({"type": "image", "data": png, "mimeType": "image/png"})
        text = result if isinstance(result, str) else json.dumps(result, indent=1, default=str,
                                                                  ensure_ascii=False)
        content.insert(0, {"type": "text", "text": text})
        return {"content": content}

    def answer(self, name: str, arguments: dict) -> dict:
        """The tool's result, and what the session has to know about its Macs."""
        result = self.call_tool(name, arguments)
        try:
            notes = access.notes()
        except (OSError, ValueError):
            notes = []  # a broken access.json is reported by whatever uses a Mac
        while update.NEWS:
            notes.append(update.NEWS.pop(0))
        result["content"] += [{"type": "text", "text": f"NOTE {note}"} for note in notes]
        return result

    def handle(self, message: dict):
        method, msg_id = message.get("method"), message.get("id")
        params = message.get("params") or {}
        if msg_id is None:
            return  # notifications
        try:
            if method == "initialize":
                version = params.get("protocolVersion")
                result = {"protocolVersion": version if version in PROTOCOL_VERSIONS
                          else PROTOCOL_VERSIONS[0],
                          "capabilities": {"tools": {"listChanged": True}},
                          "serverInfo": {"name": "macdbg", "version": __version__},
                          "instructions": INSTRUCTIONS}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [tool_schema(s) for s in OPS.values()]}
            elif method == "tools/call":
                result = self.answer(params.get("name", ""), params.get("arguments") or {})
            elif method in ("resources/list", "prompts/list"):
                result = {method.split("/")[0]: []}
            else:
                self.send({"jsonrpc": "2.0", "id": msg_id,
                           "error": {"code": -32601, "message": f"method not found: {method}"}})
                return
            self.send({"jsonrpc": "2.0", "id": msg_id, "result": result})
        except Exception as error:
            self.send({"jsonrpc": "2.0", "id": msg_id,
                       "error": {"code": -32603, "message": str(error)}})

    def restart_when_idle(self):
        """After framework_update, or when the checkout has new committed host
        code: re-exec on it once nothing is lost by it (stdin/stdout stay
        connected)."""
        look = time.time() + LOOK_FOR_CODE
        while True:
            time.sleep(1)
            if not update.RESTART_PENDING and time.time() >= look:
                look = time.time() + LOOK_FOR_CODE
                try:
                    update.RESTART_PENDING = ops_projects.host_update_enabled() and update.new_host_code()
                except Exception:  # a broken targets.json: reported by the tools
                    pass
            if not update.RESTART_PENDING:
                continue
            with self.lock:
                if not (self.active or jobs.unfinished() or ops_test._VIDEO or ftpd.BACKGROUND.server):
                    self.out.flush()
                    os.environ["MACDBG_MCP_RESTARTED"] = update.loaded_head() or "1"
                    os.execv(sys.executable, [sys.executable, "-m", "macdbg", "mcp"])

    def run(self, stream=None):
        if stream is None:
            # unbuffered: nothing read ahead is lost when restart_when_idle re-execs
            raw = sys.stdin.buffer.raw
            stream = iter(lambda: raw.readline().decode("utf-8", "replace"), "")
            threading.Thread(target=self.restart_when_idle, daemon=True).start()
            before = os.environ.pop("MACDBG_MCP_RESTARTED", None)
            if before:
                # the client read the instructions of the old code: tell the session
                news = "; ".join(update.changes_since(before))
                update.NEWS.append(f"macdbg was updated and its MCP server restarted on {update.loaded_head()}"
                                   + (f" (new: {news})" if news else "")
                                   + f". Its instructions now, in place of the old ones: {INSTRUCTIONS}")
                self.send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                self.send({"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32700, "message": "parse error"}})
                continue
            # Tool calls run in threads so a slow Mac never blocks ping/job_wait.
            if message.get("method") == "tools/call":
                threading.Thread(target=self.handle, args=(message,), daemon=True).start()
            else:
                self.handle(message)


def serve() -> int:
    Server().run()
    return 0
