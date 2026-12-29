"""Tests for independent SkyBlitzCursor, fast_actions cursor routing, and Qt6 Cursor Pad."""

from __future__ import annotations

import os
import time
from typing import Any

import pytest

from freefall.act.events import OSEvent
from freefall.gui import fast_actions, skyblitz_cursor
from freefall.gui.skyblitz_cursor import (
    CursorEvent,
    SkyBlitzCursor,
    execute_cursor_action,
    parse_cursor_command,
)


class _SpyBackend:
    def __init__(self) -> None:
        self.events: list[OSEvent] = []

    def post(self, e: OSEvent) -> None:
        self.events.append(e)


def _make_cursor() -> tuple[SkyBlitzCursor, _SpyBackend]:
    spy = _SpyBackend()
    cur = SkyBlitzCursor(
        backend=spy,
        bounds_provider=lambda: (0, 0, 1920, 1080),
        cursor_pos_provider=lambda: (960.0, 540.0),
    )
    return cur, spy


def test_cursor_move_clamps_and_tracks_position() -> None:
    cur, spy = _make_cursor()
    seen: list[CursorEvent] = []
    unsub = cur.subscribe(seen.append)

    res = cur.move_to(500, 300)
    assert res.ok and res.action == "move"
    assert (res.x, res.y) == (500.0, 300.0)
    assert cur.position() == (500.0, 300.0)
    assert spy.events[-1] == OSEvent(kind="mouse_move", x=500.0, y=300.0)

    # Clamp outside virtual screen
    res_clamp = cur.move_to(-50, 5000)
    assert res_clamp.ok
    assert (res_clamp.x, res_clamp.y) == (0.0, 1079.0)

    # Relative offset from clamped position
    res_rel = cur.move_by(120, -79)
    assert res_rel.ok
    assert (res_rel.x, res_rel.y) == (120.0, 1000.0)

    assert len(seen) == 3
    unsub()
    cur.move_to(100, 100)
    assert len(seen) == 3


def test_cursor_smooth_move_click_right_click_double_click_scroll() -> None:
    cur, spy = _make_cursor()

    # Smooth move produces intermediate steps + final endpoint
    r_smooth = cur.move_to(400, 400, smooth=True)
    assert r_smooth.ok
    move_events = [e for e in spy.events if e.kind == "mouse_move"]
    assert len(move_events) >= 2
    assert move_events[-1].x == 400.0 and move_events[-1].y == 400.0

    # Left click
    spy.events.clear()
    r_click = cur.click(640, 360)
    assert r_click.ok and r_click.action == "click"
    assert [(e.kind, e.button, e.x, e.y) for e in spy.events] == [
        ("mouse_down", "left", 640.0, 360.0),
        ("mouse_up", "left", 640.0, 360.0),
    ]

    # Right click at current tracked coordinate
    spy.events.clear()
    r_rclick = cur.right_click()
    assert r_rclick.ok and r_rclick.action == "right_click"
    assert [(e.kind, e.button, e.x, e.y) for e in spy.events] == [
        ("mouse_down", "right", 640.0, 360.0),
        ("mouse_up", "right", 640.0, 360.0),
    ]

    # Double click at explicit coordinates
    spy.events.clear()
    r_dclick = cur.double_click(250, 180)
    assert r_dclick.ok and r_dclick.action == "double_click"
    kinds = [(e.kind, e.button, e.click_state) for e in spy.events]
    assert kinds == [
        ("mouse_down", "left", 1),
        ("mouse_up", "left", 1),
        ("sleep", "left", 1),
        ("mouse_down", "left", 2),
        ("mouse_up", "left", 2),
    ]
    assert cur.position() == (250.0, 180.0)

    # Scrolls: up (dy>0), down (dy<0), left (dx>0), right (dx<0) matching WindowsBackend
    spy.events.clear()
    r_up = cur.scroll_direction("up", 5)
    r_dn = cur.scroll_direction("down", 3)
    r_lt = cur.scroll_direction("left", 2)
    r_rt = cur.scroll_direction("right", 4)
    assert all(r.ok and r.action == "scroll" for r in (r_up, r_dn, r_lt, r_rt))
    assert [(e.dx, e.dy) for e in spy.events] == [(0, 5), (0, -3), (2, 0), (-4, 0)]


@pytest.mark.parametrize(
    "cmd,expected_op",
    [
        ("cursor move 500 300", "move_to"),
        ("move cursor to 640, 480", "move_to"),
        ("move cursor left 80", "move_by"),
        ("cursor center", "center"),
        ("click 420 260", "click"),
        ("cursor click", "click"),
        ("left click", "click"),
        ("right click", "right_click"),
        ("cursor right-click 300 200", "right_click"),
        ("double click", "double_click"),
        ("cursor double-click at 512, 384", "double_click"),
        ("scroll down 5", "scroll"),
        ("cursor scroll up 3 at 100 200", "scroll"),
    ],
)
def test_cursor_parser_and_fast_actions_positive(cmd: str, expected_op: str) -> None:
    parsed = parse_cursor_command(cmd)
    assert parsed is not None
    assert parsed["kind"] == "cursor"
    assert parsed["op"] == expected_op

    matched = fast_actions.match_fast_action(cmd)
    assert matched is not None
    assert matched["kind"] == "cursor"
    assert matched["op"] == expected_op


