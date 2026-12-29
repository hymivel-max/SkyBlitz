"""Tests for SkyBlitz Non-Display Background Manager, self-protection, and Qt6 Bg Manager tab."""

from __future__ import annotations

import os
import time

import pytest

from freefall.gui import fast_actions
from freefall.gui.non_display_manager import (
    NonDisplayManager,
    WindowEntry,
    is_protected_name,
    is_protected_process,
    parse_non_display_command,
    register_protected_pid,
    unregister_protected_pid,
)


def _mock_mgr() -> NonDisplayManager:
    own = os.getpid()
    procs = [
        (own, 1, "python.exe", 64.0),
        (4242, 1, "explorer.exe", 110.0),
        (5001, 1, "notepad.exe", 12.5),
        (5002, 1, "notepad.exe", 14.0),
        (6001, 1, "chrome.exe", 220.0),
    ]
    wins = [
        WindowEntry(hwnd=101, pid=5001, title="Untitled - Notepad", visible=True),
        WindowEntry(hwnd=102, pid=5002, title="Notes - Notepad", visible=True),
        WindowEntry(hwnd=201, pid=6001, title="Docs - Google Chrome", visible=True),
    ]
    return NonDisplayManager(process_provider=lambda: procs, window_provider=lambda: wins)


def test_self_and_os_protection_guards() -> None:
    own = os.getpid()
    fake_brain_pid = 999991
    register_protected_pid(fake_brain_pid)
    try:
        assert is_protected_process(own, "python.exe") is True
        assert is_protected_process(fake_brain_pid, "helper.exe") is True
        assert is_protected_name("skyblitz") is True
        assert is_protected_name("freefall") is True
        assert is_protected_name("explorer.exe") is True
        assert is_protected_name("notepad.exe") is False

        mgr = _mock_mgr()
        for target in ("skyblitz", "freefall", "self", "python", "explorer", own, fake_brain_pid):
            res = mgr.stop_app(target)
            assert res.matched is True
            assert res.ok is False
            assert res.protected is True

        wres = mgr.window_action("skyblitz", "close")
        assert wres.ok is False and wres.protected is True
    finally:
        unregister_protected_pid(fake_brain_pid)


def test_snapshot_and_exact_app_counts() -> None:
    mgr = _mock_mgr()
    snap = mgr.snapshot()
    assert snap.total_processes == 5
    assert snap.total_apps == 4
    assert snap.total_windows == 3

    cnt = mgr.count_app("notepad")
    assert cnt.ok is True
    assert cnt.found_count == 2
    assert cnt.pids == (5001, 5002)
    assert "2 background process(es)" in cnt.summary

    status = mgr.status()
    assert status.ok is True
    assert "5 processes" in status.summary


def test_real_win32_snapshot_includes_self_protected() -> None:
    mgr = NonDisplayManager()
    snap = mgr.snapshot()
    assert snap.total_processes > 5
    own = os.getpid()
    self_rows = [p for p in snap.processes if p.pid == own]
    assert len(self_rows) == 1
    assert self_rows[0].protected is True
    assert self_rows[0].is_self is True


@pytest.mark.parametrize(
    "cmd,expected_op,expected_target",
    [
        ("bg status", "status", None),
        ("list background apps", "status", None),
        ("open background task manager", "status", None),
        ("count notepad", "count", "notepad"),
        ("how many chrome running", "count", "chrome"),
        ("open notepad in background", "launch_background", "notepad"),
        ("bg open task manager", "launch_background", "task manager"),
        ("stop notepad in background", "stop_app", "notepad"),
        ("bg stop calc", "stop_app", "calc"),
        ("stop skyblitz", "stop_app", "skyblitz"),
        ("bg minimize chrome", "window_action", "chrome"),
    ],
)
def test_non_display_fast_actions_parser(cmd: str, expected_op: str, expected_target: str | None) -> None:
    parsed = parse_non_display_command(cmd)
    assert parsed is not None
    assert parsed["kind"] == "non_display"
    assert parsed["op"] == expected_op
    if expected_target is not None:
        assert parsed["target"].lower() == expected_target

    fa = fast_actions.match_fast_action(cmd)
    assert fa is not None
    assert fa["kind"] == "non_display"


def test_foreground_open_stays_regular_fast_action() -> None:
    fa = fast_actions.match_fast_action("open notepad")
    assert fa is not None
    assert fa["kind"] == "app"

    res = fast_actions.execute_fast_action("stop skyblitz")
    assert res.matched is True
    assert res.ok is False
    assert "Protected" in res.detail or "Protected" in res.summary


def test_qt_app_non_display_manager_tab_and_self_guard() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from freefall.gui.qt_app import QtFreefallApp

    app = QApplication.instance() or QApplication([])
    win = QtFreefallApp(auto_start_brain=False)
    try:
        win.show()
        app.processEvents()

        assert win.non_display.enabled is False

        # Click Non-Display button -> switches mode, focuses Bg Manager tab, scans processes
        QTest.mouseClick(win._non_display_btn, Qt.MouseButton.LeftButton)
        assert win.non_display.enabled is True
        assert win.settings.mode == "background"
        assert win._tabs.currentIndex() == 3

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and win._bg_snapshot is None:
            app.processEvents()
            win._on_frame_tick()
            time.sleep(0.02)

        assert win._bg_snapshot is not None
        assert win._bg_snapshot.total_processes > 0
        assert "Protected:" in win._bg_summary_lbl.text()

        # Attempt self-stop from GUI input -> must be safely blocked
        win._bg_app_input.setText("skyblitz")
        QTest.mouseClick(win._bg_stop_btn, Qt.MouseButton.LeftButton)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            app.processEvents()
            win._on_frame_tick()
            if "Protected:" in win._last_error_text:
                break
            time.sleep(0.02)

        assert "Protected:" in win._last_error_text
        assert win.non_display.enabled is True

        # Toggle OFF cleanly
        QTest.mouseClick(win._non_display_btn, Qt.MouseButton.LeftButton)
        assert win.non_display.enabled is False
    finally:
        win.shutdown()
        win.close()
        app.processEvents()


