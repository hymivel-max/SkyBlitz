"""Zero-dependency Windows overlay subsystem for SkyBlitz.

Provides a click-through HUD/ink canvas, an interactive non-activating status
pill (with action confirmation card), and a transient caption toast built with
Python stdlib ``tkinter`` and ``ctypes``.
"""

from __future__ import annotations

import sys

from .state import (
    BuddyState,
    CaptionState,
    ConfirmState,
    DrawItem,
    OverlaySnapshot,
    OverlayState,
    Ripple,
    TargetIndicator,
)


def is_available() -> bool:
    """Return True if the Windows Tkinter overlay subsystem can be used."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import tkinter  # noqa: F401

        return hasattr(ctypes, "windll") and hasattr(ctypes.windll, "user32")
    except Exception:
        return False


def __getattr__(name: str):
    if name == "WindowsOverlay":
        from .hud import WindowsOverlay

        return WindowsOverlay
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BuddyState",
    "CaptionState",
    "ConfirmState",
    "DrawItem",
    "OverlaySnapshot",
    "OverlayState",
    "Ripple",
    "TargetIndicator",
    "WindowsOverlay",
    "is_available",
]
