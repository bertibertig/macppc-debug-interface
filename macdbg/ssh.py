"""Mac OS X 10.0-10.4 targets over OpenSSH.

Tiger ships OpenSSH 4.x (Panther 3.x): only ssh-rsa/ssh-dss host keys,
diffie-hellman-group1/14-sha1 and CBC ciphers. `legacy: true` re-enables
those in the modern client. Files go through `cat` so scp/sftp version
quirks don't matter.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

from . import access

LEGACY_OPTIONS = [
    # Tiger's sshd offers group-exchange-sha1 / group1-sha1 only
    "-oKexAlgorithms=+diffie-hellman-group-exchange-sha1,diffie-hellman-group14-sha1,"
    "diffie-hellman-group1-sha1",
    # ssh-dss is gone from OpenSSH >= 10 (naming it there is a fatal error); Macs
    # with only a DSA host key need a client that still has it
    "-oHostKeyAlgorithms=+ssh-rsa",
    "-oPubkeyAcceptedAlgorithms=+ssh-rsa",
    "-oCiphers=+aes128-cbc,3des-cbc,aes256-cbc",
    "-oMACs=+hmac-sha1",
]


class SSHError(RuntimeError):
    pass


def _master_options() -> list[str]:
    """Share one connection per Mac: a G3 needs ~8 s for the key exchange
    alone, so every command opening its own connection would cost that."""
    folder = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache") / "macdbg-ssh"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return ["-oControlMaster=auto", f"-oControlPath={folder}/%C", "-oControlPersist=600"]


class SSHTarget:
    def __init__(self, host: str, user: str = "", port: int = 22, legacy: bool = True,
                 identity: str = "", extra: list[str] | None = None, timeout: float = 10):
        self.host, self.user, self.port = host, user, port
        self.options = ["-oBatchMode=yes", f"-oConnectTimeout={int(timeout)}",
                        "-oServerAliveInterval=15", "-p", str(port), *_master_options()]
        if legacy:
            self.options += LEGACY_OPTIONS
        if identity:
            self.options += ["-i", identity]
        self.options += extra or []

    @property
    def dest(self) -> str:
        return f"{self.user}@{self.host}" if self.user else self.host

    def run(self, command: str, input_bytes: bytes | None = None, timeout: float | None = 120,
            check: bool = False) -> subprocess.CompletedProcess:
        access.check_address(self.host, self.port)
        # stdin from /dev/null unless we send data: a backgrounded ssh that
        # reads the terminal is stopped (SIGTTIN) and never returns
        proc = subprocess.run(["ssh", *self.options, self.dest, command], input=input_bytes,
                              stdin=None if input_bytes is not None else subprocess.DEVNULL,
                              capture_output=True, timeout=timeout)
        if check and proc.returncode != 0:
            raise SSHError(f"{command!r} -> {proc.returncode}: "
                           f"{proc.stderr.decode('utf-8', 'replace').strip()}")
        return proc

    def text(self, command: str, timeout: float | None = 120) -> str:
        proc = self.run(command, timeout=timeout)
        out = proc.stdout.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace")
        return out + (f"\n[stderr]\n{err}" if err.strip() else "") + \
            (f"\n[exit {proc.returncode}]" if proc.returncode else "")

    def get(self, remote: str) -> bytes:
        return self.run(f"cat {shlex.quote(remote)}", check=True, timeout=None).stdout

    def put(self, data: bytes, remote: str, mode: str | None = None):
        command = f"cat > {shlex.quote(remote)}"
        if mode:
            command += f" && chmod {mode} {shlex.quote(remote)}"
        self.run(command, input_bytes=data, check=True, timeout=None)

    def put_rsrc(self, data: bytes, remote: str):
        self.run(f"cat > {shlex.quote(remote)}/..namedfork/rsrc", input_bytes=data, check=True,
                 timeout=None)

    def set_type(self, remote: str, ftype: str, creator: str):
        """SetFile needs the developer tools; Python 2.3 on 10.3/10.4 has MacOS."""
        script = (f"import MacOS; MacOS.SetCreatorAndType({remote!r}, {creator!r}, {ftype!r})")
        command = (f"if [ -x /Developer/Tools/SetFile ]; then /Developer/Tools/SetFile "
                   f"-t {shlex.quote(ftype)} -c {shlex.quote(creator)} {shlex.quote(remote)}; "
                   f"else python -c {shlex.quote(script)}; fi")
        self.run(command, check=True)

    def info(self) -> str:
        return self.text("sw_vers; uname -a; sysctl hw.model hw.ncpu hw.cpufrequency hw.memsize "
                         "hw.physmem 2>/dev/null; uptime; df -h /")

    def ps(self) -> str:
        return self.text("ps -axww -o pid,ppid,%cpu,%mem,rss,etime,command")

    def screenshot(self) -> bytes:
        tmp = "/tmp/macdbg-shot.png"
        self.run(f"screencapture -x -tpng {tmp} || screencapture -x {tmp}", check=True)
        data = self.get(tmp)
        self.run(f"rm -f {tmp}")
        return data

    def crashlogs(self, name: str = "") -> str:
        grep = f" | grep -i -- {shlex.quote(name)}" if name else ""
        return self.text("ls -lt ~/Library/Logs/CrashReporter/ /Library/Logs/CrashReporter/ "
                         f"2>/dev/null{grep} | head -40")
