//! Win32 implementation helpers for Silent End Task and window controls.

use windows::Win32::Foundation::{CloseHandle, HWND};
use windows::Win32::System::Threading::{OpenProcess, PROCESS_TERMINATE, TerminateProcess};
use windows::Win32::UI::WindowsAndMessaging::{
    SW_HIDE, SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, SW_SHOWMINNOACTIVE, ShowWindowAsync,
};

use crate::silent_reaper::WindowControlOp;

/// Terminate a list of non-protected PIDs directly without sending `WM_CLOSE`.
pub fn terminate_pids(pids: &[u32]) -> usize {
    let mut terminated = 0usize;
    for &pid in pids {
        if pid <= 4 {
            continue;
        }
        // SAFETY: valid PID checked > 4; handle is closed cleanly after TerminateProcess.
        unsafe {
            if let Ok(handle) = OpenProcess(PROCESS_TERMINATE, false, pid) {
                let ok = TerminateProcess(handle, 0).is_ok();
                let _ = CloseHandle(handle);
                if ok {
                    terminated += 1;
                }
            }
        }
    }
    terminated
}

/// Apply a window state transition asynchronously without stealing focus unless maximizing.
pub fn apply_window_op(hwnd: HWND, op: WindowControlOp) -> bool {
    // SAFETY: valid HWND passed by caller; ShowWindowAsync posts asynchronously.
    unsafe {
        match op {
            WindowControlOp::Minimize => ShowWindowAsync(hwnd, SW_MINIMIZE).as_bool(),
            WindowControlOp::Maximize => {
                let _ = ShowWindowAsync(hwnd, SW_RESTORE);
                ShowWindowAsync(hwnd, SW_MAXIMIZE).as_bool()
            }
            WindowControlOp::Restore => ShowWindowAsync(hwnd, SW_RESTORE).as_bool(),
            WindowControlOp::Hide => ShowWindowAsync(hwnd, SW_HIDE).as_bool(),
            WindowControlOp::ShowBackground => ShowWindowAsync(hwnd, SW_SHOWMINNOACTIVE).as_bool(),
        }
    }
}
