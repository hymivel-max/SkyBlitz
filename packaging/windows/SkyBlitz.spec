# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for standalone Windows SkyBlitz executable."""

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
GUI_ASSETS = SRC / "freefall" / "gui" / "assets"

def _walk_pkg_modules(pkg_name: str) -> list[str]:
    pkg_dir = SRC / pkg_name
    mods: list[str] = []
    if not pkg_dir.is_dir():
        return mods
    for py in sorted(pkg_dir.rglob("*.py")):
        rel = py.relative_to(SRC)
        if "__pycache__" in rel.parts:
            continue
        if rel.name == "__init__.py":
            mods.append(".".join(rel.parent.parts))
        else:
            mods.append(".".join((*rel.parent.parts, rel.stem)))
    return mods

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
    "win32gui",
    "win32process",
    "win32event",
    "win32job",
    "mss",
    "PIL._tkinter_finder",
    "freefall.live.gemini",
    "freefall.live.interactions",
    "freefall.live.openai",
    "freefall.live.qwen",
    "freefall.live.fake",
    "freefall.live.echo",
    "freefall.gui.skill_loader",
    "freefall.gui.folder_analyzer",
    "freefall.gui.non_display_manager",
    "freefall.gui.process_reaper",
    "freefall.gui.skyblitz_cursor",
    "freefall.gui.compound_planner",
]

for _pkg in ("freefall", "skyblitz"):
    hiddenimports += _walk_pkg_modules(_pkg)
    hiddenimports += collect_submodules(_pkg)

for _dep in ("websockets", "python_socks", "uvicorn", "starlette", "mcp", "httpx", "anyio"):
    try:
        hiddenimports += collect_submodules(_dep)
    except Exception:
        pass

hiddenimports = sorted(set(hiddenimports))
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
