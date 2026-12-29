"""QA verification suite for recent SkyBlitz reliability, packaging, storage, and UI upgrades."""

from __future__ import annotations

import glob
import importlib.util
import os
import py_compile
import ssl
import sys
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace

import certifi
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "packaging" / "windows" / "SkyBlitz.spec"
WIZARD_PATH = ROOT / "packaging" / "windows" / "installer_wizard.py"
ASSETS_DIR = ROOT / "src" / "freefall" / "gui" / "assets"


def _load_installer_wizard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("skyblitz_installer_wizard_qa", WIZARD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. SSL cafile fallback in freefall.providers.gemini_live._ssl_context
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_ca_path", ["/nonexistent/cacert.pem", ""])
def test_gemini_live_ssl_context_missing_cafile_fallback(
    monkeypatch: pytest.MonkeyPatch,
    bad_ca_path: str,
) -> None:
    from freefall.providers import gemini_live

    gemini_live._ssl_context.cache_clear()
    try:
        monkeypatch.setattr(certifi, "where", lambda: bad_ca_path)
        ctx = gemini_live._ssl_context()
        assert isinstance(ctx, ssl.SSLContext)
    finally:
        gemini_live._ssl_context.cache_clear()


def test_gemini_live_ssl_context_passes_none_when_cafile_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from freefall.providers import gemini_live

    seen_cafiles: list[str | None] = []
    real_create = ssl.create_default_context

    def _spy_create_default_context(*args, **kwargs):
        seen_cafiles.append(kwargs.get("cafile"))
        return real_create(*args, **kwargs)

    gemini_live._ssl_context.cache_clear()
    try:
        monkeypatch.setattr(certifi, "where", lambda: "/nonexistent/cacert.pem")
        monkeypatch.setattr(ssl, "create_default_context", _spy_create_default_context)
        ctx = gemini_live._ssl_context()
        assert isinstance(ctx, ssl.SSLContext)
        assert seen_cafiles == [None]
    finally:
        gemini_live._ssl_context.cache_clear()


# ---------------------------------------------------------------------------
# 2. installer_wizard._resource_path, py_compile, and ZipSlip safety check
# ---------------------------------------------------------------------------


def test_installer_wizard_py_compile_and_resource_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compiled = py_compile.compile(str(WIZARD_PATH), cfile=str(tmp_path / "installer_wizard.pyc"), doraise=True)
    assert compiled is not None and Path(compiled).is_file()

    wizard = _load_installer_wizard()

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    expected_dev = WIZARD_PATH.resolve().parent / "SkyBlitzPayload.zip"
    assert wizard._resource_path("SkyBlitzPayload.zip") == expected_dev

    meipass_dir = tmp_path / "meipass"
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass_dir), raising=False)
    assert wizard._resource_path("skyblitz_icon.ico") == meipass_dir / "skyblitz_icon.ico"


