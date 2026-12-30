"""FTP client side: MacDbgAgent (FTP + SITE), RumpusFTP, OS X ftpd, macdbg ftpd.

Paths on the wire are Mac Roman bytes; this module speaks str to callers.
"""

from __future__ import annotations

import contextlib
import ftplib
import io
import os
import posixpath
import re
import socket
import time
from dataclasses import dataclass

from . import access

MONTHS = {m: i for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int | None = None  # data fork
    rsrc: int | None = None
    type: str | None = None
    creator: str | None = None
    modified: str | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def parse_mlsd_line(line: str) -> Entry | None:
    facts, _, name = line.partition(" ")
    if not name:
        return None
    values = {}
    for fact in facts.split(";"):
        if "=" in fact:
            key, value = fact.split("=", 1)
            values[key.lower()] = value
    kind = values.get("type", "file").lower()
    if kind in ("cdir", "pdir"):
        return None
    return Entry(name, kind == "dir",
                 int(values["size"]) if values.get("size", "").isdigit() else None,
                 int(values["x.rsrc"]) if values.get("x.rsrc", "").isdigit() else None,
                 values.get("x.type"), values.get("x.creator"), values.get("modify"))


def parse_list_line(line: str) -> Entry | None:
    """Unix `ls -l` style (macdbg ftpd, OS X ftpd, MacDbgAgent LIST) and
    RumpusFTP ("-r--r--r-- RSRC DATA TOTAL Mon DD HH:MM name";
    "dr--r--r-- folder N Mon DD HH:MM name")."""
    if not line or line.startswith("total"):
        return None
    if line.startswith("d"):
        parts = line.split(None, 8)
        if len(parts) >= 7 and parts[1] == "folder":  # Rumpus
            return Entry(line.split(None, 6)[6], True)
        if len(parts) == 9:
            return Entry(parts[8], True)
        return None
    parts = line.split(None, 8)
    if len(parts) == 9 and parts[1].isdigit() and parts[4].isdigit():
        size = int(parts[4])
        ftype = creator = None
        if len(parts[2]) == 4 and len(parts[3]) == 4:  # MacDbgAgent puts type/creator here
            ftype, creator = parts[2], parts[3]
        return Entry(parts[8], False, size, None, ftype, creator,
                     " ".join(parts[5:8]))
    parts = line.split(None, 7)
    if len(parts) == 8 and parts[1].isdigit() and parts[2].isdigit():  # Rumpus
        return Entry(parts[7], False, int(parts[2]), int(parts[1]),
                     modified=" ".join(parts[4:7]))
    return None


class _FTP(ftplib.FTP):
    """ftplib, but the agent's "the user uses this Mac" is MacInUse."""

    def getresp(self):
        try:
            return super().getresp()
        except ftplib.error_temp as error:
            reason = access.refusal_of(str(error))
            if reason:
                raise access.MacInUse(reason) from None
            raise


class MacFTP:
    """A thin, robust wrapper around ftplib for Mac FTP servers."""

    def __init__(self, host: str, port: int = 21, user: str = "", password: str = "",
                 root: str = "", timeout: float = 60.0, encoding: str = "mac_roman", attempts: int = 3,
                 connect_timeout: float = 10.0):
        self.host, self.port, self.root = host, port, root.rstrip("/")
        self.allowed()
        # Connect + login are side-effect free: retry them with a short timeout
        # (a busy classic Mac or QEMU's user networking sometimes stalls a new
        # connection), then use the full timeout for the real work.
        for attempt in range(attempts):
            self.ftp = _FTP(timeout=min(timeout, connect_timeout), encoding=encoding)
            try:
                self.ftp.connect(host, port)
                self.welcome = self.ftp.getwelcome()
                self.ftp.login(user or "anonymous", password or "macdbg@")
                break
            except (TimeoutError, socket.timeout, ConnectionResetError, EOFError):
                self.ftp.close()
                if attempt == attempts - 1:
                    raise
                time.sleep(0.5)
        self.ftp.sock.settimeout(timeout)
        self.ftp.timeout = timeout
        self.ftp.set_pasv(True)
        self._features: set[str] | None = None
        try:
            self._step()
        except BaseException:
            self.ftp.close()
            raise

    # --- helpers -----------------------------------------------------------------
    def allowed(self):
        """Before every command: the user may take the Mac at any time."""
        access.check_address(self.host, self.port)

    def _step(self):
        """In step with what the user set at the Mac, before anything else."""
        if not access.has_panel(self.welcome):
            return
        if access.is_user():
            self.ftp.sendcmd("SITE ACCESS USER")
        key = access.key_of_address(self.host, self.port)
        if key:
            access.sync(self.ftp, key)
            self.allowed()

    @contextlib.contextmanager
    def _transfer(self):
        """The agent drops the data connection when the user stops a session:
        its reason waits on the control connection."""
        try:
            yield
        except ConnectionError:
            self.ftp.sock.settimeout(5)
            try:
                self.ftp.getresp()
            except (OSError, EOFError, ftplib.Error):
                pass
            raise

    def path(self, remote: str) -> str:
        remote = remote or "/"
        if not remote.startswith("/"):
            remote = "/" + remote
        full = posixpath.normpath(self.root + remote) if self.root else posixpath.normpath(remote)
        return "/" if full in (".", "") else full

    def features(self) -> set[str]:
        if self._features is None:
            try:
                reply = self.ftp.sendcmd("FEAT")
                self._features = {line.strip().split()[0].upper()
                                  for line in reply.splitlines()[1:-1] if line.strip()}
            except ftplib.error_perm:
                self._features = set()
        return self._features

    @property
    def is_agent(self) -> bool:
        return "MacDbgAgent" in self.welcome

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            self.ftp.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --- operations --------------------------------------------------------------
    def list(self, remote: str = "/") -> list[Entry]:
        self.allowed()
        path = self.path(remote)
        lines: list[str] = []
        if "MLSD" in self.features():
            self.ftp.retrlines(f"MLSD {path}", lines.append)
            entries = [parse_mlsd_line(line) for line in lines]
        else:
            self.ftp.cwd(path)
            self.ftp.retrlines("LIST", lines.append)
            entries = [parse_list_line(line) for line in lines]
        return sorted((e for e in entries if e), key=lambda e: (not e.is_dir, e.name.lower()))

    def size(self, remote: str) -> int | None:
        self.allowed()
        try:
            self.ftp.voidcmd("TYPE I")
            return self.ftp.size(self.path(remote))
        except ftplib.error_perm:
            return None

    def fork_mode(self, mode: str):
        if self.is_agent:
            self.ftp.sendcmd(f"SITE FORK {mode}")

    def get(self, remote: str, local: str | None = None, offset: int = 0,
            fork: str = "DATA") -> bytes | int:
        """Downloads; returns bytes (local=None) or the byte count."""
        self.allowed()
        self.fork_mode(fork)
        try:
            sink = io.BytesIO() if local is None else open(local, "r+b" if offset else "wb")
            if offset and local is not None:
                sink.seek(offset)
            with sink:
                with self._transfer():
                    self.ftp.retrbinary(f"RETR {self.path(remote)}", sink.write,
                                        rest=offset or None)
                if local is None:
                    return sink.getvalue()
                return sink.tell()
        finally:
            if fork != "DATA":
                self.fork_mode("DATA")

    def put(self, data: bytes | str, remote: str, fork: str = "DATA", append: bool = False,
            callback=None) -> int:
        """Uploads bytes or a local file path; callback(bytes) after each block."""
        self.allowed()

        def block(data):
            self.allowed()
            if callback:
                callback(len(data))
        self.fork_mode(fork)
        try:
            source = io.BytesIO(data) if isinstance(data, bytes) else open(data, "rb")
            with source:
                with self._transfer():
                    self.ftp.storbinary(f"{'APPE' if append else 'STOR'} {self.path(remote)}", source,
                                        blocksize=32768, callback=block)
                return source.tell()
        finally:
            if fork != "DATA":
                self.fork_mode("DATA")

    def delete(self, remote: str, recursive: bool = False):
        self.allowed()
        path = self.path(remote)
        try:
            self.ftp.delete(path)
            return
        except ftplib.error_perm:
            if not recursive:
                try:
                    self.ftp.rmd(path)
                    return
                except ftplib.error_perm:
                    raise
        for entry in self.list(remote):
            self.delete(posixpath.join(remote, entry.name), recursive=True)
        self.ftp.rmd(path)

    def mkdir(self, remote: str, parents: bool = True):
        self.allowed()
        path = self.path(remote)
        if not parents:
            self.ftp.mkd(path)
            return
        current = ""
        for part in [p for p in path.split("/") if p]:
            current += "/" + part
            try:
                self.ftp.mkd(current)
            except ftplib.error_perm:
                pass

    def rename(self, old: str, new: str):
        self.allowed()
        self.ftp.rename(self.path(old), self.path(new))

    def site(self, command: str) -> str:
        self.allowed()
        reply = self.ftp.sendcmd(f"SITE {command}")
        return _strip_reply(reply)

    def site_raw(self, command: str) -> str:
        """Unprocessed (multi-line) reply, codes included."""
        self.allowed()
        return self.ftp.sendcmd(f"SITE {command}")


def _strip_reply(reply: str) -> str:
    """Removes the numeric prefix from every line of a (multi-line) reply."""
    lines = reply.splitlines()
    out = []
    for index, line in enumerate(lines):
        if re.match(r"^\d{3}[ -]", line):
            line = line[4:]
        elif line.startswith(" "):
            line = line[1:]
        out.append(line)
    if len(out) > 1 and out[-1].strip().lower() in ("end", "ok", ""):
        out = out[:-1]
    if len(out) > 1:
        out = out[1:]  # header line of a multi-line reply
    return "\n".join(out)


HFS_MAX = 31


def hfs_problems(name: str) -> list[str]:
    problems = []
    try:
        encoded = name.encode("mac_roman")
    except UnicodeEncodeError:
        problems.append("not representable in Mac Roman")
        encoded = name.encode("mac_roman", "replace")
    if len(encoded) > HFS_MAX:
        problems.append(f"{len(encoded)} bytes > {HFS_MAX}")
    if ":" in name:
        problems.append("contains ':'")
    return problems


def local_tree(directory: str):
    for base, dirs, files in os.walk(directory):
        dirs.sort()
        rel = os.path.relpath(base, directory)
        rel = "" if rel == "." else rel.replace(os.sep, "/")
        yield rel, sorted(dirs), sorted(files)
