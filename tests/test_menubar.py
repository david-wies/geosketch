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

"""Tests of the menus and the keyboard shortcuts, with mocked actions."""

import tkinter
from collections.abc import Callable, Iterator
from tkinter import ttk
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

import pytest

from geometry.ui.menubar import Menubar, bind_shortcuts
from geometry.utils.events import HISTORY_CHANGED, SELECTION_CHANGED, EventBus

_CONTROL = 0x4
_SHIFT = 0x1
_CAPS_LOCK = 0x2


@pytest.fixture(name="shell")
def fixture_shell(tk_root: tkinter.Tk) -> Iterator[Any]:
    """Yield the menubar and everything it was given, all mocked except the bus."""
    shell = SimpleNamespace(
        root=tk_root, bus=EventBus(), actions=mock.Mock(), left=mock.Mock(), right=mock.Mock()
    )
    shell.menubar = Menubar(tk_root, shell.bus, shell.actions, shell.left, shell.right)
    bind_shortcuts(tk_root, shell.actions)
    tk_root.deiconify()
    tk_root.focus_force()
    tk_root.update()
    yield shell


def _items(menu: tkinter.Menu) -> list[tuple[str, str]]:
    """Return the label and the accelerator of each item, with "-" for a separator."""
    last = cast(int, menu.index("end"))
    return [
        ("-", "")
        if menu.type(index) == "separator"
        else (menu.entrycget(index, "label"), menu.entrycget(index, "accelerator"))
        for index in range(last + 1)
    ]


def _state(shell: Any, label: str) -> str:
    return str(shell.menubar.edit.entrycget(label, "state"))


def test_menus_list_the_items_of_the_spec(shell: Any) -> None:
    menubar = shell.menubar
    assert str(shell.root.cget("menu")) == str(menubar)
    titles = [menubar.entrycget(index, "label") for index in range(4)]
    assert titles == ["File", "Edit", "View", "Help"]
    assert _items(menubar.file) == [
        ("New", "Ctrl+N"),
        ("Open…", "Ctrl+O"),
        ("Save", "Ctrl+S"),
        ("Save As…", "Ctrl+Shift+S"),
        ("-", ""),
        ("Close", ""),
        ("Exit", ""),
    ]
    assert _items(menubar.edit) == [
        ("Undo", "Ctrl+Z"),
        ("Redo", "Ctrl+Y"),
        ("Delete", "Del"),
        ("-", ""),
        ("Options…", "Ctrl+,"),
    ]
    assert _items(menubar.view) == [
        ("Refresh canvas", "F5"),
        ("Fit to extent", "Ctrl+0"),
        ("-", ""),
        ("Toggle grid", ""),
        ("Toggle left panel", ""),
        ("Toggle right panel", ""),
    ]
    assert _items(menubar.help) == [("About", ""), ("Spec", "")]


@pytest.mark.parametrize(
    ("menu", "label", "target"),
    [
        ("file", "New", "actions.files.new"),
        ("file", "Open…", "actions.files.open"),
        ("file", "Save", "actions.files.save"),
        ("file", "Save As…", "actions.files.save_as"),
        ("file", "Close", "actions.files.close_project"),
        ("file", "Exit", "actions.exit"),
        ("edit", "Undo", "actions.undo"),
        ("edit", "Redo", "actions.redo"),
        ("edit", "Delete", "actions.delete_selection"),
        ("view", "Refresh canvas", "actions.refresh"),
        ("view", "Fit to extent", "actions.fit_to_scene"),
        ("view", "Toggle grid", "actions.toggle_grid"),
        ("view", "Toggle left panel", "left.toggle"),
        ("view", "Toggle right panel", "right.toggle"),
        ("help", "Spec", "actions.open_spec"),
        ("help", "About", "actions.show_about"),
    ],
)
def test_each_item_runs_its_action(shell: Any, menu: str, label: str, target: str) -> None:
    shell.bus.fire(HISTORY_CHANGED, can_undo=True, can_redo=True)
    shell.bus.fire(SELECTION_CHANGED, obj_id="pt_001")
    spy: Any = shell
    for name in target.split("."):
        spy = getattr(spy, name)
    items = getattr(shell.menubar, menu)
    # Tk finds an item by pattern, and the index makes sure that it is the right one.
    index = [name for name, _ in _items(items)].index(label)
    items.invoke(index)
    spy.assert_called_once_with()


