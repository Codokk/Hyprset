#!/usr/bin/env python3
"""Expect/send over a QEMU serial unix socket, one step per invocation:

    serial_expect.py SOCK TIMEOUT PATTERN [SEND]

Reads from SOCK (echoing to stdout) until the regex PATTERN matches the
accumulated tail, then — if given — writes SEND followed by newline.
Exit 0 on match, 1 on timeout. Stateless, so a driver can call it once
per prompt: wait for "login:", send "root"; wait for "#", send a
command; wait for "INSTALL-DONE".
"""

import re
import socket
import sys
import time


def main():
    sock_path, timeout, pattern = sys.argv[1], float(sys.argv[2]), sys.argv[3]
    send = sys.argv[4] if len(sys.argv) > 4 else None

    s = socket.socket(socket.AF_UNIX)
    s.connect(sock_path)
    s.settimeout(1)

    rx = re.compile(pattern)
    buf = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            data = s.recv(4096)
        except TimeoutError:
            data = b""
        if data:
            text = data.decode(errors="replace")
            sys.stdout.write(text)
            sys.stdout.flush()
            buf = (buf + text)[-8192:]
        if rx.search(buf):
            if send is not None:
                time.sleep(0.2)
                s.sendall(send.encode() + b"\n")
            return 0
    print(f"\n--- timeout waiting for {pattern!r} ---", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
