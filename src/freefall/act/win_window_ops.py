"""Unified Win32 window, foreground focus, typing-readiness, and modifier safety ops.

Consolidates cached ``user32`` / ``kernel32`` / ``dwmapi`` ctypes calls so
GUI and Brain execution paths can:
- Detect DWM-cloaked UWP/virtual-desktop windows reliably.
- Wait for newly launched GUI apps (Notepad, Brave, Chrome, etc.) to create a
  real visible top-level HWND and finish input-idle initialization before typing.
- Restore and verify foreground focus without failing silently on Windows
  foreground-lock restrictions or hanging on unresponsive windows.
- Release logically stuck modifier keys before injecting Unicode keystrokes.
"""

from __future__ import annotations

import ctypes
import functools
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Iterable

from .._win32 import OUR_TAG

SW_RESTORE = 9
WM_NULL = 0x0000
SMTO_ABORTIFHUNG = 0x0002
DWMWA_CLOAKED = 14
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
ASFW_ANY = 0xFFFFFFFF
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001

_MODIFIER_VKS: tuple[tuple[int, bool], ...] = (
    (0x11, False),  # VK_CONTROL
    (0xA2, False),  # VK_LCONTROL
    (0xA3, True),   # VK_RCONTROL
    (0x12, False),  # VK_MENU (Alt)
    (0xA4, False),  # VK_LMENU
    (0xA5, True),   # VK_RMENU
    (0x10, False),  # VK_SHIFT
    (0xA0, False),  # VK_LSHIFT
    (0xA1, False),  # VK_RSHIFT
    (0x5B, True),   # VK_LWIN
    (0x5C, True),   # VK_RWIN
)


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


@functools.cache
def _win32_libs() -> tuple[Any, Any, Any] | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        dwmapi = None

    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindowAsync.restype = wintypes.BOOL
    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    user32.AllowSetForegroundWindow.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    user32.WaitForInputIdle.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    user32.WaitForInputIdle.restype = wintypes.DWORD

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    return user32, kernel32, dwmapi


from typing import Any  # noqa: E402


def get_foreground_hwnd() -> int | None:
    libs = _win32_libs()
    if libs is None:
        return None
    user32, _k32, _dwm = libs
    hwnd = user32.GetForegroundWindow()
    return int(hwnd) if hwnd else None


def get_hwnd_pid(hwnd: int) -> int | None:
    libs = _win32_libs()
    if libs is None or not hwnd:
        return None
    user32, _k32, _dwm = libs
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value) if pid.value else None


def get_pid_exe(pid: int) -> str | None:
    libs = _win32_libs()
    if libs is None or not pid:
        return None
    _u32, kernel32, _dwm = libs
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not hproc:
        return None
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
    finally:
        kernel32.CloseHandle(hproc)
    return None


def get_hwnd_exe(hwnd: int) -> str | None:
    pid = get_hwnd_pid(hwnd)
    return get_pid_exe(pid) if pid else None


def is_window_cloaked(hwnd: int) -> bool:
    libs = _win32_libs()
    if libs is None or not hwnd:
        return False
    _u32, _k32, dwmapi = libs
    if dwmapi is None:
        return False
    cloaked = wintypes.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return hr == 0 and bool(cloaked.value)


def is_window_visible_uncloaked(hwnd: int) -> bool:
    libs = _win32_libs()
    if libs is None or not hwnd:
        return False
    user32, _k32, _dwm = libs
    if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
        return False
    if is_window_cloaked(hwnd):
        return False
    ex = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
    if ex & WS_EX_TOOLWINDOW:
        return False
    rc = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        return False
    return (rc.right - rc.left) > 20 and (rc.bottom - rc.top) > 20


def find_app_windows(
    *,
    pid: int | None = None,
    exe: str | None = None,
    exclude_hwnds: Iterable[int] = (),
) -> list[int]:
    """Return uncloaked visible top-level HWNDs matching ``pid`` or ``exe``."""
    libs = _win32_libs()
    if libs is None:
        return []
    user32, _k32, _dwm = libs
    excluded = {int(h) for h in exclude_hwnds if h}
    want_exe = (exe or "").strip().lower()
    if want_exe and not want_exe.endswith(".exe"):
        want_exe = f"{want_exe}.exe"

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    matches: list[int] = []

    def _cb(hwnd: int, _lp: int) -> bool:
        ih = int(hwnd)
        if ih in excluded or not is_window_visible_uncloaked(ih):
            return True
        wpid = get_hwnd_pid(ih)
        if not wpid:
            return True
        if pid is not None and wpid == int(pid):
            matches.append(ih)
            return True
        if want_exe:
            wexe = get_pid_exe(wpid)
            if wexe == want_exe:
                matches.append(ih)
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)
    return matches


