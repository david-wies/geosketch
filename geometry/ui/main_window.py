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
from geometry.ui.canvas_tabs import CanvasTabController
from geometry.ui.side_panel import SidePanel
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
    """Three-column main window: tools, canvas tabs and properties.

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

        root.title("GeoSketch")
        root.geometry("1280x800")
        self._icon = _load_icon(root)

        # The theme draws a thin dotted outline; the UI spec asks for a clear one of 2 pixels.
        ttk.Style(root).configure(".", focusthickness=2, focussolid=True, focuscolor="black")

        # ttk.PanedWindow has no minimum pane size, hence the classic widget.
        self.panes = tk.PanedWindow(root, orient="horizontal", sashwidth=_SASH_WIDTH, borderwidth=0)
        self.panes.pack(fill="both", expand=True)
        self.left_panel = SidePanel(self.panes, "Tools", "left", _LEFT_WIDTH)
        self.canvas_tabs = CanvasTabController(self.panes, self.project, self.bus)
        # The toolbar above the canvas grows with the screen density.
        canvas_width = max(_CANVAS_MIN_WIDTH, self.canvas_tabs.min_width)
        self.panes.add(self.canvas_tabs, minsize=canvas_width, stretch="always")
        self.right_panel = SidePanel(self.panes, "Properties", "right", _RIGHT_WIDTH)
        # Wide enough for both panels at their initial width plus the canvas.
        root.minsize(_LEFT_WIDTH + canvas_width + _RIGHT_WIDTH + 2 * _SASH_WIDTH, 600)

        for sequences, handler in (
            (("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"), self._zoom_in),
            (("<Control-minus>", "<Control-KP_Subtract>"), self._zoom_out),
            (("<Control-Key-0>", "<Control-KP_0>"), self._fit_to_scene),
        ):
            for sequence in sequences:
                root.bind(sequence, handler)

        self.panes.bind("<Destroy>", self._on_destroy)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self) -> None:
        """Destroy the window, which tears down the canvas tabs. Safe to call again."""
        if not self._closed:
            self.root.destroy()

    def _on_destroy(self, _event: tk.Event[tk.Misc]) -> None:
        self._closed = True

    def _zoom_in(self, _event: tk.Event[tk.Misc]) -> None:
        self.canvas_tabs.active_view.zoom_in()

    def _zoom_out(self, _event: tk.Event[tk.Misc]) -> None:
        self.canvas_tabs.active_view.zoom_out()

    def _fit_to_scene(self, _event: tk.Event[tk.Misc]) -> None:
        self.canvas_tabs.active_view.fit_to_scene()
