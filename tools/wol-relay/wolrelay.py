#!/usr/bin/env python3
"""Wake-on-LAN relay for macdbg: sends magic packets into the LAN it runs in.

    GET /wake?mac=00:03:93:d6:5f:ec[&broadcast=192.168.0.255][&port=9]
    GET /health

Run it inside the Macs' LAN (Docker on the unraid server with
--network host, otherwise the broadcast stays inside Docker's bridge).
Only standard library. Optional WOL_ALLOW=mac1,mac2 limits which MACs it
wakes; WOL_PORT sets the HTTP port (default 9009).
"""

import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ALLOW = {re.sub(r"[^0-9a-f]", "", m.lower()) for m in os.environ.get("WOL_ALLOW", "").split(",") if m.strip()}


def send(mac: str, broadcast: str, port: int) -> str:
    digits = re.sub(r"[^0-9a-fA-F]", "", mac).lower()
    if len(digits) != 12:
        raise ValueError(f"not a MAC address: {mac!r}")
    if ALLOW and digits not in ALLOW:
        raise PermissionError(f"{mac} not in WOL_ALLOW")
    packet = b"\xff" * 6 + bytes.fromhex(digits) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast, port))
    return f"magic packet for {mac} sent to {broadcast}:{port}"


class Handler(BaseHTTPRequestHandler):
    def reply(self, code: int, text: str):
        body = (text + "\n").encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return self.reply(200, "ok")
        if url.path != "/wake":
            return self.reply(404, "GET /wake?mac=..&broadcast=..&port=..")
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            self.reply(200, send(q.get("mac", ""), q.get("broadcast", "255.255.255.255"),
                                 int(q.get("port", 9))))
        except PermissionError as err:
            self.reply(403, str(err))
        except (ValueError, OSError) as err:
            self.reply(400, str(err))


if __name__ == "__main__":
    port = int(os.environ.get("WOL_PORT", "9009"))
    print(f"wol-relay listening on :{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
