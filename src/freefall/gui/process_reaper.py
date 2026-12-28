"""Fast Win32 process-tree & multi-process browser lifecycle reaper.

Provides reliable targeted termination of background or windowed apps (such as
Brave, Chrome, Edge, Firefox, Notepad, etc.) even when another fullscreen app is
active in front—without touching foreground focus or physical cursor, and with
strict ancestor, self, and OS protection.
"""

from __future__ import annotations

import ctypes
import functools
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_TERMINATE = 0x0001
SYNCHRONIZE = 0x00100000
WM_CLOSE = 0x0010

# Multi-process browsers keep GPU/renderer/crashpad helper processes alive after
# closing the visible frame, so remaining child PIDs must be reaped cleanly.
BROWSER_MULTI_PROC_EXES: frozenset[str] = frozenset(
    {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe"}
)


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


@dataclass(frozen=True)
class ReapResult:
    found: int
    stopped: int
    remaining: int
    protected: bool
    pids: tuple[int, ...]
    detail: str = ""


@functools.cache
def _libs():
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    return kernel32, user32


def fast_process_table() -> list[tuple[int, int, str]]:
    """Return ``[(pid, parent_pid, exe_lower)]`` in ~2-4 ms without VM_READ."""
    libs = _libs()
    if libs is None:
        return []
    kernel32, _u32 = libs
    INVALID = wintypes.HANDLE(-1).value
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID:
        return []
    rows: list[tuple[int, int, str]] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = bool(kernel32.Process32FirstW(snap, ctypes.byref(entry)))
        while ok:
            rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), str(entry.szExeFile or "").lower()))
            ok = bool(kernel32.Process32NextW(snap, ctypes.byref(entry)))
    finally:
        kernel32.CloseHandle(snap)
    return rows


def ancestor_pids(table: list[tuple[int, int, str]] | None = None, seed_pid: int | None = None) -> set[int]:
    """Return ancestor PIDs of ``seed_pid`` (current process) so hosts stay protected."""
    rows = table if table is not None else fast_process_table()
    ppid_map = {pid: ppid for pid, ppid, _exe in rows}
    cur = int(seed_pid or os.getpid())
    ancestors: set[int] = {cur}
    for _ in range(32):
        parent = ppid_map.get(cur)
        if not parent or parent in ancestors or parent <= 4:
            break
        ancestors.add(parent)
        cur = parent
    return ancestors


def expand_process_tree(seed_pids: set[int], table: list[tuple[int, int, str]]) -> set[int]:
    """Collect ``seed_pids`` plus all descendant PIDs in ``table``."""
    children_map: dict[int, list[int]] = {}
    for pid, ppid, _exe in table:
        children_map.setdefault(ppid, []).append(pid)
    tree = set(seed_pids)
    queue = list(seed_pids)
    while queue:
        cur = queue.pop()
        for ch in children_map.get(cur, ()):
            if ch not in tree:
                tree.add(ch)
                queue.append(ch)
    return tree


def reap_target_processes(
    *,
    target_exes: set[str] = set(),
    target_pids: set[int] = set(),
    protected_pids_fn: Callable[[], set[int]],
    is_protected_name_fn: Callable[[str], bool],
    windows_provider: Callable[[], list],
    force: bool = False,
    silent: bool = False,
    grace_s: float = 0.65,
) -> ReapResult:
    """Close windows or silently terminate target PIDs without stealing focus."""
    table = fast_process_table()
    exe_by_pid = {pid: exe for pid, _ppid, exe in table}
    prot_pids = set(protected_pids_fn()) | ancestor_pids(table)

    lower_exes = {e.lower() for e in target_exes if e}
    if any(is_protected_name_fn(e) for e in lower_exes):
        return ReapResult(found=0, stopped=0, remaining=0, protected=True, pids=(), detail="Protected process")

    seeds: set[int] = set()
    for pid in target_pids:
        if pid in prot_pids or is_protected_name_fn(exe_by_pid.get(pid, "")):
            return ReapResult(found=1, stopped=0, remaining=1, protected=True, pids=(pid,), detail="Protected PID")
        seeds.add(pid)
    for pid, _ppid, exe in table:
        if exe in lower_exes:
            if pid in prot_pids or is_protected_name_fn(exe):
                continue
            seeds.add(pid)

    if not seeds:
        return ReapResult(found=0, stopped=0, remaining=0, protected=False, pids=(), detail="No matching running PIDs")

    # Include descendants (e.g. Brave helper child processes) minus any protected/ancestor PIDs
    all_targets = {
        pid
        for pid in expand_process_tree(seeds, table)
        if pid not in prot_pids and not is_protected_name_fn(exe_by_pid.get(pid, ""))
    }
    found = len(all_targets)
    if found == 0:
        return ReapResult(found=0, stopped=0, remaining=0, protected=True, pids=(), detail="Only protected PIDs matched")

    libs = _libs()
    if libs is None:
        return ReapResult(found=found, stopped=0, remaining=found, protected=False, pids=tuple(sorted(all_targets)))
    kernel32, user32 = libs

    # Step 1: Close windows gracefully (visible & hidden) unless silent PID-only mode
    wm_posted_pids: set[int] = set()
    if not silent:
        for w in windows_provider():
            if w.pid in all_targets:
                if user32.PostMessageW(w.hwnd, WM_CLOSE, 0, 0):
                    wm_posted_pids.add(w.pid)

    # Step 2: Poll for graceful exit up to grace_s (skipped in silent PID-only mode)
    is_browser = any(exe_by_pid.get(p, "") in BROWSER_MULTI_PROC_EXES for p in all_targets)
    alive: set[int] = set(all_targets)
    if not silent:
        wait_budget = 0.05 if force else (0.55 if wm_posted_pids else 0.05)
        deadline = time.monotonic() + min(grace_s, wait_budget)
        while time.monotonic() < deadline:
            live_now = {pid for pid, _pp, _ex in fast_process_table()}
            alive = all_targets & live_now
            if not alive:
                break
            time.sleep(0.03)

    # Step 3: Terminate target PIDs directly in silent mode, or survivors when force/headless/browser
    if alive and (silent or force or is_browser or not wm_posted_pids):
        for pid in list(alive):
            if pid in prot_pids:
                continue
            hproc = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if hproc:
                try:
                    kernel32.TerminateProcess(hproc, 0)
                finally:
                    kernel32.CloseHandle(hproc)
        # Fast-poll up to 250ms so exited child/helper processes don't show stale remaining count
        reap_deadline = time.monotonic() + 0.25
        while time.monotonic() < reap_deadline:
            live_after = {pid for pid, _pp, _ex in fast_process_table()}
            if not (all_targets & live_after):
                break
            time.sleep(0.02)

    final_live = {pid for pid, _pp, _ex in fast_process_table()}
    remaining_pids = all_targets & final_live
    remaining = len(remaining_pids)
    stopped = max(0, found - remaining)
    return ReapResult(
        found=found,
        stopped=stopped,
        remaining=remaining,
        protected=False,
        pids=tuple(sorted(all_targets)),
        detail=f"exited={stopped}/{found}, remaining={remaining}",
    )


__all__ = [
    "BROWSER_MULTI_PROC_EXES",
    "ReapResult",
    "ancestor_pids",
    "expand_process_tree",
    "fast_process_table",
    "reap_target_processes",
]
