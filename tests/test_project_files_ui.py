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

"""Tests of the file commands, with the dialogs replaced by mocks."""

import tkinter
from collections.abc import Iterator
from pathlib import Path
from typing import NoReturn
from unittest import mock

import pytest

from geometry.persistence.files import read_document, write_document
from geometry.project import Project, ProjectFormatError
from geometry.services.commands import CreateObjectCommand
from geometry.ui.project_files import ProjectFiles
from geometry.utils.events import PROJECT_LOADED, EventBus
from tests.builders import pt
from tests.project_files import sample_document


class Desk:
    """A :class:`ProjectFiles` with fake dialogs, which cancel unless told otherwise.

    Fields
    ------
    root : mock.Mock
        Stands in for the window.
    project : Project
        The open project.
    on_change : mock.Mock
        The change callback.
    files : ProjectFiles
        The object under test.
    message : mock.Mock
        Replaces the ``messagebox`` module.
    dialog : mock.Mock
        Replaces the ``filedialog`` module.
    """

    def __init__(self, message: mock.Mock, dialog: mock.Mock) -> None:
        self.root = mock.Mock(spec=tkinter.Misc)
        self.project = Project(EventBus())
        self.on_change = mock.Mock()
        self.files = ProjectFiles(self.root, self.project, self.on_change)
        self.message = message
        self.dialog = dialog
        message.askyesnocancel.return_value = None
        dialog.askopenfilename.return_value = ""
        dialog.asksaveasfilename.return_value = ""

    def edit(self) -> None:
        """Add a Point, which makes the project dirty."""
        project = self.project
        point = pt(project.next_id("pt"), 1.0, 2.0)
        project.execute(CreateObjectCommand(project.objects, project.dep_graph, project.bus, point))

    def open(self, path: Path) -> None:
        """Choose ``path`` in the Open dialog."""
        self.dialog.askopenfilename.return_value = str(path)
        self.files.open()

    def save_as(self, path: Path) -> bool:
        """Choose ``path`` in the Save As dialog."""
        self.dialog.asksaveasfilename.return_value = str(path)
        return self.files.save_as()

    def fail_on_load(self, error: Exception) -> None:
        """Make an event handler raise once another project is in place."""

        def handler(**_payload: object) -> NoReturn:
            raise error

        self.project.bus.subscribe(PROJECT_LOADED, handler)


@pytest.fixture(name="desk")
def fixture_desk() -> Iterator[Desk]:
    with (
        mock.patch("geometry.ui.project_files.messagebox", autospec=True) as message,
        mock.patch("geometry.ui.project_files.filedialog", autospec=True) as dialog,
    ):
        yield Desk(message, dialog)


@pytest.fixture(name="sample")
def fixture_sample(tmp_path: Path) -> Path:
    path = tmp_path / "sample.json"
    write_document(path, sample_document())
    return path


# ---------------------------------------------------------------------------
# Unsaved changes
# ---------------------------------------------------------------------------


def test_clean_project_is_discarded_without_asking(desk: Desk) -> None:
    assert desk.files.confirm_discard()
    desk.message.askyesnocancel.assert_not_called()


@pytest.mark.parametrize(("answer", "expected"), [(False, True), (None, False)])
def test_discard_or_cancel(desk: Desk, answer: bool | None, expected: bool) -> None:
    desk.edit()
    desk.project.metadata.title = "North field"
    desk.message.askyesnocancel.return_value = answer
    assert desk.files.confirm_discard() is expected
    call = desk.message.askyesnocancel.call_args
    assert call.args[1] == 'Save changes to "North field"?'
    assert call.kwargs["parent"] is desk.root
    desk.dialog.asksaveasfilename.assert_not_called()
    assert desk.project.is_dirty


def test_discard_after_saving(desk: Desk, tmp_path: Path) -> None:
    desk.edit()
    desk.message.askyesnocancel.return_value = True
    desk.dialog.asksaveasfilename.return_value = str(tmp_path / "new.json")
    assert desk.files.confirm_discard()
    assert [o["id"] for o in read_document(tmp_path / "new.json")["objects"]] == ["pt_001"]


