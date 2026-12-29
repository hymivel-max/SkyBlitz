"""Unified CLI & GUI entrypoint for `skyblitz`."""

from __future__ import annotations

import sys

from freefall.cli import build_parser, main as cli_main


def entry(argv: list[str] | None = None) -> int:
    """Launch the GUI when invoked bare, or dispatch `skyblitz <command>`."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        from freefall.gui import main as gui_main

        return int(gui_main() or 0)
    return int(cli_main(args) or 0)


def main(argv: list[str] | None = None) -> int:
    return int(cli_main(argv) or 0)


__all__ = ["build_parser", "entry", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
