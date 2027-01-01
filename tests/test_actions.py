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

"""Tests of the actions behind the menu, toolbar and shortcuts."""

import tkinter
import webbrowser
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest

from geometry.models import GeoObject
from geometry.project import Project
from geometry.services.commands import CreateObjectCommand
from geometry.ui.actions import AppActions
from geometry.ui.project_files import ProjectFiles
from geometry.utils.events import SELECTION_CHANGED, EventBus
from geometry.utils.version import APP_VERSION
from tests.builders import line, pt


class Stage:
    """An :class:`AppActions` whose window, files, view and dialogs are mocks.

    Fields
    ------
    root, files, view, get_view, on_exit : mock.Mock
        The collaborators.
    project : Project
        Holds the points ``pt_001`` and ``pt_002`` and the line between them.
    message : mock.Mock
        Replaces the ``messagebox`` module.
    actions : AppActions
        The object under test.
    """

    def __init__(self, message: mock.Mock) -> None:
        self.root = mock.Mock(spec=tkinter.Tk)
        # The answer of "grab current": no dialog is open.
        self.root.tk = mock.Mock()
        self.root.tk.call.return_value = ""
        self.project = Project(EventBus())
        self.files = mock.create_autospec(ProjectFiles, instance=True)
        self.view = mock.Mock()
        self.get_view = mock.Mock(return_value=self.view)
        self.on_exit = mock.Mock()
        self.message = message
        self.actions = AppActions(self.root, self.project, self.files, self.get_view, self.on_exit)
        for obj in (
            pt("pt_001", 0.0, 0.0),
            pt("pt_002", 5.0, 0.0),
            line("ln_001", "pt_001", "pt_002"),
        ):
            self.add(obj)

    def add(self, obj: GeoObject) -> None:
        """Create an object in the project."""
        project = self.project
        project.execute(CreateObjectCommand(project.objects, project.dep_graph, project.bus, obj))

    def question(self) -> str:
        """The text of the delete prompt."""
        return self.message.askokcancel.call_args.args[1]


@pytest.fixture(name="stage")
def fixture_stage() -> Iterator[Stage]:
    with mock.patch("geometry.ui.actions.messagebox", autospec=True) as message:
        message.askokcancel.return_value = False
        yield Stage(message)


def test_undo_and_redo(stage: Stage) -> None:
    stage.actions.undo()
    assert "ln_001" not in stage.project.objects
    stage.actions.redo()
    assert "ln_001" in stage.project.objects
    stage.actions.redo()


def test_delete_without_a_selection_does_nothing(stage: Stage) -> None:
    stage.actions.delete_selection()
    stage.message.askokcancel.assert_not_called()


def test_delete_lists_the_cascade_and_can_be_undone(stage: Stage) -> None:
    stage.project.select("pt_002")
    stage.message.askokcancel.return_value = True
    stage.actions.delete_selection()
    assert stage.question().splitlines() == [
        "Delete these 2 objects?",
        "",
        "Point pt_002 — pt_002",
        "Line ln_001 — ln_001",
        "",
        "This action can be undone with Ctrl+Z.",
    ]
    options = stage.message.askokcancel.call_args.kwargs
    assert options["default"] is stage.message.CANCEL
    assert options["parent"] is stage.root
    assert list(stage.project.objects) == ["pt_001"]
    assert stage.project.selection is None
    stage.actions.undo()
    assert set(stage.project.objects) == {"pt_001", "pt_002", "ln_001"}


def test_cancelled_delete_changes_nothing(stage: Stage) -> None:
    stage.project.select("ln_001")
    stage.project.is_dirty = False
    stage.actions.delete_selection()
    assert stage.question().startswith("Delete this object?")
    assert len(stage.project.objects) == 3
    assert stage.project.selection == "ln_001"
    assert not stage.project.is_dirty


