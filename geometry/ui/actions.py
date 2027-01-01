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

"""What the menu, the toolbar and the keyboard shortcuts do."""

import tkinter as tk
import webbrowser
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import messagebox

from geometry.canvas.canvas_view import CanvasView
from geometry.models import GeoObject
from geometry.project import Project
from geometry.services.commands import CascadeDeleteCommand
from geometry.ui.project_files import ProjectFiles
from geometry.utils.version import APP_VERSION

__all__ = ["AppActions"]

# The spec sits at the repository root and is not part of the wheel.
_SPEC_PATH = Path(__file__).resolve().parents[2] / "spec" / "MVP.md"
_SPEC_URL = "https://github.com/david-wies/geosketch/blob/main/spec/MVP.md"

# A longer list would make the message box taller than the screen.
_MAX_LISTED = 15
_MAX_NAME_LENGTH = 60


def _describe(obj: GeoObject) -> str:
    """Return the type, ID and name of an object, with a very long name cut off."""
    name = obj.name
    if len(name) > _MAX_NAME_LENGTH:
        name = name[: _MAX_NAME_LENGTH - 3] + "..."
    return f"{obj.type.capitalize()} {obj.id} — {name}"


class AppActions:
    """The user's actions, each a method without arguments.

    Parameters
    ----------
    root : tk.Tk
        Parent of the dialogs.
    project : Project
        The open project.
    files : ProjectFiles
        The file commands.
    get_view : Callable[[], CanvasView]
        Returns the view of the active tab. Called again for every action.
    on_exit : Callable[[], None]
        Closes the application.

    Fields
    ------
    files : ProjectFiles
        New, Open, Save, Save As and Close.
    """

    def __init__(
        self,
        root: tk.Tk,
        project: Project,
        files: ProjectFiles,
        get_view: Callable[[], CanvasView],
        on_exit: Callable[[], None],
    ) -> None:
        self.files = files
        self._root = root
        self._project = project
        self._get_view = get_view
        self._on_exit = on_exit

    def undo(self) -> None:
        """Undo the newest change, if there is one."""
        self._project.undo()

    def redo(self) -> None:
        """Repeat the change that was undone last, if there is one."""
        self._project.redo()

    def delete_selection(self) -> None:
        """Delete the selected object and its dependents, after the user confirms."""
        project = self._project
        root_id = project.selection
        if root_id is None:
            return
        dependents = project.dep_graph.dependents_of(root_id) - {root_id}
        doomed = [project.objects[root_id]]
        doomed += [obj for obj_id, obj in project.objects.items() if obj_id in dependents]
        if self._confirm_delete(doomed):
            project.execute(
                CascadeDeleteCommand(project.objects, project.dep_graph, project.bus, root_id)
            )

    def _confirm_delete(self, doomed: Sequence[GeoObject]) -> bool:
        """Show what will be deleted, the selected object first, and ask to go on."""
        count = len(doomed)
        question = "Delete this object?" if count == 1 else f"Delete these {count} objects?"
        lines = [_describe(obj) for obj in doomed[:_MAX_LISTED]]
        if count > _MAX_LISTED:
            lines.append(f"... and {count - _MAX_LISTED} more")
        return messagebox.askokcancel(
            "Delete and cascade?",
            "\n".join([question, "", *lines, "", "This action can be undone with Ctrl+Z."]),
            default=messagebox.CANCEL,
            icon=messagebox.WARNING,
            parent=self._root,
        )

    def deselect(self) -> None:
        """Clear the selection, if there is one."""
        if self._project.selection is not None:
            self._project.select(None)

    def refresh(self) -> None:
        """Redraw the canvas."""
        self._get_view().full_redraw()

    def fit_to_scene(self) -> None:
        """Show the whole scene."""
        self._get_view().fit_to_scene()

    def zoom_in(self) -> None:
        """Zoom in one step."""
        self._get_view().zoom_in()

    def zoom_out(self) -> None:
        """Zoom out one step."""
        self._get_view().zoom_out()

    def toggle_grid(self) -> None:
        """Show or hide the grid."""
        view = self._get_view()
        view.set_grid_visible(not view.grid_visible)

    def toggle_pan(self) -> None:
        """Switch the pan tool on or off."""
        self._get_view().toggle_pan()

    def toggle_zoom_tool(self) -> None:
        """Switch the tool that zooms to a rectangle on or off."""
        self._get_view().toggle_zoom_tool()

    def show_about(self) -> None:
        """Show the name, version and license of the application."""
        messagebox.showinfo(
            "About GeoSketch",
            f"GeoSketch\nVersion {APP_VERSION}\n\nApache License 2.0",
            parent=self._root,
        )

    def open_spec(self) -> None:
        """Open the product specification in the web browser."""
        location = _SPEC_PATH.as_uri() if _SPEC_PATH.is_file() else _SPEC_URL
        try:
            opened = webbrowser.open(location)
        except webbrowser.Error, OSError:
            opened = False
        if not opened:
            messagebox.showerror(
                "Cannot open the browser",
                f"The specification is at:\n\n{location}",
                parent=self._root,
            )

    def exit(self) -> None:
        """Close the application, after offering to save unsaved changes.

        Only rings the bell while a modal dialog is open. The window manager can still
        ask to close the window then, and the dialog would outlive its parent.
        """
        if self._root.tk.call("grab", "current", self._root):
            self._root.bell()
            return
        if self.files.confirm_discard():
            self._on_exit()
