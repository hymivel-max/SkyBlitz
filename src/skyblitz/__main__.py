"""Module entrypoint for `python -m skyblitz`."""

from __future__ import annotations

from .cli import entry

if __name__ == "__main__":
    raise SystemExit(entry())
