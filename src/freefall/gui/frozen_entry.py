"""Standalone frozen entry point for SkyBlitz (Windows .exe).

Dispatches both the desktop GUI (default) and child brain server subprocesses
(``--brain-serve serve ...``) from a single standalone executable without
requiring an external Python interpreter.
"""

from __future__ import annotations

import io
import multiprocessing
import os
import sys


def _ensure_std_streams() -> None:
    """Windowed PyInstaller binaries set sys.stdout/stderr to None when not piped."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = io.StringIO()


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    _ensure_std_streams()
    args = list(sys.argv[1:] if argv is None else argv)

    if args and args[0] in ("--brain-serve", "--cli"):
        from freefall.cli import main as cli_main

        return int(cli_main(args[1:]) or 0)

    from freefall.gui import main as gui_main

    return int(gui_main() or 0)


if __name__ == "__main__":
    raise SystemExit(main())
