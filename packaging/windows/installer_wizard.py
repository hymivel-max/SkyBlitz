"""Standalone Windows Setup Wizard for SkyBlitz (bundles SkyBlitzPayload.zip)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


def _resource_path(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel


def _default_install_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs" / "SkyBlitz"


def _create_shortcut(shortcut_path: Path, target_exe: Path, work_dir: Path, icon_path: Path) -> None:
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(shortcut_path).replace(chr(39), chr(39)*2)}'); "
        f"$s.TargetPath = '{str(target_exe).replace(chr(39), chr(39)*2)}'; "
        f"$s.WorkingDirectory = '{str(work_dir).replace(chr(39), chr(39)*2)}'; "
        f"$s.IconLocation = '{str(icon_path).replace(chr(39), chr(39)*2)}'; "
        "$s.Description = 'SkyBlitz AI Voice, Vision & Desktop Agent'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        check=False,
        creationflags=0x08000000,
    )


def _register_uninstall(install_dir: Path, exe_path: Path) -> None:
    if sys.platform != "win32":
        return
    try:
        import winreg

        uninstall_bat = install_dir / "Uninstall.bat"
        uninstall_bat.write_text(
            "@echo off\r\n"
            "taskkill /F /IM SkyBlitz.exe >nul 2>&1\r\n"
            'del "%USERPROFILE%\\Desktop\\SkyBlitz.lnk" >nul 2>&1\r\n'
            'rmdir /S /Q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\SkyBlitz" >nul 2>&1\r\n'
            'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\SkyBlitz" /f >nul 2>&1\r\n'
            'cd /d "%TEMP%"\r\n'
            'start "" /b cmd /c "ping -n 2 127.0.0.1 >nul & rmdir /S /Q "%~dp0""\r\n',
            encoding="utf-8",
        )
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SkyBlitz"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "SkyBlitz")
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, "0.3.1")
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "Adwaid & Pacha International")
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, str(exe_path))
            winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, f'"{uninstall_bat}"')
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    except Exception:
        pass


class SkyBlitzInstallerApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("SkyBlitz Setup Wizard (v0.3.1)")
        self.root.geometry("540x420")
        self.root.resizable(False, False)
        self.root.configure(bg="#0B0D12")

        ico = _resource_path("skyblitz_icon.ico")
        if ico.is_file():
            try:
                self.root.iconbitmap(str(ico))
            except Exception:
                pass

        self.install_dir_var = tk.StringVar(value=str(_default_install_dir()))
        self.desktop_var = tk.BooleanVar(value=True)
        self.startmenu_var = tk.BooleanVar(value=True)
        self.launch_var = tk.BooleanVar(value=True)
        self.accept_var = tk.BooleanVar(value=True)
        self._installing = False

        self._build_ui()

    def _build_ui(self) -> None:
        hdr = tk.Frame(self.root, bg="#141821", padx=18, pady=14)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="⚡ SkyBlitz™ Installer",
            fg="#F4F6FA",
            bg="#141821",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w")
        tk.Label(
            hdr,
            text="Adwaid & Pacha International · v0.3.1 Standalone Setup",
            fg="#A4ACBD",
            bg="#141821",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(2, 0))

        body = tk.Frame(self.root, bg="#0B0D12", padx=18, pady=14)
        body.pack(fill="both", expand=True)

        tk.Label(body, text="Install Folder:", fg="#F4F6FA", bg="#0B0D12", font=("Segoe UI", 10, "bold")).pack(
            anchor="w"
        )
        path_row = tk.Frame(body, bg="#0B0D12")
        path_row.pack(fill="x", pady=(4, 10))
        tk.Entry(
            path_row,
            textvariable=self.install_dir_var,
            bg="#141821",
            fg="#F4F6FA",
            insertbackground="#F4F6FA",
            relief="flat",
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        tk.Button(
            path_row,
            text="Browse…",
            command=self._browse,
            bg="#1B202C",
            fg="#F4F6FA",
            relief="flat",
            padx=12,
            pady=5,
        ).pack(side="right")

        opts = tk.Frame(body, bg="#0B0D12")
        opts.pack(fill="x", pady=(0, 8))
        for text, var in (
            ("Create Desktop Shortcut", self.desktop_var),
            ("Create Start Menu Shortcut", self.startmenu_var),
            ("Launch SkyBlitz after installation", self.launch_var),
            ("I accept the SkyBlitz™ AS-IS License & Terms", self.accept_var),
        ):
            tk.Checkbutton(
                opts,
                text=text,
                variable=var,
                fg="#D7DCE7",
                bg="#0B0D12",
                selectcolor="#1B202C",
                activebackground="#0B0D12",
                activeforeground="#FFFFFF",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=1)

        self.status_lbl = tk.Label(
            body,
            text="Ready to install SkyBlitz and all required runtime DLLs.",
            fg="#5E9BFF",
            bg="#0B0D12",
            font=("Segoe UI", 9),
        )
        self.status_lbl.pack(anchor="w", pady=(10, 4))

        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(0, 14))

        btn_row = tk.Frame(body, bg="#0B0D12")
        btn_row.pack(fill="x", side="bottom")
        self.install_btn = tk.Button(
            btn_row,
            text="Install SkyBlitz",
            command=self._start_install,
            bg="#FF6233",
            fg="#FFFFFF",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=18,
            pady=7,
            cursor="hand2",
        )
        self.install_btn.pack(side="right")
        tk.Button(
            btn_row,
            text="Cancel",
            command=self.root.destroy,
            bg="#1B202C",
            fg="#F4F6FA",
            font=("Segoe UI", 9),
            relief="flat",
            padx=14,
            pady=7,
        ).pack(side="right", padx=(0, 8))

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.install_dir_var.get())
        if chosen:
            self.install_dir_var.set(str(Path(chosen) / "SkyBlitz"))

    def _start_install(self) -> None:
        if self._installing:
            return
        if not self.accept_var.get():
            messagebox.showwarning("License Required", "Please accept the SkyBlitz™ License & Terms to continue.")
            return
        payload = _resource_path("SkyBlitzPayload.zip")
        if not payload.is_file():
            messagebox.showerror("Missing Payload", f"Installer payload not found:\n{payload}")
            return
        dest = Path(self.install_dir_var.get().strip() or str(_default_install_dir()))
        self._installing = True
        self.install_btn.configure(state="disabled")
        threading.Thread(target=self._worker, args=(payload, dest), daemon=True).start()

    def _worker(self, payload: Path, dest: Path) -> None:
        try:
            self._ui(0, "Closing any running SkyBlitz processes…")
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/IM", "SkyBlitz.exe"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=0x08000000,
                )
            dest.mkdir(parents=True, exist_ok=True)
            dest_root = dest.resolve()
            with zipfile.ZipFile(payload, "r") as zf:
                members = zf.infolist()
                total = max(1, len(members))
                for idx, member in enumerate(members, 1):
                    target_path = (dest_root / member.filename).resolve()
                    if target_path != dest_root and dest_root not in target_path.parents:
                        continue
                    zf.extract(member, dest_root)
                    if idx % 20 == 0 or idx == total:
                        pct = int(idx * 90 / total)
                        self._ui(pct, f"Installing files ({idx}/{total})…")

            exe_path = dest / "SkyBlitz.exe"
            icon_path = dest / "_internal" / "freefall" / "gui" / "assets" / "skyblitz_icon.ico"
            if not icon_path.is_file():
                icon_path = exe_path

            self._ui(94, "Creating shortcuts & uninstaller…")
            if self.desktop_var.get():
                desk = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "SkyBlitz.lnk"
                _create_shortcut(desk, exe_path, dest, icon_path)
            if self.startmenu_var.get():
                appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
                sm = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "SkyBlitz" / "SkyBlitz.lnk"
                _create_shortcut(sm, exe_path, dest, icon_path)
            _register_uninstall(dest, exe_path)

            self._ui(100, "Installation complete!")
            self.root.after(0, lambda: self._finish(exe_path))
        except Exception as exc:
            err_msg = str(exc)
            self.root.after(0, lambda msg=err_msg: self._fail(msg))

    def _ui(self, pct: int, text: str) -> None:
        self.root.after(0, lambda: (self.progress.configure(value=pct), self.status_lbl.configure(text=text)))

    def _finish(self, exe_path: Path) -> None:
        if self.launch_var.get() and exe_path.is_file():
            subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
        else:
            messagebox.showinfo("Installed", f"SkyBlitz was installed to:\n{exe_path.parent}")
        self.root.destroy()

    def _fail(self, msg: str) -> None:
        self._installing = False
        self.install_btn.configure(state="normal")
        self.status_lbl.configure(text=f"Error: {msg}", fg="#E3365A")
        messagebox.showerror("Installation Failed", msg)

    def run(self) -> int:
        self.root.mainloop()
        return 0


if __name__ == "__main__":
    raise SystemExit(SkyBlitzInstallerApp().run())
