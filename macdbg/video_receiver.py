"""The process of a doc recording, started by ops_video.video_start."""

from __future__ import annotations

import sys
import time

from . import access, config
from .ops import agent


def receive(target: str, raw: str, who: str = "") -> int:
    """The process of a doc recording: writes the agent's stream to disk."""
    access.ACT_AS_USER = who == "user"  # it has no terminal to tell by
    t = config.target(target)
    with agent(t) as a:
        conn = a.ftp.ntransfercmd("SITE VIDEO STREAM")[0]
        look = 0.0
        with conn, open(raw, "wb") as out:
            while True:
                if time.time() > look:  # the user may take the Mac at any time
                    a.allowed()
                    look = time.time() + 2
                block = conn.recv(1 << 16)
                if not block:
                    break
                out.write(block)
                out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(receive(*sys.argv[1:4]))
