"""Tests for compound planner, typing focus/verification fixes, process reaper, and ws_client frame order."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys

import pytest

from freefall.act.events import OSEvent
from freefall.gui import compound_planner, fast_actions, non_display_manager, process_reaper
from freefall.gui.ws_client import FreefallWSClient


class _SpyBackend:
    def __init__(self) -> None:
        self.events: list[OSEvent] = []

    def post(self, e: OSEvent, abort_check=None) -> None:  # noqa: ANN001, ARG002
        self.events.append(e)


@pytest.mark.parametrize(
    "text,expected_op,expected_sub",
    [
        ("open notepad and type hello world", "open_and_type", "hello world"),
        ("open notepad, type hi there and press enter", "open_and_type", "hi there"),
        ("open brave and search youtube for lofi beats", "browser_url", "youtube.com/results?search_query=lofi+beats"),
        ("open brave and play classical music on youtube", "browser_url", "youtube.com/results?search_query=classical+music"),
        ("open chrome and google python 3.15", "browser_url", "google.com/search?q=python+3.15"),
        ("open brave and open youtube", "browser_url", "https://www.youtube.com"),
    ],
)
def test_compound_planner_and_fast_actions_routing(text: str, expected_op: str, expected_sub: str) -> None:
    plan = compound_planner.match_compound_plan(text)
    assert plan is not None
    assert plan["kind"] == "compound"
    assert plan["op"] == expected_op
    joined = json.dumps(plan)
    assert expected_sub in joined

    fa = fast_actions.match_fast_action(text)
    assert fa is not None
    assert fa["kind"] == "compound"


def test_type_verified_refuses_self_focus_and_succeeds_with_ready_focus(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _SpyBackend()
    monkeypatch.setattr(compound_planner, "get_foreground_hwnd", lambda: 111)
    monkeypatch.setattr(compound_planner, "release_stuck_modifiers", lambda: 0)

    # Own HWND in front -> must refuse typing instead of faking ok=True
    monkeypatch.setattr(compound_planner, "is_focus_ready_for_typing", lambda fg, exclude_hwnds=(): (False, "self_focused"))
    ok, msg = compound_planner._type_verified("hello", own_hwnds=(111,), backend=spy)
    assert ok is False
    assert "self_focused" in msg
    assert spy.events == []

    # Valid external editable control -> types chunks cleanly + optional Return
    monkeypatch.setattr(compound_planner, "get_foreground_hwnd", lambda: 222)
    monkeypatch.setattr(compound_planner, "is_focus_ready_for_typing", lambda fg, exclude_hwnds=(): (True, "ok"))
    ok2, msg2 = compound_planner._type_verified("hello world", press_enter=True, own_hwnds=(111,), backend=spy)
    assert ok2 is True
    assert "11" in msg2
    assert spy.events[0] == OSEvent(kind="unicode", text="hello world")
    assert [e.kind for e in spy.events[1:]] == ["key_down", "key_up"]


def test_close_and_end_task_match_fast_actions_and_reaper_tree() -> None:
    for phrase in ("close brave", "end task brave", "kill brave", "force close chrome", "stop brave in background"):
        fa = fast_actions.match_fast_action(phrase)
        assert fa is not None
        assert fa["kind"] in ("close_app", "non_display")

    table = [
        (os.getpid(), 100, "python.exe"),
        (100, 1, "code.exe"),
        (200, 1, "antigravity.exe"),
        (300, 1, "brave.exe"),
        (301, 300, "brave.exe"),
        (302, 301, "brave.exe"),
    ]
    anc = process_reaper.ancestor_pids(table, seed_pid=os.getpid())
    assert os.getpid() in anc and 100 in anc
    tree = process_reaper.expand_process_tree({300}, table)
    assert tree == {300, 301, 302}
    assert 200 not in tree


def test_real_windows_headless_stop_app_if_available() -> None:
    if sys.platform != "win32":
        pytest.skip("Windows only")
    exe = shutil.which("waitfor.exe")
    if not exe:
        pytest.skip("waitfor.exe not available")
    proc = subprocess.Popen(
        [exe, "SkyBlitzReapTestSignal", "/t", "30"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    )
    try:
        mgr = non_display_manager.NonDisplayManager()
        cnt = mgr.count_app("waitfor")
        assert proc.pid in cnt.pids

        res = mgr.stop_app(proc.pid, force=True)
        assert res.ok is True
        assert res.stopped_count >= 1
        assert proc.wait(timeout=2) is not None
        assert proc.pid not in mgr.count_app("waitfor").pids
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=2)


def test_ws_client_send_frame_puts_binary_before_meta() -> None:
    q_ev: "queue.Queue" = queue.Queue()
    client = FreefallWSClient("ws://127.0.0.1:0/ws", q_ev)
    sent: list[object] = []
    client._connected = True
    client._clock_t0 = 0.0
    client._enqueue = lambda payload: sent.append(payload) or True  # type: ignore[method-assign]

    assert client.send_frame(b"\xff\xd8\xff\xe0test", 1280, 720) is True
    assert len(sent) == 2
    assert isinstance(sent[0], bytes)
    assert isinstance(sent[1], str)
    meta = json.loads(sent[1])
    assert meta["type"] == "media.frame.meta"
    assert meta["data"]["seq"] == 1


def test_ws_client_refuses_type_when_own_window_has_focus(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform != "win32":
        pytest.skip("Windows only")
    q_ev: "queue.Queue" = queue.Queue()
    client = FreefallWSClient("ws://127.0.0.1:0/ws", q_ev, mode="drive")
    client._clock_t0 = 0.0
    client.set_window_context(own_hwnds_fn=lambda: (999999,), target_hwnd_fn=lambda: None)
    monkeypatch.setattr(client, "_foreground_hwnd", lambda: 999999)

    res = client._execute_windows_command("cmd-1", 'type "hello"', "drive", 0.0)
    assert res["ok"] is False
    assert res["error"] in ("no_target_app", "self_focused")
