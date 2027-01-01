"""Keeping the framework current: host code (git), the agent build and the
agents on the Macs.

The agent's build id is a hash of its sources. tools/build-agent.sh compiles
it in (`SITE VERSION` -> "MacDbgAgent 0.2.0 build 1a2b3c4d ...") and writes
it beside the binary (`MacDbgAgent.build`), so the host can tell whether a
Mac runs the agent that matches this checkout and replace it if not.
"""

from __future__ import annotations

import glob
import hashlib
import os
import re
import subprocess
import sys
import time

def _find_repo() -> str:
    """The macdbg checkout: $MACDBG_REPO, else the folder above this package
    (an editable install or python3 -m macdbg in the repo). A plain
    `pip/pipx install .` copies only the package into site-packages: then
    there is no checkout and checkout_present() is False."""
    return os.path.abspath(os.path.expanduser(os.environ.get("MACDBG_REPO") or
                                              os.path.dirname(os.path.dirname(
                                                  os.path.abspath(__file__)))))


REPO = _find_repo()
AGENT_BIN = os.path.join(REPO, "agent", "build", "MacDbgAgent.bin")
_VERSION = re.compile(r"MacDbgAgent (\S+)(?: build (\S+))?")


def checkout_present() -> bool:
    """REPO is a macdbg checkout (agent sources and tools there)."""
    return (os.path.isdir(os.path.join(REPO, "agent", "src"))
            and os.path.isfile(os.path.join(REPO, "tools", "build-agent.sh")))


NO_CHECKOUT = ("no macdbg checkout at " + REPO + " (installed as a copy: reinstall with "
               "`pipx install --force -e <repo>` or set MACDBG_REPO)")


def agent_sources() -> list[str]:
    files = [os.path.join(REPO, "agent", "CMakeLists.txt"), os.path.join(REPO, "agent", "MacDbgAgent.r")]
    files += glob.glob(os.path.join(REPO, "agent", "src", "*.[ch]"))
    files += [os.path.join(REPO, "client", name) for name in ("mdbshared.h", "mdbrec.h", "mdbrec.c")]
    return sorted(f for f in files if os.path.isfile(f))


def agent_source_hash() -> str:
    digest = hashlib.sha1()
    for path in agent_sources():
        digest.update(os.path.relpath(path, REPO).encode() + b"\0")
        with open(path, "rb") as handle:
            digest.update(handle.read())
        digest.update(b"\0")
    return digest.hexdigest()[:8]


def build_id_of(binary: str) -> str | None:
    """Build id recorded beside a MacDbgAgent .bin by build-agent.sh/package.sh."""
    sidecar = os.path.splitext(binary)[0] + ".build"
    try:
        with open(sidecar, encoding="ascii") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def checkout_agent_version() -> str | None:
    """AGENT_VERSION from agent/src/agent.h of the checkout."""
    try:
        with open(os.path.join(REPO, "agent", "src", "agent.h"), encoding="ascii", errors="replace") as handle:
            match = re.search(r'#define AGENT_VERSION "([^"]+)"', handle.read())
    except OSError:
        return None
    return match.group(1) if match else None


def version_key(version: str | None) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version or ""))


def is_newer(version: str | None, than: str | None) -> bool:
    """version is a higher release than `than` (unknown versions never are)."""
    a, b = version_key(version), version_key(than)
    return bool(a and b) and a > b


def parse_version(reply: str) -> tuple[str | None, str | None]:
    match = _VERSION.search(reply or "")
    return (match.group(1), match.group(2)) if match else (None, None)


def toolchain_present() -> bool:
    toolchain = os.environ.get("RETRO68_TOOLCHAIN", os.path.expanduser("~/Retro68-build/toolchain"))
    return os.path.isfile(os.path.join(toolchain, "powerpc-apple-macos", "cmake",
                                       "retroppc.toolchain.cmake"))


