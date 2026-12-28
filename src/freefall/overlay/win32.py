"""Win32 ctypes helpers for Freefall's overlay windows.

All Win32 calls are safely guarded by ``sys.platform == "win32"`` so this
module can be imported cleanly on macOS, Linux, and headless test runners.
"""

from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"

# Window style indices and extended style flags
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

CLICK_THROUGH_EXSTYLE = (
    WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
)
INTERACTIVE_OVERLAY_EXSTYLE = (
    WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
)

# SetWindowDisplayAffinity constants
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

# DwmGetWindowAttribute constants
DWMWA_EXTENDED_FRAME_BOUNDS = 9

# SetWindowPos constants
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

# Monitor / GetAncestor constants
MONITOR_DEFAULTTONEAREST = 2
GA_ROOT = 2

# DPI awareness context constant (Per-Monitor Aware V2)
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

_dpi_initialized = False

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    try:
        _shcore = ctypes.WinDLL("shcore", use_last_error=True)
    except OSError:
        _shcore = None

    _LRESULT = ctypes.c_ssize_t

    _get_window_long_ptr = getattr(_user32, "GetWindowLongPtrW", None) or _user32.GetWindowLongW
    _set_window_long_ptr = getattr(_user32, "SetWindowLongPtrW", None) or _user32.SetWindowLongW
    _get_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_window_long_ptr.restype = _LRESULT
    _set_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, _LRESULT]
    _set_window_long_ptr.restype = _LRESULT

    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL

    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.SetWindowDisplayAffinity.restype = wintypes.BOOL

    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND

    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND

    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL

    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int

    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int

    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL

    _user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL

    _user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
    _user32.MonitorFromPoint.restype = wintypes.HANDLE

    _user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL

    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _set_dpi_ctx = getattr(_user32, "SetProcessDpiAwarenessContext", None)
    if _set_dpi_ctx is not None:
        _set_dpi_ctx.argtypes = [ctypes.c_void_p]
        _set_dpi_ctx.restype = wintypes.BOOL

    _dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    if _shcore is not None:
        _shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        _shcore.SetProcessDpiAwareness.restype = ctypes.c_long


def ensure_dpi_aware() -> bool:
    """Enable per-monitor DPI awareness v2 (safe to call repeatedly)."""
    global _dpi_initialized
    if not IS_WINDOWS:
        return False
    if _dpi_initialized:
        return True
    try:
        if _set_dpi_ctx is not None and _set_dpi_ctx(
            ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        ):
            _dpi_initialized = True
            return True
    except OSError:
        pass
    if _shcore is not None:
        try:
            # 2 == PROCESS_PER_MONITOR_DPI_AWARE; S_OK (0) or E_ACCESSDENIED (already set)
            hr = _shcore.SetProcessDpiAwareness(2)
            if hr == 0 or hr == -2147024891:  # E_ACCESSDENIED
                _dpi_initialized = True
                return True
        except OSError:
            pass
    _dpi_initialized = True
    return False


def get_hwnd_from_tk(widget) -> int:
    """Return the root Win32 HWND backing a Tkinter Toplevel window."""
    if not IS_WINDOWS or widget is None:
        return 0
    try:
        raw = int(widget.winfo_id())
    except Exception:
        return 0
    if not raw:
        return 0
    root = int(_user32.GetAncestor(wintypes.HWND(raw), GA_ROOT) or 0)
    return root or raw


def _apply_exstyle(hwnd: int, add_flags: int = 0, remove_flags: int = 0) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    handle = wintypes.HWND(int(hwnd))
    current = int(_get_window_long_ptr(handle, GWL_EXSTYLE))
    updated = (current | add_flags) & ~remove_flags
    if updated != current:
        _set_window_long_ptr(handle, GWL_EXSTYLE, updated)
    _user32.SetWindowPos(
        handle,
        wintypes.HWND(HWND_TOPMOST),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )
    return True


def make_click_through(hwnd: int) -> bool:
    """Configure a window as topmost, layered, non-activating, click-through."""
    return _apply_exstyle(hwnd, add_flags=CLICK_THROUGH_EXSTYLE)


def make_interactive_overlay(hwnd: int) -> bool:
    """Configure a window as topmost, layered, non-activating, and clickable."""
    return _apply_exstyle(
        hwnd,
        add_flags=INTERACTIVE_OVERLAY_EXSTYLE,
        remove_flags=WS_EX_TRANSPARENT,
    )


