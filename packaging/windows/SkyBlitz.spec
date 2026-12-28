# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for standalone Windows SkyBlitz executable."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
SRC = ROOT / "src"
GUI_ASSETS = SRC / "freefall" / "gui" / "assets"

datas = [
    (str(SRC / "freefall" / "tested_models.json"), "freefall"),
    (str(SRC / "freefall" / "model_picks.json"), "freefall"),
    (str(SRC / "freefall" / "update_keys.json"), "freefall"),
    (str(GUI_ASSETS / "*"), "freefall/gui/assets"),
]
binaries = []
hiddenimports = [
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "win32api",
    "win32con",
    "mss",
    "PIL._tkinter_finder",
]

hiddenimports += collect_submodules("freefall")
datas += collect_data_files("certifi")

for pkg in ("sounddevice", "_sounddevice_data"):
    try:
        p_datas, p_bins, p_hidden = collect_all(pkg)
        datas += p_datas
        binaries += p_bins
        hiddenimports += p_hidden
    except Exception:
        pass

a = Analysis(
    [str(SRC / "freefall" / "gui" / "frozen_entry.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtQuick",
        "PySide6.QtQml",
        "matplotlib",
        "scipy",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SkyBlitz",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(GUI_ASSETS / "skyblitz_icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SkyBlitz",
)
