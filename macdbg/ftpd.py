"""macdbg's own host-side FTP server (standard library only).

Serves one host directory to Macs and emulators: Fetch/Anarchie on Mac OS
8/9, `ftp`/`curl` on OS X 10.x, QEMU guests. Passive (PASV/EPSV) and active
(PORT) mode, resume (REST), MLSD. Classic FTP clients are old and picky, so
replies stay conservative (Unix LIST format, CRLF, ASCII-safe).
"""

from __future__ import annotations

import os
import posixpath
import shutil
import socket
import socketserver
import stat
import threading
import time

ASCII_TYPES = {"A", "A N"}


class FTPState:
    def __init__(self, root: str, user: str = "", password: str = "", writable: bool = True,
                 pasv_range: tuple[int, int] = (0, 0), announce: str = ""):
        self.root = os.path.realpath(root)
        self.user, self.password, self.writable = user, password, writable
        self.pasv_range, self.announce = pasv_range, announce
        self.received: list[dict] = []
        self.sent: list[dict] = []
        self.lock = threading.Lock()
        self._next_port = pasv_range[0]

    def next_pasv_port(self) -> int:
        low, high = self.pasv_range
        if not low:
            return 0
        with self.lock:
            port = self._next_port
            self._next_port = low if self._next_port >= high else self._next_port + 1
            return port


