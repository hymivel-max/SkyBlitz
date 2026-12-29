"""Desktop GUI launcher for `python -m skyblitz.gui`."""

from __future__ import annotations

from freefall.gui import launch_gui, main

__all__ = ["launch_gui", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