def test_installer_wizard_zipslip_blocks_traversal_and_captures_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wizard = _load_installer_wizard()

    payload_zip = tmp_path / "SkyBlitzPayload.zip"
    with zipfile.ZipFile(payload_zip, "w") as zf:
        zf.writestr("SkyBlitz.exe", b"MZ-test-binary")
        zf.writestr("_internal/freefall/gui/assets/skyblitz_icon.ico", b"ICO-data")
        for malicious in (
            "../../outside_evil.txt",
            "../parent_escape.txt",
            "/root_escape.txt",
            "D:\\drive_escape.txt",
        ):
            info = zipfile.ZipInfo(malicious)
            zf.writestr(info, b"pwned")

    install_root = tmp_path / "programs"
    dest_dir = install_root / "SkyBlitz"

    scheduled: list[object] = []

    class _DummyVar:
        def __init__(self, value: bool) -> None:
            self._value = value

        def get(self) -> bool:
            return self._value

    failures: list[str] = []
    finished: list[Path] = []

    app = wizard.SkyBlitzInstallerApp.__new__(wizard.SkyBlitzInstallerApp)
    app.root = SimpleNamespace(after=lambda _delay, fn: scheduled.append(fn))
    app.progress = SimpleNamespace(configure=lambda **_kw: None)
    app.status_lbl = SimpleNamespace(configure=lambda **_kw: None)
    app.install_btn = SimpleNamespace(configure=lambda **_kw: None)
    app.desktop_var = _DummyVar(False)
    app.startmenu_var = _DummyVar(False)
    app.launch_var = _DummyVar(False)
    app._fail = lambda msg: failures.append(msg)
    app._finish = lambda exe: finished.append(exe)

    monkeypatch.setattr(wizard.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    monkeypatch.setattr(wizard, "_register_uninstall", lambda *a, **kw: None)

    app._worker(payload_zip, dest_dir)
    for fn in scheduled:
        fn()

    assert not failures
    assert finished == [dest_dir / "SkyBlitz.exe"]
    assert (dest_dir / "SkyBlitz.exe").read_bytes() == b"MZ-test-binary"
    assert (dest_dir / "_internal" / "freefall" / "gui" / "assets" / "skyblitz_icon.ico").read_bytes() == b"ICO-data"

    # Nothing escaped to install_root or tmp_path
    assert not (tmp_path / "outside_evil.txt").exists()
    assert not (install_root / "parent_escape.txt").exists()
    assert not (dest_dir / "outside_evil.txt").exists()
    assert not (dest_dir / "parent_escape.txt").exists()
    assert not (dest_dir / "root_escape.txt").exists()
    assert not (dest_dir / "drive_escape.txt").exists()

    # Verify deferred failure callback keeps error message after exiting except block
    scheduled.clear()
    app._worker(tmp_path / "missing_payload.zip", dest_dir)
    for fn in scheduled:
        fn()
    assert len(failures) == 1 and failures[0]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows uninstaller batch script applies on win32")
def test_installer_wizard_register_uninstall_writes_valid_batch_quoting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import winreg

    wizard = _load_installer_wizard()
    install_dir = tmp_path / "Programs With Space" / "SkyBlitz"
    install_dir.mkdir(parents=True)
    exe_path = install_dir / "SkyBlitz.exe"

    class _DummyKey:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(winreg, "CreateKey", lambda *_a, **_kw: _DummyKey())
    monkeypatch.setattr(winreg, "SetValueEx", lambda *_a, **_kw: None)

    wizard._register_uninstall(install_dir, exe_path)

    bat = (install_dir / "Uninstall.bat").read_text(encoding="utf-8")
    assert '""%~dp0"""' not in bat
    assert 'cd /d "%TEMP%"' in bat
    assert 'rmdir /S /Q "%~dp0"' in bat


# ---------------------------------------------------------------------------
# 3. packaging/windows/SkyBlitz.spec asset & module collection
# ---------------------------------------------------------------------------


def test_skyblitz_spec_collects_assets_certifi_live_gemini_and_skyblitz() -> None:
    pytest.importorskip("PyInstaller")
    spec_text = SPEC_PATH.read_text(encoding="utf-8")

    captured: dict[str, object] = {}

    def _analysis(*args, **kwargs):
        captured["analysis_args"] = args
        captured["analysis_kwargs"] = kwargs
        return SimpleNamespace(scripts=[], binaries=[], datas=kwargs.get("datas", []), pure=[])

    def _pyz(*_args, **_kwargs):
        return object()

    def _exe(*_args, **kwargs):
        captured["exe_kwargs"] = kwargs
        return object()

    def _collect(*_args, **_kwargs):
        return object()

    orig_sys_path = list(sys.path)
    try:
        ns = {
            "__file__": str(SPEC_PATH),
            "SPECPATH": str(SPEC_PATH.parent),
            "Analysis": _analysis,
            "PYZ": _pyz,
            "EXE": _exe,
            "COLLECT": _collect,
        }
        exec(compile(spec_text, str(SPEC_PATH), "exec"), ns)
    finally:
        sys.path[:] = orig_sys_path

    analysis_kwargs = captured["analysis_kwargs"]
    exe_kwargs = captured["exe_kwargs"]
    assert isinstance(analysis_kwargs, dict)
    assert isinstance(exe_kwargs, dict)

    datas: list[tuple[str, str]] = list(analysis_kwargs["datas"])
    hiddenimports: set[str] = set(analysis_kwargs["hiddenimports"])

    # Resolve all collected data source files (including the GUI assets glob)
    collected_asset_names: set[str] = set()
    for src_pattern, dest_dir in datas:
        if dest_dir == "freefall/gui/assets":
            for match in glob.glob(src_pattern):
                collected_asset_names.add(Path(match).name)

    for required_asset in ("skyblitz_logo.png", "skyblitz_badge.png", "skyblitz_icon.ico"):
        assert (ASSETS_DIR / required_asset).is_file()
        assert required_asset in collected_asset_names

    assert Path(exe_kwargs["icon"]).resolve() == (ASSETS_DIR / "skyblitz_icon.ico").resolve()
    assert Path(exe_kwargs["icon"]).is_file()

    # Certifi CA bundle collected
    certifi_entries = [src for src, dest in datas if dest == "certifi"]
    assert any(Path(src).name == "cacert.pem" and Path(src).is_file() for src in certifi_entries)

    # Required modules collected
    assert "freefall.live.gemini" in hiddenimports
    for skyblitz_mod in ("skyblitz", "skyblitz.cli", "skyblitz.gui", "skyblitz.__main__"):
        assert skyblitz_mod in hiddenimports


# ---------------------------------------------------------------------------
# 4. gui_data_dir() returns .../SkyBlitz and migrates legacy Freefall dir
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="LOCALAPPDATA path layout applies on Windows")
def test_gui_data_dir_returns_skyblitz_and_migrates_legacy_freefall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from freefall.gui.storage import _LEGACY_MIGRATED_MARKER, gui_data_dir

    legacy_dir = tmp_path / "Freefall"
    legacy_skills = legacy_dir / "skills"
    legacy_skills.mkdir(parents=True)
    (legacy_dir / "gui_settings.json").write_text('{"provider": "gemini"}\n', encoding="utf-8")
    (legacy_dir / "gui_history.json").write_text('[{"task": "legacy"}]\n', encoding="utf-8")
    (legacy_skills / "custom.md").write_text("# Legacy Skill\nKeep calm.\n", encoding="utf-8")
    (legacy_skills / "_state.json").write_text('{"custom": true}\n', encoding="utf-8")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    result = gui_data_dir()

    assert result == tmp_path / "SkyBlitz"
    assert result.name == "SkyBlitz"
    assert result.is_dir()
    assert (result / "gui_settings.json").read_text(encoding="utf-8") == '{"provider": "gemini"}\n'
    assert (result / "gui_history.json").read_text(encoding="utf-8") == '[{"task": "legacy"}]\n'
    assert (result / "skills" / "custom.md").read_text(encoding="utf-8") == "# Legacy Skill\nKeep calm.\n"
    assert (result / "skills" / "_state.json").read_text(encoding="utf-8") == '{"custom": true}\n'
    assert (result / _LEGACY_MIGRATED_MARKER).is_file()
    # Non-destructive copy: legacy files stay intact
    assert (legacy_dir / "gui_settings.json").is_file()

    # Subsequent calls do not overwrite newer SkyBlitz files once migrated
    (result / "gui_settings.json").write_text('{"provider": "openai"}\n', encoding="utf-8")
    assert gui_data_dir() == result
    assert (result / "gui_settings.json").read_text(encoding="utf-8") == '{"provider": "openai"}\n'


