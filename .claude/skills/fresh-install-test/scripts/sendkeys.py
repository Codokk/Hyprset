#!/usr/bin/env python3
"""Type text into a guest's console via QEMU monitor sendkey:

    sendkeys.py MONITOR_SOCK "text to type"

A trailing newline is always sent (ret); use it for one shell command per
call. Covers the printable ASCII the guest install commands need.
"""

import socket
import sys
import time

SPECIAL = {
    " ": "spc", "-": "minus", "=": "equal", "[": "bracket_left",
    "]": "bracket_right", ";": "semicolon", "'": "apostrophe",
    "`": "grave_accent", "\\": "backslash", ",": "comma", ".": "dot",
    "/": "slash",
}
SHIFTED = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
    "&": "7", "*": "8", "(": "9", ")": "0", "_": "minus", "+": "equal",
    "{": "bracket_left", "}": "bracket_right", ":": "semicolon",
    '"': "apostrophe", "~": "grave_accent", "|": "backslash",
    "<": "comma", ">": "dot", "?": "slash",
}


def keys_for(ch: str) -> str:
    if ch.isalpha():
        return f"shift-{ch.lower()}" if ch.isupper() else ch
    if ch.isdigit():
        return ch
    if ch in SPECIAL:
        return SPECIAL[ch]
    if ch in SHIFTED:
        return f"shift-{SHIFTED[ch]}"
    raise ValueError(f"no sendkey mapping for {ch!r}")


def main():
    sock_path, text = sys.argv[1], sys.argv[2]
    s = socket.socket(socket.AF_UNIX)
    s.connect(sock_path)
    s.settimeout(1)
    time.sleep(0.1)
    try:
        s.recv(4096)  # banner
    except TimeoutError:
        pass

    def send(cmd):
        s.sendall((cmd + "\n").encode())
        time.sleep(0.04)
        try:
            s.recv(4096)
        except TimeoutError:
            pass

    for ch in text:
        send(f"sendkey {keys_for(ch)}")
    send("sendkey ret")


if __name__ == "__main__":
    main()
