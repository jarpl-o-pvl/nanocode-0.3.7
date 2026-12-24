#!/usr/bin/python3
"""Entry point for the system-wide NanoCode package."""

import sys

sys.path.insert(0, "/usr/lib/nanocode")

from nanocode.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
