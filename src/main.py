#!/usr/bin/env python3
"""Hyprset - A simple GUI for Hyprland configuration.

No arguments launches the app; `hyprset theme ...` subcommands talk to the
running app over IPC (or act locally) — see hyprset/cli.py.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hyprset.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
