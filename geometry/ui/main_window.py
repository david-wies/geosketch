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

"""The top-level GeoSketch window."""

import logging
import math
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from geometry.project import Project
from geometry.ui.actions import AppActions
from geometry.ui.canvas_tabs import CanvasTabController
from geometry.ui.menubar import Menubar, bind_shortcuts
from geometry.ui.project_files import ProjectFiles
from geometry.ui.side_panel import SidePanel
from geometry.ui.status_bar import StatusBar
from geometry.ui.toolbar import AppToolbar, ToolbarCommands
from geometry.utils.events import EventBus

_LOGGER = logging.getLogger(__name__)

# The icon sits at the repository root and is not part of the wheel yet.
_ICON_PATH = Path(__file__).resolve().parents[2] / "GeoSketch.png"
_ICON_SIZE = 128

_LEFT_WIDTH = 280
_RIGHT_WIDTH = 320
_CANVAS_MIN_WIDTH = 400
_SASH_WIDTH = 6


def _load_icon(root: tk.Tk) -> tk.PhotoImage | None:
    """Set the window icon and return it, or None if the image cannot be loaded.

    The caller must keep the returned image referenced.
    """
    try:
        image = tk.PhotoImage(master=root, file=_ICON_PATH)
        # The full-size image can exceed the X server's request limit.
        factor = math.ceil(max(image.width(), image.height()) / _ICON_SIZE)
        icon = image.subsample(factor)
        root.iconphoto(True, icon)
    except tk.TclError as error:
        _LOGGER.warning("Cannot load the window icon %s: %s", _ICON_PATH, error)
        return None
    return icon


class MainWindow:  # pylint: disable=too-few-public-methods
    """The main window: menubar, toolbar, three columns and status bar.

    The columns hold the tools, the canvas tabs and the properties. Closing the window
    through the window manager asks about unsaved changes first.

    Parameters
    ----------
    root : tk.Tk
        The root window to build into.

    Fields
    ------
    bus : EventBus
        Bus on which the project announces its changes.
    project : Project
        The open project.
    files : ProjectFiles
        Opens and saves the project.
    actions : AppActions
        What the menus, the toolbar and the shortcuts do.
    menubar : Menubar
        File, Edit, View and Help.
    toolbar : AppToolbar
        Icon buttons below the menubar.
    status_bar : StatusBar
        Project title, unsaved changes, cursor position and stale canvas.
    panes : tk.PanedWindow
        Holds the three columns.
    left_panel : SidePanel
        Tools column.
    canvas_tabs : CanvasTabController
        Canvas column.
    right_panel : SidePanel
        Properties column.
    """

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.bus = EventBus()
        self.project = Project(self.bus)
        self._closed = False

        root.geometry("1280x800")
        self._icon = _load_icon(root)

        # The theme draws a thin dotted outline; the UI spec asks for a clear one of 2 pixels.
        ttk.Style(root).configure(".", focusthickness=2, focussolid=True, focuscolor="black")

        self.files = ProjectFiles(root, self.project, self._on_file_changed)
        self.actions = AppActions(
            root, self.project, self.files, lambda: self.canvas_tabs.active_view, self.close
        )
        self.toolbar = AppToolbar(
            root,
            self.bus,
            ToolbarCommands(
                open=self.files.open,
                save=self.files.save,
                undo=self.actions.undo,
                redo=self.actions.redo,
                refresh=self.actions.refresh,
                toggle_pan=self.actions.toggle_pan,
                toggle_zoom_tool=self.actions.toggle_zoom_tool,
                options=None,
            ),
        )
        self.toolbar.pack(side="top", fill="x")
        self.status_bar = StatusBar(root, self.project, self.bus, self.actions.refresh)
        self.status_bar.pack(side="bottom", fill="x")

        # ttk.PanedWindow has no minimum pane size, hence the classic widget.
        self.panes = tk.PanedWindow(root, orient="horizontal", sashwidth=_SASH_WIDTH, borderwidth=0)
        self.panes.pack(fill="both", expand=True)
        self.left_panel = SidePanel(self.panes, "Tools", "left", _LEFT_WIDTH)
        self.canvas_tabs = CanvasTabController(
            self.panes,
            self.project,
            self.bus,
            on_cursor_move=self.status_bar.show_cursor,
            on_stale_change=self._show_stale,
            on_tool_change=self.toolbar.show_tool,
        )
        # The toolbar above the canvas grows with the screen density.
        canvas_width = max(_CANVAS_MIN_WIDTH, self.canvas_tabs.min_width)
        self.panes.add(self.canvas_tabs, minsize=canvas_width, stretch="always")
        self.right_panel = SidePanel(self.panes, "Properties", "right", _RIGHT_WIDTH)
        # Wide enough for both panels at their initial width plus the canvas, and for the
        # status bar, which would drop the unsaved-changes dot first.
        columns_width = _LEFT_WIDTH + canvas_width + _RIGHT_WIDTH + 2 * _SASH_WIDTH
        root.minsize(max(columns_width, self.status_bar.winfo_reqwidth()), 600)

        self.menubar = Menubar(root, self.bus, self.actions, self.left_panel, self.right_panel)
        bind_shortcuts(root, self.actions)
        self._on_file_changed()

        self.panes.bind("<Destroy>", self._on_destroy)
        root.protocol("WM_DELETE_WINDOW", self.actions.exit)

    def close(self) -> None:
        """Destroy the window without asking about unsaved changes. Safe to call again."""
        if not self._closed:
            self.root.destroy()

    def _on_destroy(self, _event: tk.Event[tk.Misc]) -> None:
        self._closed = True

    def _show_stale(self, stale: bool) -> None:
        self.toolbar.show_stale(stale)
        self.status_bar.show_stale(stale)

    def _on_file_changed(self) -> None:
        path = self.files.path
        self.root.title("GeoSketch" if path is None else f"{path.name} - GeoSketch")
        self.status_bar.refresh_project()
