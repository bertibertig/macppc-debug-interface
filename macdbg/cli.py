"""Command line: `macdbg <op> [--param value ...]`, generated from ops.OPS.

Extra commands: `macdbg mcp` (MCP stdio server), `macdbg ftpd_serve`
(foreground host FTP server), `macdbg tui` (setup/ping/test UI),
`macdbg in_use on|off|free` (the user's own tick on a Mac),
`macdbg help`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from . import __version__, access, config, ftpd, update
from .ops import OPS, TARGET, Image, OpError


def _bool(text: str) -> bool:
    return text.lower() in ("1", "true", "yes", "on", "y")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="macdbg", description="Test, debug, control and transfer files to PowerPC Macs.")
    parser.add_argument("--version", action="version", version=f"macdbg {__version__}")
    parser.add_argument("--json", action="store_true", help="print results as JSON")
    sub = parser.add_subparsers(dest="_op", metavar="COMMAND")
    for name, spec in sorted(OPS.items(), key=lambda kv: (kv[1].group, kv[0])):
        p = sub.add_parser(name, help=f"[{spec.group}] {spec.help}", description=spec.help)
        for pname, param in spec.params.items():
            flag = "--" + pname.replace("_", "-")
            kwargs = {"dest": pname, "help": param.help or None}
            if param.type is bool:
                kwargs.update(nargs="?", const=True, type=_bool, default=param.default)
            elif param.type is list:
                kwargs.update(nargs="+", default=None if param.required else param.default)
            else:
                kwargs.update(type=param.type, default=None if param.required else param.default)
            if param.choices:
                kwargs["choices"] = param.choices
            if param.required:
                kwargs["required"] = True
            p.add_argument(flag, **kwargs)
    sub.add_parser("mcp", help="run the MCP server on stdio")
    serve = sub.add_parser("ftpd_serve", help="[ftpd] run the host FTP server in the foreground")
    serve.add_argument("--root", required=True)
    serve.add_argument("--port", type=int, default=2100)
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--user", default="")
    serve.add_argument("--password", default="")
    serve.add_argument("--readonly", action="store_true")
    serve.add_argument("--pasv-low", type=int, default=0)
    serve.add_argument("--pasv-high", type=int, default=0)
    use = sub.add_parser("in_use", help="[access] your own tick: 'I am using this Mac' keeps every "
                         "session, script and job off it")
    use.add_argument("state", choices=["on", "off", "free"],
                     help="on/off = the tick; free = take away the claims of all sessions")
    use.add_argument("--target", default=None, help=TARGET.help)
    use.add_argument("--note", default="", help="shown to those who are refused")
    sub.add_parser("tui", help="interactive setup / ping / test UI")
    return parser


def show(result, as_json: bool):
    if isinstance(result, Image):
        result = {k: v for k, v in result.items() if k != "png_base64"}
    if as_json or not isinstance(result, str):
        print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
    else:
        print(result)


def _progress_line(prog: dict) -> str:
    total = prog.get("bytes_total") or 0
    done = min(prog.get("bytes_done") or 0, total)
    share = done / total if total else 1.0
    fill = int(share * 20)
    return (f"{prog.get('files_done', 0)}/{prog.get('files_total', 0)} files  "
            f"{done / 1048576:.1f}/{total / 1048576:.1f} MB [{'#' * fill}{'-' * (20 - fill)}] "
            f"{int(share * 100)}%  {(prog.get('current') or '')[-40:]}")


def _call_interactive(name, spec, kwargs):
    """Runs the op; for project_playtest on a terminal, looks whether the game
    data is already on the Mac (then only the app is copied, or it asks when
    it changed), asks for a missing game folder and whether to start without
    complete game data."""
    if name != "project_playtest" or not sys.stdin.isatty():
        return spec.func(**kwargs)
    from .ops_playtest import GameDataMissing, peek
    if kwargs.get("data", True) and not kwargs.get("full") and not kwargs.get("dry_run"):
        try:
            state = peek(kwargs.get("project"), kwargs.get("target"), kwargs.get("binary"))
        except Exception as error:  # no connection: the job decides
            print(f"cannot look on the Mac: {error}", file=sys.stderr)
            state = {}
        if state.get("current"):
            print(f"game data already in {state['folder']} (copy of {state['copied_at']}, "
                  "unchanged): only the app is copied (--full true compares every file)",
                  file=sys.stderr)
            kwargs["data"] = False
        elif state.get("copied"):
            if input(f"game data in {state['folder']} (copy of {state['copied_at']}) differs "
                     "from the local data - copy the changes too? [Y/n] ").strip().lower() \
                    in ("n", "no", "nein"):
                kwargs["data"] = False
    asked = False
    while True:
        try:
            return spec.func(**kwargs)
        except GameDataMissing as error:
            print(str(error), file=sys.stderr)
            if not error.check["game_dir_set"] and not asked:
                asked = True
                answer = input("original game folder (empty: skip): ").strip()
                if answer:
                    kwargs["game_dir"] = answer
                    continue
            if input("force start anyway? [y/N] ").strip().lower() in ("y", "yes", "j", "ja"):
                kwargs["force"] = True
                continue
            raise OpError("cancelled: game data incomplete") from None


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args._op:
        parser.print_help()
        return 0
    if args._op == "mcp":
        from .mcp_server import serve
        return serve()
    if args._op == "tui":
        from .tui import main as tui_main
        return tui_main()
    if args._op == "in_use":
        try:
            t = config.target(args.target)
            if args.state == "free":
                access.release(t, everyone=True)
            else:
                access.set_user(t, args.state == "on", args.note)
            access.publish(t)
            show({t["id"]: access.view(t)}, args.json)
            return 0
        except (access.MacInUse, config.ConfigError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    if args._op == "ftpd_serve":
        server, state = ftpd.make_server(args.root, args.host, args.port, user=args.user,
                                         password=args.password, writable=not args.readonly,
                                         pasv_range=(args.pasv_low, args.pasv_high))
        print(f"macdbg ftpd serving {state.root} on {args.host}:{args.port}", file=sys.stderr)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    spec = OPS[args._op]
    kwargs = {name: getattr(args, name) for name in spec.params}
    try:
        result = _call_interactive(args._op, spec, kwargs)
        # Background jobs die with this process: on the CLI, wait for them.
        if isinstance(result, dict):
            job = result.get("job") if isinstance(result.get("job"), dict) else (
                result if str(result.get("id", "")).startswith("job") else None)
            if job and job.get("state") == "running":
                from . import jobs
                print(f"{job['id']} running (Ctrl-C detaches and may abort it)", file=sys.stderr)
                handle = jobs.get(job["id"])
                seen, live = 0, sys.stderr.isatty()
                while True:
                    running = handle.state == "running"
                    new = min(handle.said - seen, len(handle.log))
                    seen = handle.said
                    lines = handle.log[len(handle.log) - new:] if new else []
                    if lines and live:
                        print("\r\x1b[K", end="", file=sys.stderr)
                    for line in lines:
                        print(line, file=sys.stderr)
                    if live and running and handle.progress:
                        print("\r\x1b[K" + _progress_line(handle.progress), end="",
                              file=sys.stderr, flush=True)
                    if not running:
                        if live and handle.progress:
                            print("\r\x1b[K", end="", file=sys.stderr)
                        break
                    handle.thread.join(1.0)
                result = {**result, "job": handle.as_dict()} if "job" in result else handle.as_dict()
        show(result, args.json)
        for note in access.notes() + update.NEWS:
            print(f"NOTE {note}", file=sys.stderr)
        return 0
    except (OpError, access.MacInUse) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # surface every backend error plainly
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
