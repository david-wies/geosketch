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

"""Opening, saving and closing the project, with the dialogs this needs."""

import re
import tkinter as tk
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tkinter import filedialog, messagebox

from geometry.persistence.files import read_document, write_document
from geometry.persistence.schema import ProjectFormatError, shorten
from geometry.project import Project

__all__ = ["ProjectFiles"]

_FILE_TYPES = (("GeoSketch project", "*.json"), ("All files", "*"))
_UNTITLED = "Untitled"

# Characters that some file system forbids, and halves of surrogate pairs.
_UNSAFE_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\ud800-\udfff]')
# At most four bytes each, so the name stays below the usual limit of 255 bytes.
_MAX_NAME_LENGTH = 60


def _file_name(title: str) -> str:
    """Turn a project title into a file name that is valid on every system."""
    name = _UNSAFE_CHARACTERS.sub("_", title)[:_MAX_NAME_LENGTH]
    # Tk reads a leading ~ as a home folder, and a leading dot hides the file.
    return (name.strip(" .~") or _UNTITLED) + ".json"


def _reason(error: Exception) -> str:
    """Describe an error without the number and path that OSError adds."""
    return (error.strerror if isinstance(error, OSError) else None) or str(error)


class ProjectFiles:
    """The file side of the open project: its path and the file commands.

    Parameters
    ----------
    root : tk.Misc
        Parent of the dialogs.
    project : Project
        The open project.
    on_change : Callable[[], None]
        Called when :attr:`path` or ``project.is_dirty`` may have changed without an
        event on the bus. While ``PROJECT_LOADED`` is delivered, :attr:`path` is
        still that of the previous project; this call follows when it is up to date.

    Fields
    ------
    path : Path | None
        File of the open project, or None if it has none yet. Read-only property.
    """

    def __init__(self, root: tk.Misc, project: Project, on_change: Callable[[], None]) -> None:
        self._root = root
        self._project = project
        self._on_change = on_change
        self._path: Path | None = None

    @property
    def path(self) -> Path | None:
        """File of the open project, or None if it has none yet."""
        return self._path

    def confirm_discard(self) -> bool:
        """Offer to save unsaved changes. Return False if the project must stay open."""
        if not self._project.is_dirty:
            return True
        title = shorten(self._project.metadata.title or _UNTITLED)
        answer = messagebox.askyesnocancel(
            "Unsaved changes", f'Save changes to "{title}"?', parent=self._root
        )
        if answer is None:
            return False
        return self.save() if answer else True

    def new(self) -> None:
        """Start an empty project, after offering to save the open one."""
        if self.confirm_discard():
            with self._replacing_project(None):
                self._project.new()

    def close_project(self) -> None:
        """Close the project, which leaves an empty one open, as :meth:`new` does."""
        self.new()

    def open(self) -> None:
        """Ask for a project file and open it, after offering to save the open one."""
        if not self.confirm_discard():
            return
        # Tk returns "" or () when the dialog is cancelled.
        filename = filedialog.askopenfilename(
            parent=self._root, title="Open project", filetypes=_FILE_TYPES
        )
        if filename:
            self._load(Path(filename))

    def save(self) -> bool:
        """Write the project to its file, asking for one if it has none.

        Returns
        -------
        bool
            False if the user cancelled or the file could not be written.
        """
        if self._path is None:
            return self.save_as()
        return self._write(self._path)

    def save_as(self) -> bool:
        """Ask for a file, write the project to it and use it from then on.

        Returns
        -------
        bool
            False if the user cancelled or the file could not be written. The project
            then keeps the file it had.
        """
        if self._path is None:
            initial_name = _file_name(self._project.metadata.title)
        else:
            initial_name = self._path.name
        filename = filedialog.asksaveasfilename(
            parent=self._root,
            title="Save project as",
            filetypes=_FILE_TYPES,
            defaultextension=".json",
            initialfile=initial_name,
        )
        return self._write(Path(filename)) if filename else False

    @contextmanager
    def _replacing_project(self, path: Path | None) -> Iterator[None]:
        """Take over ``path`` if the block puts another project in place.

        An event handler can raise when the new project is already open. Keeping the
        old path would make the next save overwrite the old project's file.
        """
        before = self._project.metadata
        try:
            yield
        finally:
            if self._project.metadata is not before:
                self._path = path
                self._on_change()

    def _load(self, path: Path) -> None:
        """Open the project in ``path``, or show why that is not possible."""
        try:
            document = read_document(path)
        except (OSError, ProjectFormatError) as error:
            self._show_error("open", path, error)
            return
        before = self._project.metadata
        try:
            with self._replacing_project(path):
                warnings = self._project.load(document)
        except ProjectFormatError as error:
            if self._project.metadata is not before:
                raise  # From an event handler; the file itself was accepted.
            self._show_error("open", path, error)
            return
        if warnings:
            messagebox.showwarning("Project opened", "\n\n".join(warnings), parent=self._root)

    def _write(self, path: Path) -> bool:
        """Write the project to ``path`` and take that path over if it succeeds."""
        was_dirty = self._project.is_dirty
        try:
            document = self._project.save()
        except ValueError as error:
            self._show_error("save", path, error)
            return False
        # Project.save() has already marked the project as saved. A project without
        # changes stays so if the write fails: its own file is still up to date.
        self._project.is_dirty = was_dirty
        try:
            write_document(path, document)
            self._path = path
            self._project.is_dirty = False
        except (OSError, ValueError) as error:
            self._on_change()
            self._show_error("save", path, error)
            return False
        self._on_change()
        return True

    def _show_error(self, action: str, path: Path, error: Exception) -> None:
        messagebox.showerror(
            f"Cannot {action} project",
            f"Cannot {action} {path}:\n\n{_reason(error)}",
            parent=self._root,
        )