def test_no_discard_if_the_save_dialog_is_cancelled(desk: Desk) -> None:
    desk.edit()
    desk.message.askyesnocancel.return_value = True
    assert not desk.files.confirm_discard()


def test_no_discard_if_the_save_fails(desk: Desk, tmp_path: Path) -> None:
    desk.edit()
    desk.message.askyesnocancel.return_value = True
    desk.dialog.asksaveasfilename.return_value = str(tmp_path / "gone" / "new.json")
    assert not desk.files.confirm_discard()
    assert desk.project.is_dirty


# ---------------------------------------------------------------------------
# New and Close
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["new", "close_project"])
def test_new_and_close_clear_the_scene(desk: Desk, sample: Path, command: str) -> None:
    desk.open(sample)
    desk.on_change.reset_mock()
    getattr(desk.files, command)()
    assert not desk.project.objects
    assert desk.files.path is None
    desk.on_change.assert_called_once_with()


@pytest.mark.parametrize("command", ["new", "close_project", "open"])
def test_cancelled_prompt_keeps_the_project(desk: Desk, sample: Path, command: str) -> None:
    desk.open(sample)
    desk.edit()
    desk.dialog.askopenfilename.reset_mock()
    objects = dict(desk.project.objects)
    getattr(desk.files, command)()
    assert desk.project.objects == objects
    assert desk.files.path == sample
    desk.dialog.askopenfilename.assert_not_called()


def test_new_forgets_the_path_when_a_handler_raises(desk: Desk, sample: Path) -> None:
    desk.open(sample)
    desk.fail_on_load(RuntimeError("handler"))
    with pytest.raises(RuntimeError, match="handler"):
        desk.files.new()
    assert desk.files.path is None


def test_refused_new_keeps_the_path(desk: Desk, sample: Path) -> None:
    desk.open(sample)
    with (
        mock.patch.object(desk.project, "new", side_effect=RuntimeError("change in progress")),
        pytest.raises(RuntimeError),
    ):
        desk.files.new()
    assert desk.files.path == sample


# ---------------------------------------------------------------------------
# Open
# ---------------------------------------------------------------------------


def test_open(desk: Desk, sample: Path) -> None:
    desk.open(sample)
    assert desk.project.metadata.title == "My Geometry Project"
    assert desk.files.path == sample
    assert not desk.project.is_dirty
    desk.on_change.assert_called_once_with()
    assert desk.dialog.askopenfilename.call_args.kwargs["parent"] is desk.root
    desk.message.showwarning.assert_not_called()


@pytest.mark.parametrize("cancelled", ["", ()])
def test_cancelled_open_dialog(desk: Desk, sample: Path, cancelled: object) -> None:
    desk.open(sample)
    before = desk.project.metadata
    desk.dialog.askopenfilename.return_value = cancelled
    desk.files.open()
    assert desk.project.metadata is before
    assert desk.files.path == sample


def test_open_shows_warnings(desk: Desk, tmp_path: Path) -> None:
    path = tmp_path / "newer.json"
    write_document(path, {**sample_document(), "version": "1.9"})
    desk.open(path)
    assert desk.files.path == path
    call = desk.message.showwarning.call_args
    assert "1.9" in call.args[1]
    assert call.kwargs["parent"] is desk.root


@pytest.mark.parametrize("content", [None, "{", "{}"], ids=["missing", "not json", "no project"])
def test_rejected_file_changes_nothing(
    desk: Desk, sample: Path, tmp_path: Path, content: str | None
) -> None:
    desk.open(sample)
    before = desk.project.metadata
    desk.on_change.reset_mock()
    bad = tmp_path / "bad.json"
    if content is not None:
        bad.write_text(content, encoding="utf-8")
    desk.open(bad)
    assert desk.project.metadata is before
    assert desk.files.path == sample
    desk.on_change.assert_not_called()
    call = desk.message.showerror.call_args
    assert str(bad) in call.args[1]
    assert call.kwargs["parent"] is desk.root