def build_agent(progress=None) -> str:
    """Compile the agent (tools/build-agent.sh) and return the .bin path."""
    if progress:
        progress("building MacDbgAgent")
    proc = subprocess.run([os.path.join(REPO, "tools", "build-agent.sh")], cwd=REPO,
                          capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise RuntimeError("agent build failed:\n" + (proc.stderr or proc.stdout)[-3000:])
    return AGENT_BIN


def current_agent_bin(build: bool = True, progress=None) -> tuple[str | None, str]:
    """A MacDbgAgent.bin matching the sources: the local build, rebuilt if
    stale and Retro68 is installed. Returns (path or None, reason)."""
    want = agent_source_hash()
    if os.path.exists(AGENT_BIN) and build_id_of(AGENT_BIN) == want:
        return AGENT_BIN, "up to date"
    for path in sorted(glob.glob(os.path.join(REPO, "dist", "MacDbgAgent-*.bin")), reverse=True):
        if build_id_of(path) == want:
            return path, "package"
    if build and toolchain_present():
        build_agent(progress)
        if build_id_of(AGENT_BIN) == want:
            return AGENT_BIN, "rebuilt"
        return None, "build id mismatch after rebuild"
    return None, "no matching build and no Retro68 toolchain"


def git(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=timeout)


def repo_state(fetch: bool = False) -> dict:
    if fetch:
        git("fetch", "--quiet", timeout=120)
    head = git("rev-parse", "--short", "HEAD").stdout.strip()
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    dirty = bool(git("status", "--porcelain", "--untracked-files=no").stdout.strip())
    upstream = git("rev-parse", "--abbrev-ref", "@{u}")
    out = {"head": head, "branch": branch, "dirty": dirty, "upstream": None}
    if upstream.returncode == 0:
        out["upstream"] = upstream.stdout.strip()
        counts = git("rev-list", "--left-right", "--count", "HEAD...@{u}").stdout.split()
        if len(counts) == 2:
            out["ahead"], out["behind"] = int(counts[0]), int(counts[1])
    return out


def run_tests() -> tuple[bool, str]:
    proc = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=REPO,
                          capture_output=True, text=True, timeout=600,
                          env={**os.environ, "PYTHONPATH": REPO})
    tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
    return proc.returncode == 0, "\n".join(tail)


# Set when the host code on disk is newer than the running process; the MCP
# server re-executes itself once no call or job is running.
RESTART_PENDING = False
try:
    _LOADED_HEAD = git("rev-parse", "--short", "HEAD", timeout=10).stdout.strip()
except (OSError, subprocess.TimeoutExpired):
    _LOADED_HEAD = ""


NEWS: list[str] = []  # what the session has to be told with the next answer


def new_host_code() -> bool:
    """The checkout has another committed version of this package than this
    process runs, and it loads. Uncommitted work does not count."""
    try:
        head = git("rev-parse", "--short", "HEAD", timeout=10).stdout.strip()
        if not _LOADED_HEAD or not head or head == _LOADED_HEAD:
            return False
        if git("diff", "--quiet", _LOADED_HEAD, head, "--", "macdbg", timeout=10).returncode != 1:
            return False
        if git("status", "--porcelain", "--", "macdbg", timeout=10).stdout.strip():
            return False
        return subprocess.run([sys.executable, "-c", "import macdbg.mcp_server"], cwd=REPO, timeout=30,
                              capture_output=True, env={**os.environ, "PYTHONPATH": REPO}).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def changes_since(head: str) -> list[str]:
    """Subjects of the commits to this package since head, newest first."""
    if not re.fullmatch(r"[0-9a-f]{7,40}", head):
        return []
    try:
        return git("log", "--format=%s", "-8", f"{head}..HEAD", "--", "macdbg", timeout=10).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return []


def loaded_head() -> str:
    """The commit this process was started from."""
    return _LOADED_HEAD


def wait_for_agent(probe, want: str | None, timeout: float = 120, progress=None) -> str | None:
    """Poll `probe()` (returns the SITE VERSION reply or raises) until the
    agent answers with build `want` (or any build if want is None)."""
    start = time.time()
    time.sleep(3)
    while time.time() - start < timeout:
        try:
            reply = probe()
            _, build = parse_version(reply)
            if want is None or build == want:
                return reply
        except Exception:  # agent restarting
            pass
        if progress:
            progress("waiting for the agent to come back")
        time.sleep(4)
    return None


if __name__ == "__main__":
    if sys.argv[1:] == ["hash"]:
        print(agent_source_hash())
    else:
        print("usage: python3 -m macdbg.update hash", file=sys.stderr)
        sys.exit(2)
