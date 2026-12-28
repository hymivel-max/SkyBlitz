"""SkyBlitz dark-first design tokens and Win32 visual helpers.

Palette mirrors macOS ``app/Sources/FreefallClient/UI/Theme.swift``.
Zero external dependencies: stdlib ``tkinter``/``ttk`` + ``ctypes`` on Windows.
"""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


class Palette:
    """Core SkyBlitz color tokens (dark-first modern slate)."""

    # Brand & semantic accents (matching Theme.swift)
    CANOPY = "#FF6233"
    CANOPY_HI = "#FF8F61"
    CANOPY_DEEP = "#E34A1C"
    CANOPY_SOFT = "#331D16"

    SKY = "#5E9BFF"
    SKY_SOFT = "#182438"

    HOLD = "#F2A600"
    HOLD_DEEP = "#D48A00"
    HOLD_SOFT = "#2F240D"

    CUTAWAY = "#E3365A"
    CUTAWAY_SOFT = "#33151E"

    LANDED = "#1FA971"
    LANDED_SOFT = "#122B22"

    # Deep slate surfaces
    BG = "#111318"
    SURFACE = "#1A1D24"
    SURFACE_ELEV = "#242833"
    SURFACE_INPUT = "#151820"
    SURFACE_HOVER = "#2B303D"

    # Subtle borders
    BORDER = "#2B303C"
    BORDER_STRONG = "#3C4252"

    # Typography inks
    INK = "#F3F4F7"
    INK2 = "#A4A9B5"
    INK3 = "#6D7380"

    # Overlay
    OVERLAY_BG = "#161922"
    OVERLAY_BORDER = "#353B4A"


# BuddyState -> (dot_color, bg_tint, label_text)
BUDDY_STATES: dict[str, tuple[str, str, str]] = {
    "idle": (Palette.LANDED, Palette.LANDED_SOFT, "Ready"),
    "ready": (Palette.LANDED, Palette.LANDED_SOFT, "Ready"),
    "connecting": (Palette.SKY, Palette.SKY_SOFT, "Connecting"),
    "listening": (Palette.SKY, Palette.SKY_SOFT, "Listening"),
    "thinking": (Palette.CANOPY_HI, Palette.CANOPY_SOFT, "Thinking"),
    "working": (Palette.CANOPY, Palette.CANOPY_SOFT, "Working"),
    "waiting": (Palette.HOLD, Palette.HOLD_SOFT, "Waiting"),
    "paused": (Palette.HOLD, Palette.HOLD_SOFT, "Paused"),
    "done": (Palette.LANDED, Palette.LANDED_SOFT, "Done"),
    "error": (Palette.CUTAWAY, Palette.CUTAWAY_SOFT, "Error"),
    "offline": (Palette.INK3, Palette.SURFACE_ELEV, "Offline"),
}


def buddy_state_from_label(label: str | None) -> str:
    """Map protocol ``computer.label.updated`` labels to BuddyState keys."""
    if not label:
        return "idle"
    norm = label.strip().lower()
    mapping = {
        "listening": "listening",
        "thinking": "thinking",
        "working": "working",
        "waiting for you": "waiting",
        "waiting": "waiting",
        "paused": "paused",
        "error": "error",
        "done": "done",
        "idle": "idle",
        "ready": "ready",
        "offline": "offline",
        "connecting": "connecting",
    }
    return mapping.get(norm, "idle")


def buddy_style(state: str) -> tuple[str, str, str]:
    """Return ``(accent_hex, pill_bg_hex, display_word)`` for a BuddyState key."""
    return BUDDY_STATES.get(state, BUDDY_STATES["idle"])


def pick_font_family(root: tk.Misc, preferred: tuple[str, ...], fallback: str) -> str:
    """Return the first installed font family from ``preferred``."""
    try:
        available = {f.lower(): f for f in tkfont.families(root)}
        for name in preferred:
            match = available.get(name.lower())
            if match:
                return match
    except Exception:
        pass
    return fallback


class Fonts:
    """Resolved Tk font specs for the running system."""

    def __init__(self, root: tk.Misc) -> None:
        ui = pick_font_family(root, ("Segoe UI Variable Text", "Segoe UI", "Helvetica Neue", "Arial"), "TkDefaultFont")
        ui_semi = pick_font_family(root, ("Segoe UI Semibold", "Segoe UI", "Helvetica Neue", "Arial"), ui)
        mono = pick_font_family(root, ("Cascadia Mono", "Consolas", "Courier New"), "TkFixedFont")
        self.ui = ui
        self.ui_semi = ui_semi
        self.mono_name = mono

        self.title = (ui_semi, 13, "bold")
        self.heading = (ui_semi, 11, "bold")
        self.body = (ui, 10)
        self.body_med = (ui_semi, 10)
        self.body_bold = (ui_semi, 10, "bold")
        self.small = (ui, 9)
        self.small_bold = (ui_semi, 9, "bold")
        self.caption = (ui, 8)
        self.mono = (mono, 9)
        self.mono_small = (mono, 8)
        self.badge = (ui_semi, 8, "bold")


