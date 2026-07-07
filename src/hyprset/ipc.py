"""hyprctl-style IPC for Hyprset.

The running app listens on a unix socket in $XDG_RUNTIME_DIR; clients
(`hyprset theme ...`) send one newline-terminated text command per
connection and read the reply until EOF — same shape as Hyprland's own
.socket.sock. The command vocabulary lives in dispatch(), which is also
what the CLI runs locally when no app is up, so both paths behave
identically.

GTK-free: the server is plain sockets + threads; the app hands work back
to the GTK loop itself where needed (it currently doesn't need to — the
window's .active-theme file monitor already picks up switches).
"""

import os
import socket
import threading

from .confs import active_theme
from .paths import list_themes
from . import switcher


def socket_path() -> str:
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run, "hyprset.sock")


def dispatch(parts: list) -> str:
    """Execute one command; returns the reply text. Errors come back as
    'error: ...' rather than raising, so socket and CLI callers can share
    the exit-code convention."""
    if parts[:2] == ["theme", "switch"] and len(parts) == 3:
        try:
            switcher.switch(parts[2])
            return "ok"
        except switcher.SwitchError as e:
            return f"error: {e}"
    if parts == ["theme", "list"]:
        return "\n".join(list_themes())
    if parts == ["theme", "active"]:
        return active_theme()
    if parts == ["ping"]:
        return "pong"
    return f"error: unknown command: {' '.join(parts)}"


def request(msg: str, timeout: float = 30.0):
    """Send one command to a running app; None when no app is listening
    (missing socket, stale socket, timeout) so callers can fall back to
    dispatch()ing locally."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(socket_path())
            s.sendall(msg.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = s.recv(4096)
                if not data:
                    break
                chunks.append(data)
        return b"".join(chunks).decode().rstrip("\n")
    except OSError:
        return None


class Server:
    """Accept loop on a daemon thread; one command per connection.
    Stale sockets from a crashed app are unlinked on start."""

    def __init__(self, handler=dispatch):
        self.handler = handler
        self.sock = None

    def start(self):
        path = socket_path()
        try:
            if os.path.exists(path):
                os.unlink(path)
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(path)
            self.sock.listen(4)
        except OSError:
            self.sock = None
            return
        threading.Thread(target=self._accept_loop, daemon=True,
                         name="hyprset-ipc").start()

    def _accept_loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return  # stop() closed the socket
            threading.Thread(target=self._serve, args=(conn,),
                             daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                conn.settimeout(10)
                buf = b""
                while b"\n" not in buf:
                    data = conn.recv(4096)
                    if not data:
                        break
                    buf += data
                parts = buf.decode().strip().split()
                if not parts:
                    return
                reply = self.handler(parts)
                conn.sendall(reply.encode() + b"\n")
            except OSError:
                pass

    def stop(self):
        if self.sock is not None:
            try:
                self.sock.close()
                os.unlink(socket_path())
            except OSError:
                pass
            self.sock = None