# ---------------------------------------------------------------------------
# 5. default_skills_dir() returns .../SkyBlitz/skills
# ---------------------------------------------------------------------------


def test_default_skills_dir_returns_skyblitz_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from freefall.gui.skill_loader import default_skills_dir

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    skills_dir = default_skills_dir()
    assert skills_dir == tmp_path / "SkyBlitz" / "skills"
    assert skills_dir.parts[-2:] == ("SkyBlitz", "skills")

    monkeypatch.setenv("LOCALAPPDATA", "")
    fallback_dir = default_skills_dir()
    assert fallback_dir == Path.home() / ".skyblitz" / "skills"
    assert fallback_dir.parts[-2:] == (".skyblitz", "skills")


# ---------------------------------------------------------------------------
# 6. AnimatedDropWidget loads SkyBlitz logo pixmap cleanly
# ---------------------------------------------------------------------------


def test_animated_drop_widget_loads_logo_pixmap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")

    from PySide6.QtWidgets import QApplication

    from freefall.gui.qt_widgets import AnimatedDropWidget, _load_logo_pixmap

    _ = QApplication.instance() or QApplication([])

    _load_logo_pixmap.cache_clear()
    pixmap = _load_logo_pixmap()
    assert pixmap is not None
    assert not pixmap.isNull()
    assert pixmap.width() > 0 and pixmap.height() > 0

    widget = AnimatedDropWidget(size=44)
    try:
        widget.set_state("thinking")
        rendered = widget.grab()
        assert not rendered.isNull()
        assert widget.width() == 44 and widget.height() == 44
    finally:
        widget._timer.stop()
        widget.close()
        widget.deleteLater()