def test_fast_actions_chained_cursor_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    cur, spy = _make_cursor()
    monkeypatch.setattr(skyblitz_cursor, "_SINGLETON", cur)

    res = fast_actions.execute_fast_action("cursor move 400 300; right click; scroll down 2")
    assert res.matched and res.ok and res.kind == "chain"
    assert [e.kind for e in spy.events] == ["mouse_move", "mouse_down", "mouse_up", "scroll"]
    assert spy.events[1].button == "right"
    assert spy.events[-1].dy == -2


@pytest.mark.parametrize(
    "semantic_prompt",
    [
        "click the blue button",
        "summarize this page",
        "scroll down and find the export button",
        "double check the settings",
        "move the window to the right half of the screen",
    ],
)
def test_cursor_parser_rejects_semantic_prompts(semantic_prompt: str) -> None:
    assert parse_cursor_command(semantic_prompt) is None
    assert fast_actions.match_fast_action(semantic_prompt) is None


def test_qt_app_cursor_pad_clicks_and_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from freefall.gui import qt_app as qt_app_mod
    from freefall.gui.qt_app import QtFreefallApp

    app = QApplication.instance() or QApplication([])

    cur, spy = _make_cursor()
    monkeypatch.setattr(skyblitz_cursor, "_SINGLETON", cur)
    monkeypatch.setattr(qt_app_mod, "get_cursor", lambda: cur)

    win = QtFreefallApp(auto_start_brain=False)
    try:
        win.show()
        app.processEvents()
        # Initially minimized cursor pad
        assert not win._cursor_pad.isVisible()

        # Click Cursor toggle pill ON
        QTest.mouseClick(win._cursor_btn, Qt.MouseButton.LeftButton)
        assert win._cursor_pad.isVisible()
        assert win.cursor.enabled is True
        assert win.overlay._ink_win._cursor_mode is True

        # Click every cursor pad button (move, center, click, right-click, double-click, scroll up/down)
        buttons = [
            win._cursor_right_btn,
            win._cursor_down_btn,
            win._cursor_left_btn,
            win._cursor_up_btn,
            win._cursor_click_btn,
            win._cursor_rclick_btn,
            win._cursor_dclick_btn,
            win._cursor_scroll_up_btn,
            win._cursor_scroll_dn_btn,
            win._cursor_center_btn,
        ]
        for btn in buttons:
            QTest.mouseClick(btn, Qt.MouseButton.LeftButton)

        # Wait briefly for _task_pool worker tasks & flush queued Qt GuiEvents
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.processEvents()
            win._on_frame_tick()
            has_scroll = any(e.kind == "scroll" and e.dy < 0 for e in spy.events)
            has_rclick = any(e.kind == "mouse_down" and e.button == "right" for e in spy.events)
            has_dclick = any(e.kind == "mouse_down" and e.click_state == 2 for e in spy.events)
            if has_scroll and has_rclick and has_dclick and len(spy.events) >= 12:
                break
            time.sleep(0.02)

        assert any(e.kind == "mouse_move" for e in spy.events)
        assert any(e.kind == "mouse_down" and e.button == "left" for e in spy.events)
        assert any(e.kind == "mouse_down" and e.button == "right" for e in spy.events)
        assert any(e.kind == "mouse_down" and e.click_state == 2 for e in spy.events)
        assert any(e.kind == "scroll" and e.dy > 0 for e in spy.events)
        assert any(e.kind == "scroll" and e.dy < 0 for e in spy.events)
        assert "X:" in win._cursor_pos_lbl.text()

        # Toggle Cursor OFF hides pad cleanly
        QTest.mouseClick(win._cursor_btn, Qt.MouseButton.LeftButton)
        assert not win._cursor_pad.isVisible()
        assert win.overlay._ink_win._cursor_mode is False
    finally:
        win.shutdown()
        win.close()
        app.processEvents()


def test_cursor_dpi_acceleration_and_drift_sync() -> None:
    os_pos = [100.0, 100.0]
    spy = _SpyBackend()
    cur = SkyBlitzCursor(
        backend=spy,
        bounds_provider=lambda: (0, 0, 1920, 1080),
        cursor_pos_provider=lambda: (os_pos[0], os_pos[1]),
        dpi_provider=lambda: 1.5,
    )
    assert cur.dpi_scale == 1.5
    assert cur.position() == (100.0, 100.0)

    # Rapid external OS cursor movement (> 4 px) syncs immediately
    os_pos[0], os_pos[1] = 640.0, 480.0
    assert cur.position() == (640.0, 480.0)

    # Accelerated relative move applies DPI * acceleration when accelerate=True
    res = cur.move_by(100.0, 0.0, accelerate=True)
    assert res.ok
    assert res.x == 640.0 + (100.0 * 1.5 * 1.35)


def test_ws_client_collects_ax_snapshot_and_declares_capability() -> None:
    import queue
    from freefall.gui.ws_client import FreefallWSClient

    ws = FreefallWSClient("ws://127.0.0.1:8765/v1/session", queue.Queue())
    snap = ws._collect_ax_snapshot(windows_only=True)
    assert "windows" in snap and "elements" in snap and "frame" in snap
    assert isinstance(snap["windows"], list)
    assert isinstance(snap["elements"], list)
    assert len(snap["frame"]) == 2