def test_parse_silent_end_task_variants():
    cases = [
        ("silent end task utorrent", "utorrent"),
        ("silently close chrome", "chrome"),
        ("close uTorrent silently", "uTorrent"),
        ("silent end task pid 4321", "4321"),
        ("bg end task notepad", "notepad"),
        ("end task brave", "brave"),
        ("close spotify without closing window", "spotify"),
    ]
    for phrase, expected_target in cases:
        parsed = parse_non_display_command(phrase)
        assert parsed is not None, f"Failed to parse: {phrase}"
        assert parsed["op"] == "silent_end_task", f"Unexpected op for {phrase}: {parsed}"
        assert parsed["silent"] is True
        assert parsed["force"] is True
        assert parsed["target"].lower() == expected_target.lower()


def test_silent_end_task_protects_self_and_os():
    mgr = NonDisplayManager(
        process_provider=lambda: [(9999, 4, "explorer.exe", 50.0)],
        window_provider=lambda: [],
    )
    res_self = mgr.silent_end_task("skyblitz")
    assert res_self.protected is True
    assert res_self.ok is False
    assert res_self.action == "silent_end_task"

    res_os = mgr.silent_end_task(9999)
    assert res_os.protected is True
    assert res_os.ok is False
    assert res_os.action == "silent_end_task"


def test_parse_maximize_and_restore_window_actions():
    cases = [
        ("maximize task manager", "maximize", "task manager"),
        ("maximize the Task Manager window", "maximize", "Task Manager"),
        ("restore notepad", "restore", "notepad"),
        ("bg maximize taskmgr", "maximize", "taskmgr"),
        ("minimize task manager in bg", "minimize", "task manager"),
    ]
    for phrase, expected_op, expected_target in cases:
        parsed = parse_non_display_command(phrase)
        assert parsed is not None, f"Failed to parse: {phrase}"
        assert parsed["op"] == "window_action"
        assert parsed["win_op"] == expected_op
        assert parsed["target"].lower() == expected_target.lower()


def test_skill_manager_lifecycle(tmp_path):
    from freefall.gui.skill_loader import SkillManager

    skill_file = tmp_path / "gaming.md"
    skill_file.write_text(
        "---\nname: Gaming Booster\ndescription: Low-latency tweaks\n---\nKeep CPU clean.\n",
        encoding="utf-8",
    )
    mgr = SkillManager(skills_dir=tmp_path / "store")
    rec = mgr.import_skill(skill_file)
    assert rec.slug == "gaming-booster"
    assert rec.name == "Gaming Booster"
    assert rec.enabled is True
    assert "Keep CPU clean." in mgr.active_instructions()

    assert mgr.set_enabled(rec.slug, False) is True
    assert mgr.active_instructions() == ""

    assert mgr.set_enabled(rec.slug, True) is True
    assert len(mgr.list_skills()) == 1
    assert mgr.remove_skill(rec.slug) is True
    assert mgr.list_skills() == []


def test_folder_analyzer_and_resource_usage(tmp_path):
    from freefall.gui.fast_actions import APPS
    from freefall.gui.folder_analyzer import analyze_folder
    from freefall.gui.non_display_manager import system_resource_usage

    assert "device manager" in APPS
    assert "control panel" in APPS
    assert "services" in APPS

    (tmp_path / "good.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
    (tmp_path / "script.lua").write_text("print('hi')\n", encoding="utf-8")

    rep = analyze_folder(tmp_path, large_line_threshold=2)
    assert rep.total_files == 3
    assert rep.languages["Python"] == 2
    assert rep.languages["Lua"] == 1
    assert len(rep.syntax_errors) == 1
    assert rep.syntax_errors[0][0] == "bad.py"
    md = rep.to_markdown()
    assert "Python Syntax Issues" in md
    assert "bad.py" in md

    ram = system_resource_usage()
    assert "ram_used_gb" in ram and "ram_total_gb" in ram and "ram_pct" in ram
    assert ram["ram_total_gb"] >= 0.0


def test_overlay_end_terminates_entire_skyblitz_app():
    from PySide6.QtWidgets import QApplication
    from freefall.gui.qt_app import QtFreefallApp

    app = QApplication.instance() or QApplication([])
    win = QtFreefallApp(auto_start_brain=False)
    try:
        win.show()
        app.processEvents()
        assert win._closing is False
        assert win.overlay is not None and win.overlay._closed is False

        # Trigger overlay End (same callback invoked by pill ✕ button and right-click End menu)
        win.overlay.trigger_end_app()
        app.processEvents()
        assert win._closing is True
        assert win.overlay._closed is True
    finally:
        win.shutdown()
        win.close()
        app.processEvents()
