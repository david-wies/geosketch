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

"""Tests of the main window layout, with real widget geometry."""

import dataclasses
import logging
import tkinter
from collections.abc import Callable, Iterator
from pathlib import Path
from tkinter import ttk
from unittest import mock

import numpy as np
import pytest

from geometry.models import Point
from geometry.services.commands import CreateObjectCommand
from geometry.ui.main_window import MainWindow
from geometry.ui.side_panel import COLLAPSED_WIDTH, MIN_EXPANDED_WIDTH, SidePanel
from geometry.ui.status_bar import StatusBar
from geometry.utils.events import EventBus, EventHandler
from tests.project_files import sample_document


class RecordingBus(EventBus):
    """EventBus that keeps the live subscriptions visible."""

    def __init__(self) -> None:
        super().__init__()
        self.live: list[tuple[str, EventHandler]] = []

    def subscribe(self, event: str, handler: EventHandler) -> None:
        super().subscribe(event, handler)
        self.live.append((event, handler))

    def unsubscribe(self, event: str, handler: EventHandler) -> None:
        super().unsubscribe(event, handler)
        self.live.remove((event, handler))


@pytest.fixture(name="window")
def fixture_window(tk_root: tkinter.Tk, monkeypatch: pytest.MonkeyPatch) -> Iterator[MainWindow]:
    monkeypatch.setattr("geometry.ui.main_window.EventBus", RecordingBus)
    main_window = MainWindow(tk_root)
    tk_root.deiconify()
    tk_root.update()
    yield main_window
    main_window.close()


def _widths(window: MainWindow) -> tuple[int, int, int]:
    window.root.update()
    return (
        window.left_panel.winfo_width(),
        window.canvas_tabs.winfo_width(),
        window.right_panel.winfo_width(),
    )


def _resize(window: MainWindow, width: int) -> None:
    window.root.geometry(f"{width}x800")
    window.root.update()


def _press_sash(window: MainWindow, index: int, button: int = 1) -> None:
    x, _ = window.panes.sash_coord(index)
    window.panes.event_generate(f"<ButtonPress-{button}>", x=x + 2, y=300)
    # Tk settles the press when idle, which is before the pointer can move.
    window.root.update()


def _drag_sash(window: MainWindow, index: int, x: int, button: int = 1) -> None:
    _press_sash(window, index, button)
    window.panes.sash_place(index, x, 1)
    window.root.update()
    window.panes.event_generate(f"<ButtonRelease-{button}>")
    window.root.update()


def _view_subscriptions(window: MainWindow) -> list[str]:
    assert isinstance(window.bus, RecordingBus)
    view = window.canvas_tabs.active_view
    return [e for e, h in window.bus.live if getattr(h, "__self__", None) is view]


def _add_point(window: MainWindow) -> str:
    """Add a copy of a point of the sample project and return its ID."""
    project = window.project
    point = dataclasses.replace(project.objects["pt_001"], id=project.next_id("pt"))
    project.execute(CreateObjectCommand(project.objects, project.dep_graph, project.bus, point))
    return point.id


def test_title_size_and_initial_columns(window: MainWindow) -> None:
    assert window.root.title() == "GeoSketch"
    assert (window.root.winfo_width(), window.root.winfo_height()) == (1280, 800)
    left, centre, right = _widths(window)
    assert (left, right) == (280, 320)
    assert centre > 600


def test_resize_gives_the_width_to_the_centre(window: MainWindow) -> None:
    _, centre, _ = _widths(window)
    _resize(window, 1500)
    assert _widths(window) == (280, centre + 220, 320)


def test_minimum_size_keeps_both_panels_and_the_canvas(window: MainWindow) -> None:
    min_width, _ = window.root.minsize()
    _resize(window, min_width)
    left, centre, right = _widths(window)
    assert (left, right) == (280, 320)
    assert centre >= 400


@pytest.fixture(name="set_dpi")
def fixture_set_dpi(tk_root: tkinter.Tk) -> Iterator[Callable[[int], None]]:
    """Return a function that sets the screen density, which all Tk roots share."""
    scaling = tk_root.tk.call("tk", "scaling")
    yield lambda dpi: tk_root.tk.call("tk", "scaling", dpi / 72)
    other_root = tkinter.Tk()
    other_root.tk.call("tk", "scaling", scaling)
    other_root.destroy()


