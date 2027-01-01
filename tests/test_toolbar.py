# Copyright 2026 David Wies
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Tests of the application toolbar."""

import tkinter
from tkinter import ttk
from unittest import mock

import pytest

from geometry.ui.toolbar import AppToolbar, ToolbarCommands
from geometry.utils.events import HISTORY_CHANGED, EventBus

_NAMES = ("open", "save", "undo", "redo", "refresh", "pan", "zoom", "options")


def _commands(*, options: bool = True) -> tuple[ToolbarCommands, mock.Mock]:
    calls = mock.Mock()
    commands = ToolbarCommands(
        open=calls.open,
        save=calls.save,
        undo=calls.undo,
        redo=calls.redo,
        refresh=calls.refresh,
        toggle_pan=calls.pan,
        toggle_zoom_tool=calls.zoom,
        options=calls.options if options else None,
    )
    return commands, calls


def _build(
    root: tkinter.Tk, *, options: bool = True, bus: EventBus | None = None
) -> tuple[AppToolbar, mock.Mock]:
    commands, calls = _commands(options=options)
    toolbar = AppToolbar(root, bus or EventBus(), commands)
    toolbar.pack(fill="x")
    root.deiconify()
    root.update()
    return toolbar, calls


def _enable_history(bus: EventBus) -> None:
    bus.fire(HISTORY_CHANGED, can_undo=True, can_redo=True)


def _pending(root: tkinter.Tk) -> int:
    return len(root.tk.call("after", "info"))


def test_button_order_and_hit_area(tk_root: tkinter.Tk) -> None:
    toolbar, _calls = _build(tk_root)
    assert tuple(toolbar.buttons) == _NAMES
    lefts = [button.winfo_rootx() for button in toolbar.buttons.values()]
    assert lefts == sorted(lefts)
    for button in toolbar.buttons.values():
        assert button.winfo_width() >= 32
        assert button.winfo_height() >= 32
        assert str(button.cget("compound")) == "image"
        assert button.cget("text")
    assert toolbar.winfo_reqwidth() <= 1012


def test_buttons_run_their_commands(tk_root: tkinter.Tk) -> None:
    bus = EventBus()
    toolbar, calls = _build(tk_root, bus=bus)
    _enable_history(bus)
    for name, button in toolbar.buttons.items():
        button.invoke()
        assert calls.mock_calls[-1] == getattr(mock.call, name)()
    assert len(calls.mock_calls) == len(_NAMES)


@pytest.mark.parametrize("key", ["<Return>", "<KP_Enter>", "<space>"])
def test_keys_activate_the_focused_button(tk_root: tkinter.Tk, key: str) -> None:
    toolbar, calls = _build(tk_root)
    for name in ("open", "pan"):
        toolbar.buttons[name].focus_force()
        tk_root.update()
        toolbar.buttons[name].event_generate(key)
        tk_root.update()
    assert calls.mock_calls == [mock.call.open(), mock.call.pan()]


def test_enabled_buttons_are_in_the_tab_order(tk_root: tkinter.Tk) -> None:
    bus = EventBus()
    toolbar, _calls = _build(tk_root, bus=bus)
    _enable_history(bus)
    tk_root.update()
    order = [str(toolbar.buttons["open"])]
    for _ in _NAMES[1:]:
        order.append(str(tk_root.tk.call("tk_focusNext", order[-1])))
    assert order == [str(button) for button in toolbar.buttons.values()]


def test_undo_and_redo_follow_the_history_event(tk_root: tkinter.Tk) -> None:
    bus = EventBus()
    toolbar, calls = _build(tk_root, bus=bus)
    undo, redo = toolbar.buttons["undo"], toolbar.buttons["redo"]
    assert undo.instate(["disabled"]) and redo.instate(["disabled"])
    bus.fire(HISTORY_CHANGED, can_undo=True, can_redo=False)
    assert undo.instate(["!disabled"]) and redo.instate(["disabled"])
    redo.invoke()
    assert not calls.mock_calls
    bus.fire(HISTORY_CHANGED, can_undo=False, can_redo=True)
    assert undo.instate(["disabled"]) and redo.instate(["!disabled"])


def test_missing_options_command_disables_the_button(tk_root: tkinter.Tk) -> None:
    toolbar, _calls = _build(tk_root, options=False)
    assert toolbar.buttons["options"].instate(["disabled"])
    assert toolbar.tooltips["options"].text == "Options (not available yet)"


def test_tooltips(tk_root: tkinter.Tk) -> None:
    toolbar, _calls = _build(tk_root)
    assert [toolbar.tooltips[name].text for name in _NAMES] == [
        "Open (Ctrl+O)",
        "Save (Ctrl+S)",
        "Undo (Ctrl+Z)",
        "Redo (Ctrl+Y)",
        "Refresh canvas (F5)",
        "Pan",
        "Zoom to rectangle",
        "Options",
    ]


def test_stale_pulses_with_the_badge_and_one_timer(tk_root: tkinter.Tk) -> None:
    toolbar, _calls = _build(tk_root)
    refresh = toolbar.buttons["refresh"]
    before = _pending(tk_root)
    normal = (str(refresh.cget("image")), str(refresh.cget("style")))
    toolbar.show_stale(True)
    toolbar.show_stale(True)
    assert _pending(tk_root) == before + 1
    assert str(refresh.cget("image")) != normal[0]
    lit = str(refresh.cget("style"))
    assert lit != normal[1]
    done = tkinter.BooleanVar(tk_root)
    tk_root.after(900, done.set, True)
    tk_root.wait_variable(done)
    assert str(refresh.cget("style")) == normal[1]
    toolbar.show_stale(False)
    toolbar.show_stale(False)
    assert _pending(tk_root) == before
    assert (str(refresh.cget("image")), str(refresh.cget("style"))) == normal


def test_show_tool_sets_the_pressed_state_without_commands(tk_root: tkinter.Tk) -> None:
    toolbar, calls = _build(tk_root)
    pan, zoom = toolbar.buttons["pan"], toolbar.buttons["zoom"]
    toolbar.show_tool("pan")
    assert pan.instate(["selected"]) and zoom.instate(["!selected"])
    toolbar.show_tool("zoom")
    assert pan.instate(["!selected"]) and zoom.instate(["selected"])
    toolbar.show_tool(None)
    assert pan.instate(["!selected"]) and zoom.instate(["!selected"])
    assert not calls.mock_calls


def test_clicking_a_tool_waits_for_show_tool(tk_root: tkinter.Tk) -> None:
    toolbar, calls = _build(tk_root)
    pan = toolbar.buttons["pan"]
    assert isinstance(pan, ttk.Checkbutton)
    pan.invoke()
    assert calls.mock_calls == [mock.call.pan()]
    assert pan.instate(["!selected"])
    calls.pan.side_effect = lambda: toolbar.show_tool("pan")
    pan.invoke()
    assert pan.instate(["selected"])


@pytest.mark.parametrize("destroy_parent", [False, True])
def test_destroy_leaves_no_subscription_or_timer(tk_root: tkinter.Tk, destroy_parent: bool) -> None:
    bus = EventBus()
    before = _pending(tk_root)
    frame = ttk.Frame(tk_root)
    frame.pack()
    toolbar = AppToolbar(frame, bus, _commands()[0])
    toolbar.show_stale(True)
    (frame if destroy_parent else toolbar).destroy()
    assert _pending(tk_root) == before
    assert not bus._subscribers  # pylint: disable=protected-access
    _enable_history(bus)
