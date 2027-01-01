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

"""The menus of the main window and the keyboard shortcuts of their items."""

import tkinter as tk
from collections.abc import Callable
from typing import Any

from geometry.ui.actions import AppActions
from geometry.ui.side_panel import SidePanel
from geometry.utils.events import HISTORY_CHANGED, SELECTION_CHANGED, EventBus

# Keys that a text field uses itself, so they must not also act on the project.
_TEXT_CLASSES = frozenset({"Entry", "Text", "Spinbox", "TEntry", "TCombobox", "TSpinbox"})


def bind_shortcuts(root: tk.Tk, actions: AppActions) -> None:
    """Bind the shortcuts of the UI spec to the main window.

    Dialogs are windows of their own, so the shortcuts do not reach through them.

    Tk reports the capital letter for a shortcut typed with Caps Lock on, and the small
    one if Shift is held as well, so each letter is bound in both forms.

    Parameters
    ----------
    root : tk.Tk
        The main window.
    actions : AppActions
        What the shortcuts do.
    """
    always: tuple[tuple[tuple[str, ...], Callable[[], object]], ...] = (
        (("<Control-n>", "<Control-N>"), actions.files.new),
        (("<Control-o>", "<Control-O>"), actions.files.open),
        (("<Control-s>", "<Control-S>"), actions.files.save),
        (("<Control-Shift-S>", "<Control-Shift-s>"), actions.files.save_as),
        (("<F5>",), actions.refresh),
        (("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"), actions.zoom_in),
        (("<Control-minus>", "<Control-KP_Subtract>"), actions.zoom_out),
        (("<Control-Key-0>", "<Control-KP_0>"), actions.fit_to_scene),
    )
    outside_text: tuple[tuple[tuple[str, ...], Callable[[], object]], ...] = (
        (("<Control-z>", "<Control-Z>"), actions.undo),
        (("<Control-y>", "<Control-Y>"), actions.redo),
        (("<Control-Shift-Z>", "<Control-Shift-z>"), actions.redo),
        (("<Delete>", "<KP_Delete>"), actions.delete_selection),
        (("<Escape>",), actions.deselect),
    )
    for shortcuts, yields_to_text in ((always, False), (outside_text, True)):
        for sequences, action in shortcuts:
            for sequence in sequences:
                root.bind(sequence, _handler(action, yields_to_text=yields_to_text))


def _handler(
    action: Callable[[], object], *, yields_to_text: bool
) -> Callable[[tk.Event[tk.Misc]], None]:
    """Return an event handler that runs ``action``, unless a text field has the key."""

    def handle(event: tk.Event[tk.Misc]) -> None:
        if not (yields_to_text and event.widget.winfo_class() in _TEXT_CLASSES):
            action()

    return handle


class Menubar(tk.Menu):  # pylint: disable=too-many-ancestors
    """The File, Edit, View and Help menus.

    Undo and Redo are enabled while there is something to undo or redo, and Delete
    while an object is selected. Options stays disabled until its dialog exists (#44).

    Parameters
    ----------
    root : tk.Tk
        The main window, which shows the menus.
    bus : EventBus
        Bus on which the project announces its changes.
    actions : AppActions
        What the items do.
    left_panel, right_panel : SidePanel
        The side columns that the View menu shows and hides.

    Fields
    ------
    file, edit, view, help : tk.Menu
        The four menus.
    """

    def __init__(
        self,
        root: tk.Tk,
        bus: EventBus,
        actions: AppActions,
        left_panel: SidePanel,
        right_panel: SidePanel,
    ) -> None:
        super().__init__(root, tearoff=False)
        self._bus = bus
        files = actions.files

        self.file = self._add_menu("File")
        self.file.add_command(label="New", accelerator="Ctrl+N", command=files.new)
        self.file.add_command(label="Open…", accelerator="Ctrl+O", command=files.open)
        self.file.add_command(label="Save", accelerator="Ctrl+S", command=files.save)
        self.file.add_command(label="Save As…", accelerator="Ctrl+Shift+S", command=files.save_as)
        self.file.add_separator()
        self.file.add_command(label="Close", command=files.close_project)
        self.file.add_command(label="Exit", underline=1, command=actions.exit)

        self.edit = self._add_menu("Edit")
        self.edit.add_command(label="Undo", accelerator="Ctrl+Z", command=actions.undo)
        self.edit.add_command(label="Redo", accelerator="Ctrl+Y", command=actions.redo)
        self.edit.add_command(label="Delete", accelerator="Del", command=actions.delete_selection)
        self.edit.add_separator()
        self.edit.add_command(label="Options…", accelerator="Ctrl+,", state="disabled")

        self.view = self._add_menu("View")
        self.view.add_command(label="Refresh canvas", accelerator="F5", command=actions.refresh)
        self.view.add_command(
            label="Fit to extent", accelerator="Ctrl+0", command=actions.fit_to_scene
        )
        self.view.add_separator()
        self.view.add_command(label="Toggle grid", command=actions.toggle_grid)
        self.view.add_command(label="Toggle left panel", command=left_panel.toggle)
        self.view.add_command(label="Toggle right panel", command=right_panel.toggle)

        self.help = self._add_menu("Help")
        self.help.add_command(label="About", command=actions.show_about)
        self.help.add_command(label="Spec", command=actions.open_spec)

        self._show_history(can_undo=False, can_redo=False)
        self._show_selection(None)
        self._subscriptions = (
            (HISTORY_CHANGED, self._show_history),
            (SELECTION_CHANGED, self._show_selection),
        )
        for event, handler in self._subscriptions:
            bus.subscribe(event, handler)
        root.configure(menu=self)

    def destroy(self) -> None:
        """Unsubscribe from the bus, then destroy the menus."""
        for event, handler in self._subscriptions:
            self._bus.unsubscribe(event, handler)
        super().destroy()

    def _add_menu(self, label: str) -> tk.Menu:
        menu = tk.Menu(self, tearoff=False)
        self.add_cascade(label=label, underline=0, menu=menu)
        return menu

    def _enable(self, label: str, enabled: bool) -> None:
        self.edit.entryconfigure(label, state="normal" if enabled else "disabled")

    def _show_history(self, *, can_undo: bool, can_redo: bool, **_payload: Any) -> None:
        self._enable("Undo", can_undo)
        self._enable("Redo", can_redo)

    def _show_selection(self, obj_id: str | None) -> None:
        self._enable("Delete", obj_id is not None)