@pytest.mark.parametrize("font", ["TkDefaultFont", "Helvetica 10", "Courier 12"])
@pytest.mark.parametrize("dpi", [96, 144, 192, 288])
def test_every_control_fits_in_the_smallest_window(
    tk_root: tkinter.Tk,
    set_dpi: Callable[[int], None],
    monkeypatch: pytest.MonkeyPatch,
    dpi: int,
    font: str,
) -> None:
    set_dpi(dpi)
    # As an X resource of the user does.
    tk_root.option_add("*Button.font", font)
    # In some fonts the stale symbol is wider than the normal one.
    monkeypatch.setattr("geometry.canvas.canvas_view._STALE_TEXT", "●● Refresh")
    window = MainWindow(tk_root)
    tk_root.geometry("100x100")
    tk_root.deiconify()
    tk_root.update()
    toolbar = window.canvas_tabs.active_view.toolbar
    toolbar.show_stale()
    tk_root.update()
    kinds = (tkinter.Button, tkinter.Checkbutton)
    buttons = [child for child in toolbar.pack_slaves() if isinstance(child, kinds)]
    assert len(buttons) == 7
    for button in buttons:
        assert button.winfo_ismapped()
        assert button.winfo_width() >= max(32, button.winfo_reqwidth())
        assert button.winfo_height() >= max(32, button.winfo_reqheight())
    for panel in (window.left_panel, window.right_panel):
        assert panel.button.winfo_reqwidth() <= panel.button.winfo_width()
        assert panel.button.winfo_reqheight() <= panel.button.winfo_height()
    assert (window.left_panel.winfo_width(), window.right_panel.winfo_width()) == (280, 320)
    # Nor can a drag of the sash cut a button off.
    _drag_sash(window, 0, 5000)
    assert window.canvas_tabs.winfo_width() >= window.canvas_tabs.min_width
    window.close()


def test_ttk_controls_have_a_solid_focus_outline(window: MainWindow) -> None:
    style = ttk.Style(window.root)
    for name in (window.left_panel.button.cget("style"), "TNotebook.Tab"):
        assert style.lookup(name, "focusthickness") == 2
        assert style.lookup(name, "focuscolor") == "black"
        assert style.lookup(name, "focussolid")


def test_minimum_size_leaves_room_for_the_status_bar(tk_root: tkinter.Tk) -> None:
    with mock.patch.object(StatusBar, "winfo_reqwidth", return_value=1400):
        window = MainWindow(tk_root)
    assert tk_root.minsize()[0] == 1400
    window.close()


def test_window_cannot_be_smaller_than_its_minimum(window: MainWindow) -> None:
    window.root.geometry("100x100")
    window.root.update()
    assert (window.root.winfo_width(), window.root.winfo_height()) == (1012, 600)


def test_a_drag_cannot_squeeze_the_canvas(window: MainWindow) -> None:
    _drag_sash(window, 0, 5000)
    assert _widths(window)[1] >= 400


@pytest.mark.parametrize("name", ["left_panel", "right_panel"])
def test_collapse_and_expand_restores_width(window: MainWindow, name: str) -> None:
    panel: SidePanel = getattr(window, name)
    before = _widths(window)
    panel.button.invoke()
    window.root.update()
    assert panel.collapsed
    assert panel.winfo_width() == COLLAPSED_WIDTH
    assert not panel.body.winfo_ismapped()
    assert panel.button.winfo_ismapped()
    assert panel.button.winfo_width() >= 32
    assert panel.button.winfo_height() >= 32
    assert _widths(window)[1] > before[1]

    panel.button.invoke()
    assert _widths(window) == before
    assert panel.body.winfo_ismapped()


