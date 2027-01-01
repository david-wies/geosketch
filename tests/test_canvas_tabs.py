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

"""Tests of the canvas tab host, with the 2D view replaced by a double."""

import tkinter
from unittest import mock

import pytest

from geometry.canvas.canvas_view import CanvasView
from geometry.project import Project
from geometry.ui.canvas_tabs import CanvasTabController
from geometry.utils.events import CANVAS_STALE, PROJECT_LOADED, SELECTION_CHANGED, EventBus


@pytest.fixture(name="view_class")
def fixture_view_class(monkeypatch: pytest.MonkeyPatch) -> mock.MagicMock:
    fake = mock.create_autospec(CanvasView)
    monkeypatch.setattr("geometry.ui.canvas_tabs.CanvasView", fake)
    return fake


def _build(root: tkinter.Tk, bus: EventBus) -> CanvasTabController:
    return CanvasTabController(root, Project(bus), bus)


def _fire_all(bus: EventBus) -> None:
    bus.fire(CANVAS_STALE)
    bus.fire(SELECTION_CHANGED, obj_id="pt_001")
    bus.fire(PROJECT_LOADED)


def test_has_only_the_2d_tab(tk_root: tkinter.Tk, view_class: mock.MagicMock) -> None:
    tabs = _build(tk_root, EventBus())
    assert [tabs.tab(tab, "text") for tab in tabs.tabs()] == ["2D"]
    assert tabs.active_view is view_class.return_value


def test_passes_callbacks_to_view(tk_root: tkinter.Tk, view_class: mock.MagicMock) -> None:
    bus = EventBus()
    project = Project(bus)
    callbacks = {
        "on_cursor_move": mock.Mock(),
        "on_stale_change": mock.Mock(),
        "on_tool_change": mock.Mock(),
    }
    CanvasTabController(tk_root, project, bus, **callbacks)
    assert view_class.call_args.args[1] is project
    assert view_class.call_args.kwargs == callbacks


def test_callbacks_are_optional(tk_root: tkinter.Tk, view_class: mock.MagicMock) -> None:
    _build(tk_root, EventBus())
    assert view_class.call_args.kwargs == {
        "on_cursor_move": None,
        "on_stale_change": None,
        "on_tool_change": None,
    }


def test_forwards_bus_events(tk_root: tkinter.Tk, view_class: mock.MagicMock) -> None:
    bus = EventBus()
    _build(tk_root, bus)
    view = view_class.return_value
    _fire_all(bus)
    view.mark_stale.assert_called_once_with()
    view.blit_selection.assert_called_once_with(obj_id="pt_001")
    view.show_new_project.assert_called_once_with()
    view.full_redraw.assert_not_called()


def test_tab_activation_redraws_if_stale(tk_root: tkinter.Tk, view_class: mock.MagicMock) -> None:
    tabs = _build(tk_root, EventBus())
    tabs.pack()
    tk_root.update()
    view = view_class.return_value
    view.redraw_if_stale.reset_mock()
    tabs.event_generate("<<NotebookTabChanged>>")
    view.redraw_if_stale.assert_called_once_with()


def test_teardown_unsubscribes_and_is_idempotent(
    tk_root: tkinter.Tk, view_class: mock.MagicMock
) -> None:
    bus = EventBus()
    tabs = _build(tk_root, bus)
    tabs.teardown()
    tabs.teardown()
    view = view_class.return_value
    view.teardown.assert_called_once_with()
    _fire_all(bus)
    view.mark_stale.assert_not_called()
    view.blit_selection.assert_not_called()
    view.show_new_project.assert_not_called()


def test_destroying_the_root_tears_down_first(
    tk_root: tkinter.Tk, view_class: mock.MagicMock
) -> None:
    bus = EventBus()
    tabs = _build(tk_root, bus)
    view = view_class.return_value
    alive_at_teardown: list[int] = []
    view.teardown.side_effect = lambda: alive_at_teardown.append(tabs.winfo_exists())
    tk_root.destroy()
    assert alive_at_teardown == [1]
    _fire_all(bus)
    view.mark_stale.assert_not_called()