def is_focus_ready_for_typing(fg_hwnd: int | None = None, *, exclude_hwnds: Iterable[int] = ()) -> tuple[bool, str]:
    """Return ``(ready, reason)`` checking foreground exists, isn't self, and has focus."""
    libs = _win32_libs()
    if libs is None:
        return True, "non_win32"
    user32, _k32, _dwm = libs
    fg = int(fg_hwnd or get_foreground_hwnd() or 0)
    if not fg or not user32.IsWindow(fg):
        return False, "no_foreground_window"
    if fg in {int(h) for h in exclude_hwnds if h}:
        return False, "self_focused"
    tid = int(user32.GetWindowThreadProcessId(fg, None))
    if not tid:
        return False, "no_foreground_thread"
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    if user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        if not info.hwndFocus and not info.hwndActive:
            return False, "no_focused_field"
    return True, "ok"


def smart_focus_window(
    hwnd: int | None,
    *,
    exclude_hwnds: Iterable[int] = (),
    wait_s: float = 0.45,
) -> bool:
    """Safely un-minimize, attach thread input, focus ``hwnd``, and verify."""
    libs = _win32_libs()
    if libs is None or not hwnd:
        return False
    ih = int(hwnd)
    if ih in {int(h) for h in exclude_hwnds if h}:
        return False
    user32, kernel32, _dwm = libs
    if not user32.IsWindow(ih):
        return False
    if get_foreground_hwnd() == ih:
        return True

    # Ping first so a hung window never blocks AttachThreadInput/SetForegroundWindow
    res = ctypes.c_size_t(0)
    alive = user32.SendMessageTimeoutW(ih, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, 150, ctypes.byref(res))
    if not alive:
        return False

    if user32.IsIconic(ih):
        user32.ShowWindowAsync(ih, SW_RESTORE)
        time.sleep(0.04)

    user32.AllowSetForegroundWindow(ASFW_ANY)
    me_tid = int(kernel32.GetCurrentThreadId())
    fg = get_foreground_hwnd()
    fg_tid = int(user32.GetWindowThreadProcessId(fg, None)) if fg else 0
    tgt_tid = int(user32.GetWindowThreadProcessId(ih, None))

    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != me_tid:
            attached_fg = bool(user32.AttachThreadInput(me_tid, fg_tid, True))
        if tgt_tid and tgt_tid != me_tid and tgt_tid != fg_tid:
            attached_tgt = bool(user32.AttachThreadInput(me_tid, tgt_tid, True))
        user32.BringWindowToTop(ih)
        user32.SetForegroundWindow(ih)
    finally:
        if attached_tgt:
            user32.AttachThreadInput(me_tid, tgt_tid, False)
        if attached_fg:
            user32.AttachThreadInput(me_tid, fg_tid, False)

    deadline = time.monotonic() + max(0.05, wait_s)
    while time.monotonic() < deadline:
        if get_foreground_hwnd() == ih:
            return True
        time.sleep(0.02)
        user32.SetForegroundWindow(ih)
    return get_foreground_hwnd() == ih


def wait_for_app_window(
    *,
    pid: int | None = None,
    exe: str | None = None,
    exclude_hwnds: Iterable[int] = (),
    baseline_hwnds: Iterable[int] = (),
    timeout_s: float = 2.8,
    abort_check: Callable[[], bool] | None = None,
) -> int | None:
    """Wait for a launched GUI app to open a visible uncloaked window and focus it."""
    libs = _win32_libs()
    if libs is None:
        return None
    user32, kernel32, _dwm = libs
    baseline = {int(h) for h in baseline_hwnds if h}

    if pid:
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if hproc:
            try:
                user32.WaitForInputIdle(hproc, 800)
            except Exception:
                pass
            finally:
                kernel32.CloseHandle(hproc)

    deadline = time.monotonic() + max(0.1, timeout_s)
    while time.monotonic() < deadline:
        if abort_check is not None and abort_check():
            return None
        wins = find_app_windows(pid=pid, exe=exe, exclude_hwnds=exclude_hwnds)
        fresh = [h for h in wins if h not in baseline]
        chosen = fresh[0] if fresh else (wins[0] if wins else None)
        if chosen is not None:
            smart_focus_window(chosen, exclude_hwnds=exclude_hwnds, wait_s=0.35)
            if get_foreground_hwnd() == chosen:
                ready, _reason = is_focus_ready_for_typing(chosen, exclude_hwnds=exclude_hwnds)
                if ready:
                    return chosen
                time.sleep(0.04)
                return chosen
        time.sleep(0.03)
    return None


def release_stuck_modifiers() -> int:
    """Release any physically/logically stuck Ctrl/Alt/Shift/Win modifiers before typing."""
    libs = _win32_libs()
    if libs is None:
        return 0
    user32, _k32, _dwm = libs
    inputs: list[_INPUT] = []
    for vk, ext in _MODIFIER_VKS:
        if user32.GetAsyncKeyState(vk) & 0x8000:
            flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if ext else 0)
            inp = _INPUT(type=INPUT_KEYBOARD)
            inp.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=OUR_TAG)
            inputs.append(inp)
    if not inputs:
        return 0
    arr = (_INPUT * len(inputs))(*inputs)
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)))


__all__ = [
    "find_app_windows",
    "get_foreground_hwnd",
    "get_hwnd_exe",
    "get_hwnd_pid",
    "get_pid_exe",
    "is_focus_ready_for_typing",
    "is_window_cloaked",
    "is_window_visible_uncloaked",
    "release_stuck_modifiers",
    "smart_focus_window",
    "wait_for_app_window",
]