def test_chevrons_mirror_and_flip(window: MainWindow) -> None:
    left, right = window.left_panel, window.right_panel
    # Each sits on the side of the panel that faces the canvas.
    for panel, is_right_half in ((left, True), (right, False)):
        place = panel.button.winfo_rootx() - panel.winfo_rootx()
        assert (place > panel.winfo_width() / 2) is is_right_half
    assert (left.button.cget("text"), right.button.cget("text")) == ("‹", "›")
    left.collapse()
    right.collapse()
    assert (left.button.cget("text"), right.button.cget("text")) == ("›", "‹")


def test_repeated_collapse_and_expand_are_no_ops(window: MainWindow) -> None:
    panel = window.left_panel
    panel.expand()
    panel.collapse()
    window.root.update()
    panel.collapse()
    panel.expand()
    assert _widths(window)[0] == 280


def test_expand_restores_a_dragged_width(window: MainWindow) -> None:
    _drag_sash(window, 0, 350)
    dragged = _widths(window)[0]
    assert dragged != 280
    window.left_panel.collapse()
    window.root.update()
    window.left_panel.expand()
    assert _widths(window)[0] == dragged


def test_sash_drag_respects_minimum_panel_width(window: MainWindow) -> None:
    _drag_sash(window, 0, 10)
    assert _widths(window)[0] == MIN_EXPANDED_WIDTH
    assert not window.left_panel.collapsed


def test_expand_restores_the_chosen_width_after_a_squeeze(window: MainWindow) -> None:
    _resize(window, 1600)
    _drag_sash(window, 0, 600)
    chosen = _widths(window)[0]
    _resize(window, window.root.minsize()[0])
    assert _widths(window)[0] < chosen
    # A click on the sash chooses nothing.
    _press_sash(window, 0)
    window.panes.event_generate("<ButtonRelease-1>")
    window.left_panel.collapse()
    window.root.update()
    _resize(window, 1600)
    window.left_panel.expand()
    assert _widths(window)[0] == chosen


@pytest.mark.parametrize(
    ("sash", "x", "squeezed", "width"), [(0, 600, "right_panel", 320), (1, 100, "left_panel", 280)]
)
def test_a_drag_of_the_other_sash_does_not_change_the_remembered_width(
    window: MainWindow, sash: int, x: int, squeezed: str, width: int
) -> None:
    panel: SidePanel = getattr(window, squeezed)
    _drag_sash(window, sash, x)
    assert panel.winfo_width() < width
    panel.collapse()
    window.root.update()
    _resize(window, 1900)
    panel.expand()
    window.root.update()
    assert panel.winfo_width() == width


@pytest.mark.parametrize("button", [1, 2])
@pytest.mark.parametrize("collapsed", [None, 0, 1])
@pytest.mark.parametrize("step", [-40, 4])
@pytest.mark.parametrize("sash", [0, 1])
def test_a_quick_drag_moves_only_its_own_panel(
    window: MainWindow, sash: int, step: int, collapsed: int | None, button: int
) -> None:
    panels = (window.left_panel, window.right_panel)
    if collapsed is not None:
        panels[collapsed].collapse()
    window.root.update()
    expected = [panel.winfo_width() for panel in panels]
    growth = step if sash == 0 else -step
    if collapsed != sash:
        expected[sash] += growth
    elif growth > 0:
        expected[sash] = MIN_EXPANDED_WIDTH

    x = window.panes.sash_coord(sash)[0] + 2
    # Nothing is idle between these events, as when the program is busy.
    window.panes.event_generate(f"<ButtonPress-{button}>", x=x, y=300)
    window.panes.event_generate(f"<B{button}-Motion>", x=x, y=300)
    window.panes.event_generate(f"<B{button}-Motion>", x=x + step, y=300)
    window.panes.event_generate(f"<ButtonRelease-{button}>", x=x + step, y=300)
    window.root.update()
    assert [panel.winfo_width() for panel in panels] == expected