def test_undo_and_redo_follow_the_history(shell: Any) -> None:
    assert (_state(shell, "Undo"), _state(shell, "Redo")) == ("disabled", "disabled")
    shell.bus.fire(HISTORY_CHANGED, can_undo=True, can_redo=False)
    assert (_state(shell, "Undo"), _state(shell, "Redo")) == ("normal", "disabled")
    shell.bus.fire(HISTORY_CHANGED, can_undo=False, can_redo=True)
    assert (_state(shell, "Undo"), _state(shell, "Redo")) == ("disabled", "normal")


def test_delete_follows_the_selection(shell: Any) -> None:
    assert _state(shell, "Delete") == "disabled"
    shell.bus.fire(SELECTION_CHANGED, obj_id="pt_001")
    assert _state(shell, "Delete") == "normal"
    shell.bus.fire(SELECTION_CHANGED, obj_id=None)
    assert _state(shell, "Delete") == "disabled"


def test_options_is_disabled_until_its_dialog_exists(shell: Any) -> None:
    assert _state(shell, "Options…") == "disabled"


@pytest.mark.parametrize(
    ("keysym", "state", "called"),
    [
        ("n", _CONTROL, "files.new"),
        ("o", _CONTROL, "files.open"),
        ("s", _CONTROL, "files.save"),
        ("S", _CONTROL | _SHIFT, "files.save_as"),
        ("z", _CONTROL, "undo"),
        ("y", _CONTROL, "redo"),
        ("Z", _CONTROL | _SHIFT, "redo"),
        ("Delete", 0, "delete_selection"),
        ("Escape", 0, "deselect"),
        ("F5", 0, "refresh"),
        # With Caps Lock on, the case of the letter is reversed.
        ("S", _CONTROL | _CAPS_LOCK, "files.save"),
        ("s", _CONTROL | _SHIFT | _CAPS_LOCK, "files.save_as"),
        ("Z", _CONTROL | _CAPS_LOCK, "undo"),
        ("z", _CONTROL | _SHIFT | _CAPS_LOCK, "redo"),
    ],
)
def test_each_shortcut_runs_only_its_action(
    shell: Any, keysym: str, state: int, called: str
) -> None:
    shell.root.event_generate("<KeyPress>", keysym=keysym, state=state)
    shell.root.update()
    assert shell.actions.mock_calls == [getattr(mock.call, called)()]


@pytest.mark.parametrize(
    "field",
    [tkinter.Entry, tkinter.Spinbox, tkinter.Text, ttk.Entry, ttk.Combobox, ttk.Spinbox],
)
def test_a_text_field_keeps_its_editing_keys(
    shell: Any, field: Callable[[tkinter.Tk], tkinter.Widget]
) -> None:
    entry = field(shell.root)
    entry.pack()
    entry.focus_force()
    shell.root.update()
    for keysym, state in (("Delete", 0), ("z", _CONTROL), ("y", _CONTROL), ("Escape", 0)):
        entry.event_generate("<KeyPress>", keysym=keysym, state=state)
    shell.root.update()
    assert not shell.actions.mock_calls
    entry.event_generate("<KeyPress>", keysym="s", state=_CONTROL)
    shell.root.update()
    shell.actions.files.save.assert_called_once_with()


def test_destroy_unsubscribes(shell: Any) -> None:
    shell.menubar.destroy()
    # A handler that is still subscribed would fail on the destroyed menu.
    shell.bus.fire(HISTORY_CHANGED, can_undo=True, can_redo=True)
    shell.bus.fire(SELECTION_CHANGED, obj_id="pt_001")
