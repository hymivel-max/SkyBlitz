"""Standalone frozen entry point for SkyBlitz (Windows .exe).

Dispatches the desktop GUI (default), direct ``skyblitz`` CLI commands
(``SkyBlitz.exe run ...``, ``SkyBlitz.exe doctor``, ``SkyBlitz.exe serve ...``),
and child brain server subprocesses (``--brain-serve serve ...``) from a single
standalone executable without requiring an external Python interpreter.
"""

from __future__ import annotations

import importlib
import io
import multiprocessing
import os
import sys

_CLI_COMMANDS = frozenset(
    {
        "run",
        "doctor",
        "models",
        "replay",
        "bench",
        "serve",
        "speech-model",
        "mcp",
        "update",
        "notes",
        "gui",
        "-h",
        "--help",
        "--version",
    }
)


def _attach_parent_console_if_needed() -> None:
    """Attach to parent terminal stdout/stderr when running CLI commands from a GUI exe."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        if kernel32.AttachConsole(-1):
            for fd_name, con_name, mode in (("stdout", "CONOUT$", "w"), ("stderr", "CONOUT$", "w")):
                cur = getattr(sys, fd_name, None)
                if cur is None or isinstance(cur, io.StringIO):
                    setattr(sys, fd_name, open(con_name, mode, encoding="utf-8", errors="replace", buffering=1))  # noqa: SIM115
    except Exception:
        pass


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

    if args and args[0] == "--probe-import":
        _attach_parent_console_if_needed()
        for mod in args[1:]:
            importlib.import_module(mod)
            print(f"OK:{mod}", flush=True)
        return 0

    if args and args[0] in ("--brain-serve", "--cli"):
        if args[0] == "--cli":
            _attach_parent_console_if_needed()
        from freefall.cli import main as cli_main

        return int(cli_main(args[1:]) or 0)

    if args and args[0] in _CLI_COMMANDS and args[0] != "gui":
        _attach_parent_console_if_needed()
        from freefall.cli import main as cli_main

        return int(cli_main(args) or 0)

    from freefall.gui import main as gui_main

    return int(gui_main() or 0)


if __name__ == "__main__":
    raise SystemExit(main())