class Handler(socketserver.StreamRequestHandler):
    state: FTPState

    def setup(self):
        super().setup()
        self.cwd = "/"
        self.logged_in = False
        self.username = ""
        self.binary = True
        self.rest = 0
        self.rename_from: str | None = None
        self.pasv: socket.socket | None = None
        self.port_addr: tuple[str, int] | None = None

    # --- plumbing ----------------------------------------------------------------
    def reply(self, text: str):
        self.wfile.write((text + "\r\n").encode("latin-1", "replace"))
        self.wfile.flush()

    def real(self, path: str) -> str:
        virtual = posixpath.normpath(posixpath.join(self.cwd, path or "."))
        if not virtual.startswith("/"):
            virtual = "/" + virtual
        full = os.path.realpath(os.path.join(self.state.root, virtual.lstrip("/")))
        if full != self.state.root and not full.startswith(self.state.root + os.sep):
            raise PermissionError("outside root")
        return full

    def virtual(self, path: str) -> str:
        return posixpath.normpath(posixpath.join(self.cwd, path or "."))

    def data_connection(self) -> socket.socket:
        if self.pasv is not None:
            self.pasv.settimeout(30)
            conn, _ = self.pasv.accept()
            self.pasv.close()
            self.pasv = None
            return conn
        if self.port_addr is not None:
            conn = socket.create_connection(self.port_addr, timeout=30)
            self.port_addr = None
            return conn
        raise ConnectionError("no PASV/PORT")

    def handle(self):
        self.reply("220 macdbg ftpd ready")
        while True:
            try:
                line = self.rfile.readline(4096)
            except (ConnectionError, OSError):
                break
            if not line:
                break
            text = line.decode("mac_roman", "replace").rstrip("\r\n")
            cmd, _, arg = text.partition(" ")
            cmd = cmd.upper()
            if cmd not in ("USER", "PASS", "QUIT", "FEAT", "SYST", "NOOP") and not self.logged_in:
                self.reply("530 Please login with USER and PASS")
                continue
            method = getattr(self, "ftp_" + cmd, None)
            if method is None:
                self.reply(f"502 {cmd} not implemented")
                continue
            try:
                if method(arg) is False:
                    break
            except PermissionError as error:
                self.reply(f"550 {error}")
            except FileNotFoundError:
                self.reply("550 No such file or directory")
            except (ConnectionError, socket.timeout) as error:
                self.reply(f"425 Data connection failed: {error}")
            except OSError as error:
                self.reply(f"550 {error.strerror or error}")

    def finish(self):
        if self.pasv:
            self.pasv.close()
        super().finish()

    # --- session -----------------------------------------------------------------
    def ftp_USER(self, arg):
        self.username = arg
        if not self.state.password:
            self.logged_in = True
            self.reply("230 Login ok")
        else:
            self.reply("331 Password required")

    def ftp_PASS(self, arg):
        if not self.state.password or (arg == self.state.password and
                                       (not self.state.user or self.username == self.state.user)):
            self.logged_in = True
            self.reply("230 Login ok")
        else:
            self.reply("530 Login incorrect")

    def ftp_QUIT(self, arg):
        self.reply("221 Bye")
        return False

    def ftp_SYST(self, arg):
        self.reply("215 UNIX Type: L8")

    def ftp_NOOP(self, arg):
        self.reply("200 OK")

    def ftp_FEAT(self, arg):
        self.wfile.write(b"211-Features:\r\n MLSD\r\n SIZE\r\n MDTM\r\n REST STREAM\r\n"
                         b" EPSV\r\n PASV\r\n211 End\r\n")
        self.wfile.flush()

    def ftp_TYPE(self, arg):
        self.binary = arg.upper() not in ASCII_TYPES
        self.reply(f"200 Type set to {'I' if self.binary else 'A'}")

    def ftp_MODE(self, arg):
        self.reply("200 OK" if arg.upper() == "S" else "504 Only stream mode")

    def ftp_STRU(self, arg):
        self.reply("200 OK" if arg.upper() == "F" else "504 Only file structure")

    def ftp_OPTS(self, arg):
        self.reply("200 OK")

    def ftp_PWD(self, arg):
        self.reply(f'257 "{self.cwd}"')

    ftp_XPWD = ftp_PWD

    def ftp_CWD(self, arg):
        if os.path.isdir(self.real(arg)):
            self.cwd = self.virtual(arg)
            self.reply("250 OK")
        else:
            self.reply("550 Not a directory")

    def ftp_CDUP(self, arg):
        return self.ftp_CWD("..")

    def ftp_PASV(self, arg):
        if self.pasv:
            self.pasv.close()
        self.pasv = socket.socket()
        self.pasv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.pasv.bind((self.connection.getsockname()[0], self.state.next_pasv_port()))
        self.pasv.listen(1)
        host = self.state.announce or self.connection.getsockname()[0]
        port = self.pasv.getsockname()[1]
        self.reply("227 Entering Passive Mode (%s,%d,%d)" % (host.replace(".", ","),
                                                              port >> 8, port & 255))

    def ftp_EPSV(self, arg):
        if self.pasv:
            self.pasv.close()
        self.pasv = socket.socket()
        self.pasv.bind((self.connection.getsockname()[0], self.state.next_pasv_port()))
        self.pasv.listen(1)
        self.reply(f"229 Entering Extended Passive Mode (|||{self.pasv.getsockname()[1]}|)")

    def ftp_PORT(self, arg):
        parts = [int(p) for p in arg.split(",")]
        self.port_addr = (".".join(map(str, parts[:4])), parts[4] * 256 + parts[5])
        self.reply("200 PORT OK")

    def ftp_REST(self, arg):
        self.rest = int(arg or 0)
        self.reply(f"350 Restarting at {self.rest}")

    # --- listing -----------------------------------------------------------------
    @staticmethod
    def list_line(name: str, st: os.stat_result) -> str:
        kind = "d" if stat.S_ISDIR(st.st_mode) else "-"
        perms = stat.filemode(st.st_mode)[1:]
        when = time.localtime(st.st_mtime)
        if time.time() - st.st_mtime < 180 * 86400:
            date = time.strftime("%b %d %H:%M", when)
        else:
            date = time.strftime("%b %d  %Y", when)
        return f"{kind}{perms} 1 mac mac {st.st_size:>10} {date} {name}"

    def _send_lines(self, lines: list[str]):
        self.reply("150 Opening data connection")
        with self.data_connection() as conn:
            conn.sendall("".join(line + "\r\n" for line in lines).encode("mac_roman", "replace"))
        self.reply("226 Transfer complete")

    def _listing_target(self, arg: str) -> str:
        args = [a for a in arg.split() if not a.startswith("-")]
        return self.real(args[0] if args else ".")

    def ftp_LIST(self, arg):
        path = self._listing_target(arg)
        if os.path.isdir(path):
            names = sorted(os.listdir(path))
            lines = [self.list_line(n, os.stat(os.path.join(path, n))) for n in names]
        else:
            lines = [self.list_line(os.path.basename(path), os.stat(path))]
        self._send_lines(lines)

    def ftp_NLST(self, arg):
        path = self._listing_target(arg)
        self._send_lines(sorted(os.listdir(path)) if os.path.isdir(path) else
                         [os.path.basename(path)])

    def ftp_MLSD(self, arg):
        path = self.real(arg)
        lines = []
        for name in sorted(os.listdir(path)):
            st = os.stat(os.path.join(path, name))
            kind = "dir" if stat.S_ISDIR(st.st_mode) else "file"
            modify = time.strftime("%Y%m%d%H%M%S", time.gmtime(st.st_mtime))
            lines.append(f"type={kind};size={st.st_size};modify={modify}; {name}")
        self._send_lines(lines)

    def ftp_SIZE(self, arg):
        path = self.real(arg)
        if not os.path.isfile(path):
            raise FileNotFoundError
        self.reply(f"213 {os.path.getsize(path)}")

    def ftp_MDTM(self, arg):
        self.reply("213 " + time.strftime("%Y%m%d%H%M%S", time.gmtime(os.path.getmtime(self.real(arg)))))

    # --- transfers ---------------------------------------------------------------
    def ftp_RETR(self, arg):
        path = self.real(arg)
        if not os.path.isfile(path):
            raise FileNotFoundError
        offset, self.rest = self.rest, 0
        self.reply("150 Opening data connection")
        sent = 0
        with open(path, "rb") as source, self.data_connection() as conn:
            source.seek(offset)
            while True:
                block = source.read(65536)
                if not block:
                    break
                if not self.binary:
                    block = block.replace(b"\n", b"\r\n")
                conn.sendall(block)
                sent += len(block)
        with self.state.lock:
            self.state.sent.append({"path": self.virtual(arg), "bytes": sent, "time": time.time(),
                                    "client": self.client_address[0]})
        self.reply("226 Transfer complete")

    def _store(self, arg, mode):
        if not self.state.writable:
            raise PermissionError("read-only server")
        path = self.real(arg)
        offset, self.rest = self.rest, 0
        if offset:
            mode = "r+b"
        self.reply("150 Ready to receive")
        received = 0
        with self.data_connection() as conn, open(path, mode) as sink:
            if offset:
                sink.seek(offset)
                sink.truncate()
            while True:
                block = conn.recv(65536)
                if not block:
                    break
                if not self.binary:
                    block = block.replace(b"\r\n", b"\n")
                sink.write(block)
                received += len(block)
        with self.state.lock:
            self.state.received.append({"path": self.virtual(arg), "bytes": received,
                                        "time": time.time(), "client": self.client_address[0]})
        self.reply("226 Transfer complete")

    def ftp_STOR(self, arg):
        self._store(arg, "wb")

    def ftp_APPE(self, arg):
        self._store(arg, "ab")

    def ftp_DELE(self, arg):
        if not self.state.writable:
            raise PermissionError("read-only server")
        os.remove(self.real(arg))
        self.reply("250 Deleted")

    def ftp_MKD(self, arg):
        if not self.state.writable:
            raise PermissionError("read-only server")
        os.mkdir(self.real(arg))
        self.reply(f'257 "{self.virtual(arg)}" created')

    ftp_XMKD = ftp_MKD

    def ftp_RMD(self, arg):
        if not self.state.writable:
            raise PermissionError("read-only server")
        os.rmdir(self.real(arg))
        self.reply("250 Removed")

    ftp_XRMD = ftp_RMD

    def ftp_RNFR(self, arg):
        self.rename_from = self.real(arg)
        if not os.path.exists(self.rename_from):
            raise FileNotFoundError
        self.reply("350 Ready for RNTO")

    def ftp_RNTO(self, arg):
        if not self.rename_from:
            self.reply("503 RNFR first")
            return
        shutil.move(self.rename_from, self.real(arg))
        self.rename_from = None
        self.reply("250 Renamed")

    def ftp_SITE(self, arg):
        sub = arg.split()[0].upper() if arg.split() else ""
        if sub == "HELP":
            self.reply("214 macdbg ftpd: no SITE extensions (that is MacDbgAgent)")
        else:
            self.reply("502 Unknown SITE command")


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_server(root: str, host: str = "0.0.0.0", port: int = 2100, **kwargs) -> tuple[Server, FTPState]:
    os.makedirs(root, exist_ok=True)
    state = FTPState(root, **kwargs)
    handler = type("BoundHandler", (Handler,), {"state": state})
    server = Server((host, port), handler)
    return server, state


class Background:
    """One background ftpd per process (used by the MCP server)."""

    def __init__(self):
        self.server: Server | None = None
        self.state: FTPState | None = None
        self.thread: threading.Thread | None = None
        self.address = None

    def start(self, root, host="0.0.0.0", port=2100, **kwargs):
        if self.server:
            raise RuntimeError(f"ftpd already running on {self.address}")
        self.server, self.state = make_server(root, host, port, **kwargs)
        self.address = self.server.server_address
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self.address

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.server = self.state = self.thread = None

    def status(self) -> dict:
        if not self.server or not self.state:
            return {"running": False}
        return {"running": True, "address": f"{self.address[0]}:{self.address[1]}",
                "root": self.state.root, "received": self.state.received[-50:],
                "sent": self.state.sent[-50:]}


BACKGROUND = Background()
