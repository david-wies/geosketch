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

"""Tab host of the canvas views in the centre of the main window."""

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Literal

from geometry.canvas.canvas_view import CanvasView
from geometry.project import Project
from geometry.utils.events import CANVAS_STALE, PROJECT_LOADED, SELECTION_CHANGED, EventBus


class CanvasTabController(ttk.Notebook):  # pylint: disable=too-many-ancestors
    """Notebook that owns the canvas views and forwards bus events to them.

    The controller is the only EventBus subscriber of the views. Only the 2D
    tab exists so far; the 3D and Slice tabs belong to issue #64.

    Parameters
    ----------
    parent : tk.Misc
        Parent widget.
    project : Project
        The project to draw.
    bus : EventBus
        Bus on which the project announces its changes.
    on_cursor_move : Callable[[tuple[float, float] | None], None], optional
        Passed to the 2D view; see :class:`~geometry.canvas.canvas_view.CanvasView`.
    on_stale_change : Callable[[bool], None], optional
        Passed to the 2D view, as ``on_cursor_move``.
    on_tool_change : Callable[[Literal["pan", "zoom"] | None], None], optional
        Passed to the 2D view, as ``on_cursor_move``.
    """

    def __init__(
        self,
        parent: tk.Misc,
        project: Project,
        bus: EventBus,
        on_cursor_move: Callable[[tuple[float, float] | None], None] | None = None,
        *,
        on_stale_change: Callable[[bool], None] | None = None,
        on_tool_change: Callable[[Literal["pan", "zoom"] | None], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = bus
        self._torn_down = False

        frame = ttk.Frame(self)
        self._view_2d = CanvasView(
            frame,
            project,
            on_cursor_move=on_cursor_move,
            on_stale_change=on_stale_change,
            on_tool_change=on_tool_change,
        )
        self.add(frame, text="2D")

        self._subscriptions = (
            (CANVAS_STALE, self._view_2d.mark_stale),
            (SELECTION_CHANGED, self._view_2d.blit_selection),
            (PROJECT_LOADED, self._view_2d.show_new_project),
        )
        for event, handler in self._subscriptions:
            bus.subscribe(event, handler)
        self.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    @property
    def active_view(self) -> CanvasView:
        """The view of the selected tab."""
        return self._view_2d

    @property
    def min_width(self) -> int:
        """The width in pixels that the widest view needs, with the notebook's border."""
        self.update_idletasks()
        border = self.winfo_reqwidth() - self.nametowidget(self.tabs()[0]).winfo_reqwidth()
        return self._view_2d.min_width + border

    def teardown(self) -> None:
        """Unsubscribe from the bus and tear down the views. Safe to call again."""
        if self._torn_down:
            return
        self._torn_down = True
        for event, handler in self._subscriptions:
            self._bus.unsubscribe(event, handler)
        self._view_2d.teardown()

    def destroy(self) -> None:
        """Tear down, then destroy the widget.

        Destroying any ancestor from Python calls this method while the views'
        widgets still exist, which a `<Destroy>` binding would be too late for.
        """
        self.teardown()
        super().destroy()

    def _on_tab_changed(self, _event: tk.Event[tk.Misc]) -> None:
        self.active_view.redraw_if_stale()