def apply_ttk_theme(root: tk.Misc, fonts: Fonts) -> ttk.Style:
    """Apply SkyBlitz's dark-first ttk theme using the built-in ``clam`` base."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.configure(bg=Palette.BG)  # type: ignore[call-arg]

    # Base containers & labels
    style.configure(".", background=Palette.BG, foreground=Palette.INK, font=fonts.body, bordercolor=Palette.BORDER)
    style.configure("TFrame", background=Palette.BG)
    style.configure("Surface.TFrame", background=Palette.SURFACE)
    style.configure("Elev.TFrame", background=Palette.SURFACE_ELEV)

    style.configure("TLabel", background=Palette.BG, foreground=Palette.INK, font=fonts.body)
    style.configure("Surface.TLabel", background=Palette.SURFACE, foreground=Palette.INK, font=fonts.body)
    style.configure("SurfaceMuted.TLabel", background=Palette.SURFACE, foreground=Palette.INK2, font=fonts.small)
    style.configure("Muted.TLabel", background=Palette.BG, foreground=Palette.INK2, font=fonts.small)
    style.configure("Heading.TLabel", background=Palette.SURFACE, foreground=Palette.INK, font=fonts.heading)

    # Primary Canopy Button
    style.configure(
        "Canopy.TButton",
        background=Palette.CANOPY,
        foreground="#FFFFFF",
        font=fonts.body_bold,
        borderwidth=0,
        focusthickness=0,
        padding=(14, 7),
    )
    style.map(
        "Canopy.TButton",
        background=[("disabled", Palette.SURFACE_ELEV), ("pressed", Palette.CANOPY_DEEP), ("active", Palette.CANOPY_HI)],
        foreground=[("disabled", Palette.INK3)],
    )

    # Secondary Ghost/Slate Button
    style.configure(
        "Slate.TButton",
        background=Palette.SURFACE_ELEV,
        foreground=Palette.INK,
        font=fonts.small_bold,
        bordercolor=Palette.BORDER_STRONG,
        borderwidth=1,
        focusthickness=0,
        padding=(10, 5),
    )
    style.map(
        "Slate.TButton",
        background=[("disabled", Palette.SURFACE), ("pressed", Palette.SURFACE), ("active", Palette.SURFACE_HOVER)],
        foreground=[("disabled", Palette.INK3)],
    )

    # Danger Button
    style.configure(
        "Danger.TButton",
        background=Palette.CUTAWAY,
        foreground="#FFFFFF",
        font=fonts.small_bold,
        borderwidth=0,
        focusthickness=0,
        padding=(12, 6),
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", Palette.SURFACE_ELEV), ("active", "#FF4F73")],
        foreground=[("disabled", Palette.INK3)],
    )

    # Success Button
    style.configure(
        "Landed.TButton",
        background=Palette.LANDED,
        foreground="#FFFFFF",
        font=fonts.small_bold,
        borderwidth=0,
        focusthickness=0,
        padding=(12, 6),
    )
    style.map(
        "Landed.TButton",
        background=[("disabled", Palette.SURFACE_ELEV), ("active", "#2AC484")],
        foreground=[("disabled", Palette.INK3)],
    )

    # Inputs
    style.configure(
        "TEntry",
        fieldbackground=Palette.SURFACE_INPUT,
        foreground=Palette.INK,
        insertcolor=Palette.INK,
        bordercolor=Palette.BORDER_STRONG,
        lightcolor=Palette.BORDER_STRONG,
        darkcolor=Palette.BORDER_STRONG,
        padding=(8, 5),
    )
    style.configure(
        "TCombobox",
        fieldbackground=Palette.SURFACE_INPUT,
        background=Palette.SURFACE_ELEV,
        foreground=Palette.INK,
        arrowcolor=Palette.INK2,
        bordercolor=Palette.BORDER_STRONG,
        padding=(6, 4),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", Palette.SURFACE_INPUT)],
        foreground=[("readonly", Palette.INK)],
        background=[("active", Palette.SURFACE_HOVER)],
        selectbackground=[("readonly", Palette.SURFACE_INPUT)],
        selectforeground=[("readonly", Palette.INK)],
    )

    # Checkbutton
    style.configure(
        "TCheckbutton",
        background=Palette.SURFACE,
        foreground=Palette.INK,
        indicatorcolor=Palette.SURFACE_INPUT,
        indicatorrelief="flat",
        font=fonts.body,
        padding=(2, 3),
    )
    style.map(
        "TCheckbutton",
        background=[("active", Palette.SURFACE)],
        indicatorcolor=[("selected", Palette.CANOPY), ("active", Palette.SURFACE_HOVER)],
        foreground=[("disabled", Palette.INK3)],
    )

    # Notebook
    style.configure(
        "TNotebook",
        background=Palette.BG,
        borderwidth=0,
        tabmargins=(0, 0, 0, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=Palette.SURFACE,
        foreground=Palette.INK2,
        font=fonts.small_bold,
        padding=(14, 7),
        borderwidth=0,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", Palette.SURFACE_ELEV), ("active", Palette.SURFACE_HOVER)],
        foreground=[("selected", Palette.INK), ("active", Palette.INK)],
    )

    # Scrollbar
    style.configure(
        "Dark.Vertical.TScrollbar",
        background=Palette.SURFACE_ELEV,
        troughcolor=Palette.SURFACE,
        bordercolor=Palette.SURFACE,
        arrowcolor=Palette.INK3,
        relief="flat",
    )
    style.map("Dark.Vertical.TScrollbar", background=[("active", Palette.BORDER_STRONG)])

    # Treeview (for diagnostics / history)
    style.configure(
        "Dark.Treeview",
        background=Palette.SURFACE_INPUT,
        fieldbackground=Palette.SURFACE_INPUT,
        foreground=Palette.INK,
        rowheight=24,
        borderwidth=0,
        font=fonts.small,
    )
    style.configure(
        "Dark.Treeview.Heading",
        background=Palette.SURFACE_ELEV,
        foreground=Palette.INK2,
        font=fonts.small_bold,
        borderwidth=0,
        padding=(6, 4),
    )
    style.map(
        "Dark.Treeview",
        background=[("selected", Palette.CANOPY_SOFT)],
        foreground=[("selected", Palette.INK)],
    )

    return style


# ------------------------------------------------------------ Win32 helpers

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
GW_OWNER = 4
GA_ROOT = 2


def enable_dpi_awareness() -> None:
    """Opt into per-monitor v2 DPI awareness on Windows before creating Tk root."""
    if sys.platform != "win32":
        return
    try:
        from .._win32 import ensure_dpi_aware

        ensure_dpi_aware()
        return
    except Exception:
        pass
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                import ctypes

                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def widget_hwnd(widget: tk.Misc) -> int | None:
    """Return the top-level Win32 HWND for a Tk window widget, or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        wid = int(widget.winfo_id())
        user32 = ctypes.windll.user32
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        root_hwnd = user32.GetAncestor(ctypes.c_void_p(wid), GA_ROOT)
        return int(root_hwnd or wid)
    except Exception:
        return None


