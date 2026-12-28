#!/usr/bin/env python3
"""Start any command with the same compute policy as Mantle Bloom.

    bin/with_threads.py --threads 4 backend/.venv/bin/python bin/debug/profile_phases.py --scenarios step --steps 1

The target runs in a fresh process so even scripts importing NumPy first see
the requested settings. All arguments after the command go to that command.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import thread_options  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    thread_options.add_option(parser)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    thread_options.apply_option(parser, args)
    if not args.command:
        parser.error("Supply a command to run")
    os.execvp(args.command[0], args.command)


if __name__ == "__main__":
    main()
