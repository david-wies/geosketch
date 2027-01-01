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

"""Tests of the status bar."""

import tkinter
import tkinter.font as tkfont
from tkinter import ttk
from unittest import mock

import pytest

from geometry.project import Project
from geometry.ui.status_bar import StatusBar
from geometry.utils.events import CANVAS_STALE, PROJECT_LOADED, EventBus


def _build(root: tkinter.Tk, width: int = 1012) -> tuple[StatusBar, Project, mock.Mock]:
    bus = EventBus()
    project = Project(bus)
    on_refresh = mock.Mock()
    status = StatusBar(root, project, bus, on_refresh)
    status.pack(side="bottom", fill="x")
    root.geometry(f"{width}x200")
    root.deiconify()
    root.update()
    return status, project, on_refresh


def _layout(status: StatusBar) -> tuple[int, ...]:
    status.update()
    return (status.winfo_height(), status.cursor_label.winfo_x(), status.title_label.winfo_x())


def test_shows_title_and_follows_the_events(tk_root: tkinter.Tk) -> None:
    status, project, _on_refresh = _build(tk_root)
    assert status.title_label.cget("text") == "Untitled"
    assert not status.dirty_label.winfo_ismapped()
    for event in (CANVAS_STALE, PROJECT_LOADED):
        project.metadata.title = event
        project.is_dirty = True
        project.bus.fire(event)
        tk_root.update()
        assert status.title_label.cget("text") == event
        assert status.dirty_label.winfo_ismapped()
    assert not status.stale_frame.winfo_ismapped()


def test_refresh_project_picks_up_a_save(tk_root: tkinter.Tk) -> None:
    status, project, _on_refresh = _build(tk_root)
    project.is_dirty = True
    status.refresh_project()
    project.save()
    status.refresh_project()
    tk_root.update()
    assert not status.dirty_label.winfo_ismapped()
    assert status.dirty_tooltip.text == "Unsaved changes"


def test_order_of_the_regions(tk_root: tkinter.Tk) -> None:
    status, project, _on_refresh = _build(tk_root)
    project.is_dirty = True
    status.refresh_project()
    status.show_stale(True)
    tk_root.update()
    widgets = (status.title_label, status.dirty_label, status.cursor_label, status.stale_frame)
    lefts = [widget.winfo_rootx() for widget in widgets]
    assert lefts == sorted(lefts)
    assert (
        status.stale_frame.winfo_rootx() + status.stale_frame.winfo_width()
        <= 1012 + tk_root.winfo_x()
    )


def test_cursor_format_and_stable_width(tk_root: tkinter.Tk) -> None:
    status, _project, _on_refresh = _build(tk_root)
    status.show_cursor((500000, 4649776.254))
    assert status.cursor_label.cget("text") == "E 500000.00, N 4649776.25"
    before = _layout(status), status.cursor_label.winfo_width()
    status.show_cursor((1.0, 2.0))
    assert (_layout(status), status.cursor_label.winfo_width()) == before
    status.show_cursor(None)
    assert status.cursor_label.cget("text") == ""
    assert (_layout(status), status.cursor_label.winfo_width()) == before


def test_stale_region_does_not_move_anything(tk_root: tkinter.Tk) -> None:
    status, _project, _on_refresh = _build(tk_root)
    fresh = _layout(status)
    status.show_stale(True)
    assert _layout(status) == fresh
    assert status.stale_frame.winfo_ismapped()
    status.show_stale(False)
    assert _layout(status) == fresh
    assert not status.stale_frame.winfo_ismapped()


@pytest.mark.parametrize("key", ["<Return>", "<KP_Enter>", "<space>"])
def test_refresh_link_works_from_the_keyboard(tk_root: tkinter.Tk, key: str) -> None:
    status, _project, on_refresh = _build(tk_root)
    status.show_stale(True)
    tk_root.update()
    assert str(tk_root.tk.call("tk_focusNext", str(tk_root))) == str(status.refresh_link)
    status.refresh_link.focus_force()
    tk_root.update()
    status.refresh_link.event_generate(key)
    tk_root.update()
    on_refresh.assert_called_once_with()


def test_hiding_the_focused_link_moves_the_focus(tk_root: tkinter.Tk) -> None:
    after = ttk.Button(tk_root, text="next")
    after.pack()
    status, _project, _on_refresh = _build(tk_root)
    status.show_stale(True)
    status.refresh_link.focus_force()
    tk_root.update()
    status.show_stale(False)
    tk_root.update()
    assert tk_root.focus_get() is after


def test_notice_hides_while_a_tk_dialog_has_the_focus(tk_root: tkinter.Tk) -> None:
    status, _project, _refresh = _build(tk_root)
    status.show_stale(True)
    # Like a message box, this widget is unknown to tkinter.
    tk_root.tk.call("toplevel", ".__tk__messagebox")
    tk_root.update()
    tk_root.tk.call("focus", "-force", ".__tk__messagebox")
    tk_root.update()
    assert str(tk_root.tk.call("focus")) == ".__tk__messagebox"
    status.show_stale(False)
    tk_root.update()
    assert not status.stale_frame.winfo_ismapped()


def test_title_whitespace_is_collapsed(tk_root: tkinter.Tk) -> None:
    status, project, _on_refresh = _build(tk_root)
    project.metadata.title = "  North\n\tfield   survey \n"
    status.refresh_project()
    assert status.title_label.cget("text") == "North field survey"
    assert status.title_tooltip.text == ""


@pytest.mark.parametrize("font_size", [9, 14])
def test_long_title_is_cut_off(tk_root: tkinter.Tk, font_size: int) -> None:
    tkfont.nametofont("TkDefaultFont", root=tk_root).configure(size=font_size)
    status, project, _on_refresh = _build(tk_root)
    # The narrowest the main window lets it get.
    tk_root.geometry(f"{status.winfo_reqwidth()}x200")
    tk_root.update()
    before = _layout(status), status.winfo_reqwidth()
    project.metadata.title = "Very long project title " * 40
    project.is_dirty = True
    status.refresh_project()
    tk_root.update()
    assert (_layout(status), status.winfo_reqwidth()) == before
    assert str(status.title_label.cget("text")).endswith("…")
    assert status.title_tooltip.text == project.metadata.title.strip()
    assert status.dirty_label.winfo_ismapped()
    assert status.dirty_label.winfo_rootx() < status.cursor_label.winfo_rootx()


def test_title_grows_again_with_the_window(tk_root: tkinter.Tk) -> None:
    status, project, _on_refresh = _build(tk_root, 500)
    project.metadata.title = "A project title that needs some room to be shown"
    status.refresh_project()
    tk_root.update()
    assert str(status.title_label.cget("text")).endswith("…")
    tk_root.geometry("1012x200")
    tk_root.update()
    assert status.title_label.cget("text") == project.metadata.title


@pytest.mark.parametrize("destroy_parent", [False, True])
def test_destroy_leaves_no_subscription_or_timer(tk_root: tkinter.Tk, destroy_parent: bool) -> None:
    bus = EventBus()
    before = len(tk_root.tk.call("after", "info"))
    frame = ttk.Frame(tk_root)
    frame.pack()
    project = Project(bus)
    # The project's own history subscribes too, and stays.
    own = {event: list(handlers) for event, handlers in bus._subscribers.items()}  # pylint: disable=protected-access
    status = StatusBar(frame, project, bus, mock.Mock())
    (frame if destroy_parent else status).destroy()
    assert len(tk_root.tk.call("after", "info")) == before
    assert bus._subscribers == own  # pylint: disable=protected-access
    bus.fire(CANVAS_STALE)
