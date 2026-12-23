"""Serve CuraMind on BOTH loopback addresses (127.0.0.1 and ::1).

On Windows "localhost" resolves to ::1 first; a server bound only to 127.0.0.1 makes every new
connection wait ~2 s for the IPv6 attempt to time out. Binding both loopback sockets removes that
delay while keeping the app unreachable from other machines.
Usage: python scripts/serve_local.py [--port 5173]
"""
from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402


def loopback_sockets(port: int) -> list[socket.socket]:
    sockets = []
    for family, host in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind((host, port))
            sock.listen(128)
            sock.set_inheritable(True)
            sockets.append(sock)
        except OSError as exc:  # e.g. IPv6 disabled on this machine
            print(f'Skipping {host}:{port}: {exc}', file=sys.stderr)
    if not sockets:
        raise SystemExit(f'Could not bind port {port}')
    return sockets


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=5173)
    args = parser.parse_args()
    config = uvicorn.Config('src.api.main:app', server_header=False, log_level='info')
    uvicorn.Server(config).run(sockets=loopback_sockets(args.port))


if __name__ == '__main__':
    main()