def test_long_cascade_is_cut_off(stage: Stage) -> None:
    for number in range(2, 20):
        stage.add(line(f"ln_{number:03}", "pt_001", "pt_002"))
    stage.project.select("pt_001")
    stage.actions.delete_selection()
    lines = stage.question().splitlines()
    assert lines[0] == "Delete these 20 objects?"
    assert lines[2].startswith("Point pt_001")
    assert sum("—" in text for text in lines) == 15
    assert "... and 5 more" in lines


def test_long_name_is_cut_off(stage: Stage) -> None:
    stage.project.objects["ln_001"].name = "x" * 500
    stage.project.select("ln_001")
    stage.actions.delete_selection()
    assert "x" * 57 + "...\n" in stage.question()


def test_deselect_fires_only_with_a_selection(stage: Stage) -> None:
    stage.project.select("pt_001")
    handler = mock.Mock()
    stage.project.bus.subscribe(SELECTION_CHANGED, handler)
    stage.actions.deselect()
    stage.actions.deselect()
    handler.assert_called_once_with(obj_id=None)


@pytest.mark.parametrize(
    ("action", "method"),
    [
        ("refresh", "full_redraw"),
        ("fit_to_scene", "fit_to_scene"),
        ("zoom_in", "zoom_in"),
        ("zoom_out", "zoom_out"),
        ("toggle_pan", "toggle_pan"),
        ("toggle_zoom_tool", "toggle_zoom_tool"),
    ],
)
def test_view_actions_use_the_view_that_is_active_now(
    stage: Stage, action: str, method: str
) -> None:
    stage.get_view.assert_not_called()
    other = mock.Mock()
    stage.get_view.return_value = other
    getattr(stage.actions, action)()
    assert other.mock_calls == [getattr(mock.call, method)()]
    assert not stage.view.mock_calls


@pytest.mark.parametrize("visible", [True, False])
def test_toggle_grid(stage: Stage, visible: bool) -> None:
    stage.view.grid_visible = visible
    stage.actions.toggle_grid()
    stage.view.set_grid_visible.assert_called_once_with(not visible)


def test_about(stage: Stage) -> None:
    stage.actions.show_about()
    text = stage.message.showinfo.call_args.args[1]
    assert "GeoSketch" in text
    assert APP_VERSION in text
    assert "Apache License 2.0" in text


def test_spec_opens_from_the_checkout(stage: Stage) -> None:
    with mock.patch("webbrowser.open", return_value=True) as browser:
        stage.actions.open_spec()
    location = browser.call_args.args[0]
    assert location.startswith("file:///")
    assert location.endswith("/spec/MVP.md")
    stage.message.showerror.assert_not_called()


@pytest.mark.parametrize(
    "browser",
    [mock.Mock(return_value=False), mock.Mock(side_effect=webbrowser.Error("none"))],
    ids=["refused", "error"],
)
def test_spec_location_is_shown_without_a_browser(
    stage: Stage, monkeypatch: pytest.MonkeyPatch, browser: mock.Mock
) -> None:
    monkeypatch.setattr("geometry.ui.actions._SPEC_PATH", Path("/gone/MVP.md"))
    monkeypatch.setattr("webbrowser.open", browser)
    stage.actions.open_spec()
    url = "https://github.com/david-wies/geosketch/blob/main/spec/MVP.md"
    browser.assert_called_once_with(url)
    assert url in stage.message.showerror.call_args.args[1]


@pytest.mark.parametrize("confirmed", [True, False])
def test_exit_only_if_the_project_may_be_discarded(stage: Stage, confirmed: bool) -> None:
    stage.files.confirm_discard.return_value = confirmed
    stage.actions.exit()
    assert stage.on_exit.call_count == confirmed


def test_exit_waits_for_an_open_dialog(stage: Stage) -> None:
    stage.root.tk.call.return_value = ".__tk__messagebox"
    stage.actions.exit()
    stage.root.bell.assert_called_once_with()
    stage.files.confirm_discard.assert_not_called()
    stage.on_exit.assert_not_called()