def set_click_through(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT on a layered overlay window."""
    if enabled:
        return _apply_exstyle(hwnd, add_flags=WS_EX_LAYERED | WS_EX_TRANSPARENT)
    return _apply_exstyle(hwnd, add_flags=WS_EX_LAYERED, remove_flags=WS_EX_TRANSPARENT)


def keep_topmost(hwnd: int) -> bool:
    """Re-assert HWND_TOPMOST without activating or moving the window."""
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(
        _user32.SetWindowPos(
            wintypes.HWND(int(hwnd)),
            wintypes.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    )


def set_exclude_from_capture(hwnd: int, excluded: bool) -> bool:
    """Exclude or include an overlay window from screen capture / screenshots."""
    if not IS_WINDOWS or not hwnd:
        return False
    affinity = WDA_EXCLUDEFROMCAPTURE if excluded else WDA_NONE
    try:
        return bool(_user32.SetWindowDisplayAffinity(wintypes.HWND(int(hwnd)), affinity))
    except OSError:
        return False


def get_extended_frame_bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return ``(left, top, right, bottom)`` via DWM extended frame bounds."""
    if not IS_WINDOWS or not hwnd:
        return None
    rect = _RECT()
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(int(hwnd)),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr != 0:
        return None
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


def get_foreground_hwnd() -> int:
    """Return the HWND of the current foreground window (0 if unavailable)."""
    if not IS_WINDOWS:
        return 0
    return int(_user32.GetForegroundWindow() or 0)


def set_foreground_hwnd(hwnd: int) -> bool:
    """Attempt to restore foreground focus to ``hwnd``."""
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.SetForegroundWindow(wintypes.HWND(int(hwnd))))


def get_window_title(hwnd: int) -> str:
    """Return the title text of ``hwnd``, or an empty string."""
    if not IS_WINDOWS or not hwnd:
        return ""
    handle = wintypes.HWND(int(hwnd))
    length = int(_user32.GetWindowTextLengthW(handle))
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    copied = int(_user32.GetWindowTextW(handle, buf, length + 1))
    return buf.value[:copied] if copied > 0 else ""


def get_work_area(x: int = 0, y: int = 0) -> tuple[int, int, int, int]:
    """Return ``(left, top, right, bottom)`` work area of the monitor at ``(x, y)``."""
    if not IS_WINDOWS:
        return (0, 0, 1920, 1080)
    pt = _POINT(int(x), int(y))
    hmon = _user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    if hmon:
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            rc = info.rcWork
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    w = int(_user32.GetSystemMetrics(0)) or 1920
    h = int(_user32.GetSystemMetrics(1)) or 1080
    return (0, 0, w, h)


def get_cursor_pos() -> tuple[int, int]:
    """Return current pointer position ``(x, y)`` in physical pixels."""
    if not IS_WINDOWS:
        return (0, 0)
    pt = _POINT()
    if not _user32.GetCursorPos(ctypes.byref(pt)):
        return (0, 0)
    return (int(pt.x), int(pt.y))


__all__ = [
    "CLICK_THROUGH_EXSTYLE",
    "DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2",
    "DWMWA_EXTENDED_FRAME_BOUNDS",
    "GA_ROOT",
    "GWL_EXSTYLE",
    "HWND_TOPMOST",
    "INTERACTIVE_OVERLAY_EXSTYLE",
    "IS_WINDOWS",
    "MONITOR_DEFAULTTONEAREST",
    "SWP_FRAMECHANGED",
    "SWP_NOACTIVATE",
    "SWP_NOMOVE",
    "SWP_NOSIZE",
    "SWP_NOZORDER",
    "WDA_EXCLUDEFROMCAPTURE",
    "WDA_NONE",
    "WS_EX_LAYERED",
    "WS_EX_NOACTIVATE",
    "WS_EX_TOOLWINDOW",
    "WS_EX_TOPMOST",
    "WS_EX_TRANSPARENT",
    "ensure_dpi_aware",
    "get_cursor_pos",
    "get_extended_frame_bounds",
    "get_foreground_hwnd",
    "get_hwnd_from_tk",
    "get_window_title",
    "get_work_area",
    "keep_topmost",
    "make_click_through",
    "make_interactive_overlay",
    "set_click_through",
    "set_exclude_from_capture",
    "set_foreground_hwnd",
]
