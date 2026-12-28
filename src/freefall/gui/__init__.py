"""Freefall Windows Desktop GUI package (PySide6 60 FPS primary, Tkinter fallback)."""

from __future__ import annotations

import importlib.util
import os
from typing import Any

from .app_window import FreefallApp


def _use_qt() -> bool:
    forced = os.environ.get("FREEFALL_GUI_BACKEND", "").strip().lower()
    if forced in ("tk", "tkinter"):
        return False
    if forced in ("qt", "pyside6"):
        return True
    try:
        return importlib.util.find_spec("PySide6") is not None
    except Exception:
        return False


def launch_gui() -> int:
    """Launch Freefall's animated PySide6 Windows GUI (or Tkinter fallback)."""
    if _use_qt():
        from .qt_app import launch_qt_gui

        return launch_qt_gui()
    from .app_window import launch_gui as _launch_tk

    return _launch_tk()


def main() -> int:
    return launch_gui()


def __getattr__(name: str) -> Any:
    if name in ("QtFreefallApp", "QtSettingsDialog"):
        from . import qt_app

        return getattr(qt_app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["FreefallApp", "QtFreefallApp", "QtSettingsDialog", "launch_gui", "main"]