def set_window_dark_titlebar(widget: tk.Misc) -> bool:
    """Ask Windows DWM to paint a dark title bar matching SkyBlitz's palette."""
    if sys.platform != "win32":
        return False
    hwnd = widget_hwnd(widget)
    if not hwnd:
        return False
    try:
        import ctypes

        val = ctypes.c_int(1)
        dwmapi = ctypes.windll.dwmapi
        res = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(val),
            ctypes.sizeof(val),
        )
        return res == 0
    except Exception:
        return False


def set_exclude_from_capture(widget: tk.Misc, exclude: bool) -> bool:
    """Hide or show a window in screen captures (``WDA_EXCLUDEFROMCAPTURE``)."""
    if sys.platform != "win32":
        return False
    hwnd = widget_hwnd(widget)
    if not hwnd:
        return False
    try:
        import ctypes

        affinity = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        user32 = ctypes.windll.user32
        user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.SetWindowDisplayAffinity.restype = ctypes.c_int
        return bool(user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), affinity))
    except Exception:
        return False


def get_foreground_hwnd() -> int | None:
    """Return the currently active foreground window handle on Windows."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        hwnd = user32.GetForegroundWindow()
        return int(hwnd) if hwnd else None
    except Exception:
        return None


def restore_foreground_hwnd(hwnd: int | None) -> bool:
    """Bring ``hwnd`` back to the foreground before Drive commands run."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.IsWindow.argtypes = [ctypes.c_void_p]
        user32.IsWindow.restype = ctypes.c_int
        if not user32.IsWindow(ctypes.c_void_p(hwnd)):
            return False
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_int
        return bool(user32.SetForegroundWindow(ctypes.c_void_p(hwnd)))
    except Exception:
        return False