@pytest.mark.parametrize(
    "error", [RuntimeError("handler"), ProjectFormatError("handler"), OSError("handler")]
)
def test_path_follows_the_project_when_a_handler_raises(
    desk: Desk, sample: Path, tmp_path: Path, error: Exception
) -> None:
    old = tmp_path / "old.json"
    desk.edit()
    assert desk.save_as(old)
    old_content = old.read_bytes()
    desk.fail_on_load(error)
    desk.on_change.reset_mock()
    with pytest.raises(type(error), match="handler"):
        desk.open(sample)
    assert desk.project.metadata.title == "My Geometry Project"
    assert desk.files.path == sample
    desk.on_change.assert_called_once_with()
    desk.message.showerror.assert_not_called()
    assert desk.files.save()
    assert old.read_bytes() == old_content


# ---------------------------------------------------------------------------
# Save and Save As
# ---------------------------------------------------------------------------


def test_save_uses_the_path_without_asking(desk: Desk, sample: Path) -> None:
    desk.open(sample)
    desk.edit()
    desk.on_change.reset_mock()
    assert desk.files.save()
    assert len(read_document(sample)["objects"]) == len(desk.project.objects)
    assert not desk.project.is_dirty
    desk.dialog.asksaveasfilename.assert_not_called()
    desk.on_change.assert_called_once_with()


@pytest.mark.parametrize("cancelled", ["", ()])
def test_first_save_asks_for_a_file(desk: Desk, cancelled: object) -> None:
    desk.edit()
    desk.dialog.asksaveasfilename.return_value = cancelled
    assert not desk.files.save()
    assert desk.project.is_dirty
    assert desk.files.path is None
    options = desk.dialog.asksaveasfilename.call_args.kwargs
    assert options["parent"] is desk.root
    assert options["defaultextension"] == ".json"
    assert options["initialfile"] == "Untitled.json"


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("North field", "North field.json"),
        ("../etc/a:b", "_etc_a_b.json"),
        ("~root", "root.json"),
        (" . ", "Untitled.json"),
        ("", "Untitled.json"),
        ("a\nb\ud800", "a_b_.json"),
        ("ש" * 300, "ש" * 60 + ".json"),
    ],
)
def test_suggested_name_comes_from_the_title(desk: Desk, title: str, name: str) -> None:
    desk.project.metadata.title = title
    desk.files.save_as()
    assert desk.dialog.asksaveasfilename.call_args.kwargs["initialfile"] == name


def test_save_as_switches_to_the_new_file(desk: Desk, sample: Path, tmp_path: Path) -> None:
    desk.open(sample)
    content = sample.read_bytes()
    desk.edit()
    assert desk.save_as(tmp_path / "copy.json")
    assert desk.dialog.asksaveasfilename.call_args.kwargs["initialfile"] == "sample.json"
    assert desk.files.path == tmp_path / "copy.json"
    assert sample.read_bytes() == content


def test_failed_save_as_keeps_the_old_path(desk: Desk, sample: Path, tmp_path: Path) -> None:
    desk.open(sample)
    assert not desk.save_as(tmp_path / "gone" / "copy.json")
    assert desk.files.path == sample
    assert not desk.project.is_dirty
    assert "No such file" in desk.message.showerror.call_args.args[1]


def test_failed_write_keeps_the_file_and_the_dirty_flag(desk: Desk, sample: Path) -> None:
    desk.open(sample)
    desk.edit()
    content = sample.read_bytes()
    desk.on_change.reset_mock()
    with mock.patch("os.fsync", side_effect=OSError(28, "No space left on device")):
        assert not desk.files.save()
    assert sample.read_bytes() == content
    assert desk.project.is_dirty
    desk.on_change.assert_called_once_with()
    message = desk.message.showerror.call_args.args[1]
    assert message.endswith("No space left on device")
    assert desk.files.save()
    assert not desk.project.is_dirty


def test_project_that_cannot_be_saved(desk: Desk, sample: Path) -> None:
    desk.open(sample)
    desk.edit()
    content = sample.read_bytes()
    with mock.patch.object(desk.project, "save", side_effect=ValueError("object 'pt_001' is bad")):
        assert not desk.files.save()
    assert sample.read_bytes() == content
    assert desk.project.is_dirty
    assert "object 'pt_001' is bad" in desk.message.showerror.call_args.args[1]
