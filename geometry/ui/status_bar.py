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

"""The status bar below the three columns of the main window."""

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from tkinter import ttk

from geometry.project import Project
from geometry.ui.tooltip import Tooltip
from geometry.utils.events import CANVAS_STALE, PROJECT_LOADED, EventBus

# As wide as the cursor text gets; the label keeps this width whatever it shows.
_CURSOR_SAMPLE = "E 0000000.00, N 00000000.00"
# Width the title asks for. It gets all that the other regions leave over.
_TITLE_REQUEST = 60
_ELLIPSIS = "…"
# Dark enough for 4.5:1 on the grey of the default theme.
_LINK_COLOR = "#1f4e79"
_LINK_STYLE = "Link.Toolbutton"


def _elide(text: str, font: tkfont.Font, width: int) -> str:
    """Return `text`, cut off with an ellipsis if it is wider than `width` pixels."""
    if font.measure(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if font.measure(text[:middle] + _ELLIPSIS) <= width:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + _ELLIPSIS


class StatusBar(ttk.Frame):  # pylint: disable=too-many-ancestors
    """Project title, unsaved-changes dot, cursor position and stale-canvas notice.

    The bar follows ``CANVAS_STALE`` and ``PROJECT_LOADED`` for the title and the dot.
    A save fires no event, so the owner calls :meth:`refresh_project` after it. Whether
    the canvas is stale is also told by the owner, with :meth:`show_stale`.

    Parameters
    ----------
    parent : tk.Misc
        Parent widget.
    project : Project
        The project whose title and unsaved state are shown.
    bus : EventBus
        Bus on which the project announces its changes.
    on_refresh : Callable[[], None]
        Run by the ``Refresh`` link of the stale notice.

    Fields
    ------
    title_label : ttk.Label
        The title, cut off with an ellipsis where it does not fit.
    title_tooltip : Tooltip
        The whole title while it is cut off, and empty otherwise.
    dirty_label : ttk.Label
        The dot, shown while there are unsaved changes.
    dirty_tooltip : Tooltip
        Explains the dot.
    cursor_label : ttk.Label
        Position under the pointer.
    stale_frame : ttk.Frame
        The stale notice with its link.
    refresh_link : ttk.Button
        The ``Refresh`` link.
    """

    def __init__(
        self, parent: tk.Misc, project: Project, bus: EventBus, on_refresh: Callable[[], None]
    ) -> None:
        super().__init__(parent, padding=(8, 2))
        self._project = project
        self._bus = bus
        self._title = ""
        self._font = tkfont.nametofont("TkDefaultFont", root=self)

        self.columnconfigure(0, weight=1)
        # The title and the dot are placed in a box of fixed requested width, so that a
        # long title can neither widen the window nor push the other regions out.
        self._title_box = ttk.Frame(self, width=_TITLE_REQUEST)
        self._title_box.grid(row=0, column=0, sticky="ew")
        self._title_box.pack_propagate(False)
        # Without takefocus=False, the bindings of the tooltips would make labels tab stops.
        self.title_label = ttk.Label(self._title_box, takefocus=False)
        self.title_label.pack(side="left")
        self.title_tooltip = Tooltip(self.title_label, "")
        self.dirty_label = ttk.Label(self._title_box, text="•", padding=(4, 0), takefocus=False)
        self.dirty_tooltip = Tooltip(self.dirty_label, "Unsaved changes")

        self.cursor_label = ttk.Label(self, width=len(_CURSOR_SAMPLE), anchor="w")
        self.cursor_label.grid(row=0, column=1, padx=12)

        link_font = self._font.copy()
        link_font.configure(underline=True)
        # Tk drops a font without a reference.
        self._link_font = link_font
        style = ttk.Style(self)
        style.configure(_LINK_STYLE, font=link_font, foreground=_LINK_COLOR, padding=(4, 0))
        self.stale_frame = ttk.Frame(self)
        ttk.Label(self.stale_frame, text="Canvas out of date").pack(side="left", padx=(0, 4))
        self.refresh_link = ttk.Button(
            self.stale_frame, text="Refresh", style=_LINK_STYLE, cursor="hand2", command=on_refresh
        )
        self.refresh_link.pack(side="left")
        for sequence in ("<Return>", "<KP_Enter>"):
            self.refresh_link.bind(sequence, lambda _event: self.refresh_link.invoke())
        self.stale_frame.grid(row=0, column=2, sticky="e")

        # Keep the room of the notice while it is hidden, so that nothing moves.
        self.update_idletasks()
        height = self.stale_frame.winfo_reqheight()
        self.columnconfigure(2, minsize=self.stale_frame.winfo_reqwidth())
        self.rowconfigure(0, minsize=height)
        self._title_box.configure(height=height)
        self.stale_frame.grid_remove()

        self._title_box.bind("<Configure>", self._on_title_resized)
        for event in (CANVAS_STALE, PROJECT_LOADED):
            bus.subscribe(event, self.refresh_project)
        self.refresh_project()

    def refresh_project(self) -> None:
        """Read the title and the unsaved state of the project again."""
        self._title = " ".join(self._project.metadata.title.split())
        if self._project.is_dirty:
            self.dirty_label.pack(side="left")
        else:
            self.dirty_label.pack_forget()
        self._fit_title()

    def show_cursor(self, position: tuple[float, float] | None) -> None:
        """Show the ``(easting, northing)`` under the pointer, or nothing if it is None."""
        text = "" if position is None else f"E {position[0]:.2f}, N {position[1]:.2f}"
        self.cursor_label.configure(text=text)

    def show_stale(self, stale: bool) -> None:
        """Show or hide the notice that the canvas is out of date."""
        if stale:
            self.stale_frame.grid()
            return
        # focus_get() fails while a message box or file dialog of Tk has the focus.
        if str(self.tk.call("focus")) == str(self.refresh_link):
            # The focus would stay on a widget that cannot be seen.
            following = self.refresh_link.tk_focusNext()
            if following is not None:
                following.focus_set()
        self.stale_frame.grid_remove()

    def destroy(self) -> None:
        """Unsubscribe from the bus, then destroy the widget."""
        for event in (CANVAS_STALE, PROJECT_LOADED):
            self._bus.unsubscribe(event, self.refresh_project)
        super().destroy()

    def _on_title_resized(self, _event: tk.Event[tk.Misc]) -> None:
        self._fit_title()

    def _fit_title(self) -> None:
        # The dot keeps its room also while hidden, so the title does not change with it.
        chrome = self.title_label.winfo_reqwidth() - self._font.measure(
            str(self.title_label.cget("text"))
        )
        room = self._title_box.winfo_width() - self.dirty_label.winfo_reqwidth() - chrome
        shown = _elide(self._title, self._font, room)
        self.title_label.configure(text=shown)
        self.title_tooltip.text = "" if shown == self._title else self._title