def test_a_steady_drag_does_not_wait_for_the_canvas(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    x = window.panes.sash_coord(0)[0] + 2
    window.panes.event_generate("<ButtonPress-1>", x=x, y=300)
    window.panes.event_generate("<B1-Motion>", x=x + 5, y=300)
    settle = mock.Mock()
    monkeypatch.setattr(window.panes, "update_idletasks", settle)
    for step in (10, 15, 20):
        window.panes.event_generate("<B1-Motion>", x=x + step, y=300)
    settle.assert_not_called()


def test_collapse_before_the_first_layout_keeps_the_initial_width(tk_root: tkinter.Tk) -> None:
    window = MainWindow(tk_root)
    window.left_panel.collapse()
    window.left_panel.expand()
    tk_root.deiconify()
    assert _widths(window)[0] == 280
    window.close()


@pytest.mark.parametrize("button", [1, 2])
def test_dragging_a_collapsed_panel_expands_it(window: MainWindow, button: int) -> None:
    window.left_panel.collapse()
    window.root.update()
    _drag_sash(window, 0, 360, button)
    assert not window.left_panel.collapsed
    assert window.left_panel.body.winfo_ismapped()
    assert window.left_panel.button.cget("text") == "‹"
    assert 350 <= _widths(window)[0] <= 360


def test_release_before_tk_applied_the_drag(window: MainWindow) -> None:
    window.left_panel.collapse()
    window.root.update()
    _press_sash(window, 0)
    window.panes.sash_place(0, 360, 1)
    window.panes.event_generate("<ButtonRelease-1>")
    assert not window.left_panel.collapsed
    assert 350 <= _widths(window)[0] <= 360


def test_short_drag_of_a_collapsed_panel_snaps_to_minimum(window: MainWindow) -> None:
    window.right_panel.collapse()
    window.root.update()
    _drag_sash(window, 1, window.panes.sash_coord(1)[0] - 20)
    assert not window.right_panel.collapsed
    assert _widths(window)[2] == MIN_EXPANDED_WIDTH


def test_click_on_the_sash_of_a_collapsed_panel_keeps_it_collapsed(window: MainWindow) -> None:
    window.left_panel.collapse()
    window.root.update()
    _press_sash(window, 0)
    window.panes.event_generate("<ButtonRelease-1>")
    assert window.left_panel.collapsed


@pytest.mark.parametrize("sequence", ["<Return>", "<KP_Enter>", "<space>"])
def test_chevron_works_from_the_keyboard(window: MainWindow, sequence: str) -> None:
    button = window.left_panel.button
    button.focus_force()
    window.root.update()
    button.event_generate(sequence)
    window.root.update()
    assert window.left_panel.collapsed


@pytest.mark.parametrize(
    ("sequence", "method"),
    [
        ("<Control-plus>", "zoom_in"),
        ("<Control-equal>", "zoom_in"),
        ("<Control-KP_Add>", "zoom_in"),
        ("<Control-minus>", "zoom_out"),
        ("<Control-KP_Subtract>", "zoom_out"),
        ("<Control-Key-0>", "fit_to_scene"),
        ("<Control-KP_0>", "fit_to_scene"),
    ],
)
def test_zoom_shortcuts(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, sequence: str, method: str
) -> None:
    spy = mock.Mock()
    monkeypatch.setattr(window.canvas_tabs.active_view, method, spy)
    # From the canvas, where matplotlib has key bindings of its own.
    widget = window.canvas_tabs.active_view.canvas.get_tk_widget()
    widget.focus_force()
    window.root.update()
    # Control with NumLock on, without which Tk reads keypad 0 as Insert.
    widget.event_generate(sequence, state=0x14)
    window.root.update()
    spy.assert_called_once_with()


def test_zoom_shortcuts_change_the_view(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("geometry.canvas.canvas_view._REDRAW_DELAY_MS", 0)
    view = window.canvas_tabs.active_view
    widget = view.canvas.get_tk_widget()
    widget.focus_force()
    window.root.update()

    def span_after(sequence: str) -> float:
        widget.event_generate(sequence, state=0x14)
        window.root.update()
        low, high = view.ax.get_xlim()
        return high - low

    fitted = span_after("<Control-Key-0>")
    assert span_after("<Control-plus>") == pytest.approx(fitted / 1.25)
    assert span_after("<Control-minus>") == pytest.approx(fitted)
    assert span_after("<Control-minus>") == pytest.approx(fitted * 1.25)
    assert span_after("<Control-Key-0>") == pytest.approx(fitted)


def test_project_changes_reach_the_canvas(window: MainWindow) -> None:
    view = window.canvas_tabs.active_view
    project = window.project
    project.load(sample_document())
    assert not view.is_stale
    point = project.objects["pt_001"]
    assert isinstance(point, Point)
    east_min, east_max = view.ax.get_xlim()
    assert east_min < point.easting < east_max

    scene = np.asarray(view.canvas.buffer_rgba()).copy()
    project.select("ci_001")
    assert not np.array_equal(np.asarray(view.canvas.buffer_rgba()), scene)
    assert not view.is_stale

    added = dataclasses.replace(point, id=project.next_id("pt"))
    project.execute(CreateObjectCommand(project.objects, project.dep_graph, project.bus, added))
    assert view.is_stale


def test_resize_redraws_a_stale_canvas(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> None:
    # The view waits for the window to hold still; with no delay, update() runs it.
    monkeypatch.setattr("geometry.canvas.canvas_view._REDRAW_DELAY_MS", 0)
    view = window.canvas_tabs.active_view
    widget = view.canvas.get_tk_widget()
    width = widget.winfo_width()
    view.mark_stale()
    _resize(window, 1400)
    window.root.update()
    assert widget.winfo_width() == width + 120
    assert not view.is_stale


def test_close_unsubscribes_and_destroys(window: MainWindow) -> None:
    assert len(_view_subscriptions(window)) == 3
    view = window.canvas_tabs.active_view
    window.close()
    window.close()
    assert view.canvas.is_closed
    assert not _view_subscriptions(window)
    with pytest.raises(tkinter.TclError):
        window.root.winfo_exists()


def test_destroying_the_root_directly_unsubscribes(window: MainWindow) -> None:
    window.root.destroy()
    assert not _view_subscriptions(window)
    window.close()


def test_window_manager_close_runs_close(window: MainWindow) -> None:
    command = window.root.protocol("WM_DELETE_WINDOW")
    window.root.tk.call(command)
    with pytest.raises(tkinter.TclError):
        window.root.winfo_exists()


def test_closing_with_unsaved_changes_can_be_cancelled(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tkinter.messagebox.askyesnocancel", mock.Mock(return_value=None))
    window.project.is_dirty = True
    window.root.tk.call(window.root.protocol("WM_DELETE_WINDOW"))
    assert window.root.winfo_exists()


def test_undo_controls_agree_with_the_history(window: MainWindow) -> None:
    def states() -> tuple[bool, ...]:
        edit, toolbar = window.menubar.edit, window.toolbar
        return (
            str(edit.entrycget("Undo", "state")) == "normal",
            not toolbar.buttons["undo"].instate(["disabled"]),
            str(edit.entrycget("Redo", "state")) == "normal",
            not toolbar.buttons["redo"].instate(["disabled"]),
        )

    project = window.project
    project.load(sample_document())
    assert states() == (False, False, False, False)
    added = _add_point(window)
    assert states() == (True, True, False, False)

    window.root.focus_force()
    window.root.update()
    window.root.event_generate("<Control-z>")
    window.root.update()
    assert added not in project.objects
    assert states() == (False, False, True, True)
    window.root.event_generate("<Control-y>")
    window.root.update()
    assert added in project.objects


def test_stale_marks_appear_and_refresh_clears_them(window: MainWindow) -> None:
    window.project.load(sample_document())
    with (
        mock.patch.object(window.toolbar, "show_stale") as toolbar_mark,
        mock.patch.object(window.status_bar, "show_stale") as status_mark,
    ):
        _add_point(window)
        window.toolbar.buttons["refresh"].invoke()
    assert toolbar_mark.mock_calls == [mock.call(True), mock.call(False)]
    assert status_mark.mock_calls == toolbar_mark.mock_calls


def test_escape_still_deselects_after_a_tooltip(window: MainWindow) -> None:
    window.project.load(sample_document())
    window.project.select("pt_001")
    window.root.focus_force()
    window.root.update()
    # The tooltip binds Escape on the window too, and removes only its own binding.
    button = window.toolbar.buttons["open"]
    button.event_generate("<Enter>")
    button.event_generate("<Leave>")
    window.root.event_generate("<Escape>")
    window.root.update()
    assert window.project.selection is None


def test_pan_button_drives_the_canvas_tool(window: MainWindow) -> None:
    pan, zoom = window.toolbar.buttons["pan"], window.toolbar.buttons["zoom"]
    pan.invoke()
    assert window.canvas_tabs.active_view.active_tool == "pan"
    assert pan.instate(["selected"])
    window.canvas_tabs.active_view.toolbar.zoom()
    assert zoom.instate(["selected"])
    assert pan.instate(["!selected"])


def test_toolbar_undo_redo_and_zoom(window: MainWindow) -> None:
    window.project.load(sample_document())
    added = _add_point(window)
    window.toolbar.buttons["undo"].invoke()
    assert added not in window.project.objects
    window.toolbar.buttons["redo"].invoke()
    assert added in window.project.objects
    window.toolbar.buttons["zoom"].invoke()
    assert window.canvas_tabs.active_view.active_tool == "zoom"


def test_status_bar_follows_the_canvas(window: MainWindow) -> None:
    window.project.load(sample_document())
    _add_point(window)
    window.root.update()
    status_bar, view = window.status_bar, window.canvas_tabs.active_view
    assert status_bar.stale_frame.winfo_ismapped()
    status_bar.refresh_link.invoke()
    window.root.update()
    assert not view.is_stale
    assert not status_bar.stale_frame.winfo_ismapped()

    widget = view.canvas.get_tk_widget()
    widget.event_generate("<Motion>", x=widget.winfo_width() // 2, y=widget.winfo_height() // 2)
    window.root.update()
    assert str(status_bar.cursor_label.cget("text")).startswith("E ")


def test_view_menu_toggles_the_named_panel(window: MainWindow) -> None:
    left, right = window.left_panel, window.right_panel
    window.menubar.view.invoke("Toggle left panel")
    assert (left.collapsed, right.collapsed) == (True, False)
    window.menubar.view.invoke("Toggle left panel")
    window.menubar.view.invoke("Toggle right panel")
    assert (left.collapsed, right.collapsed) == (False, True)


def test_save_and_open_update_the_title(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "survey.json"
    monkeypatch.setattr("tkinter.filedialog.asksaveasfilename", mock.Mock(return_value=str(path)))
    window.project.load(sample_document())
    _add_point(window)
    window.root.update()
    assert window.status_bar.dirty_label.winfo_ismapped()
    window.toolbar.buttons["save"].invoke()
    window.root.update()
    assert window.root.title() == "survey.json - GeoSketch"
    assert not window.project.is_dirty
    assert not window.status_bar.dirty_label.winfo_ismapped()
    window.files.close_project()
    assert window.root.title() == "GeoSketch"
    assert not window.project.objects

    monkeypatch.setattr("tkinter.filedialog.askopenfilename", mock.Mock(return_value=str(path)))
    window.toolbar.buttons["open"].invoke()
    assert window.root.title() == "survey.json - GeoSketch"
    assert window.project.objects


def test_icon_is_shrunk(tk_root: tkinter.Tk, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = mock.Mock(wraps=tk_root.iconphoto)
    monkeypatch.setattr(tk_root, "iconphoto", spy)
    window = MainWindow(tk_root)
    default, icon = spy.call_args.args
    assert default is True
    assert 64 <= max(icon.width(), icon.height()) <= 128
    window.close()


@pytest.mark.parametrize("content", [None, b"not an image"])
def test_missing_or_damaged_icon_only_warns(
    tk_root: tkinter.Tk,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    content: bytes | None,
) -> None:
    icon = tmp_path / "icon.png"
    if content is not None:
        icon.write_bytes(content)
    monkeypatch.setattr("geometry.ui.main_window._ICON_PATH", icon)
    spy = mock.Mock()
    monkeypatch.setattr(tk_root, "iconphoto", spy)
    with caplog.at_level(logging.WARNING):
        window = MainWindow(tk_root)
    spy.assert_not_called()
    assert str(icon) in caplog.text
    window.close()
